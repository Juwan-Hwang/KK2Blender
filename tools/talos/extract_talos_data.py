#!/usr/bin/env python3
"""Builds blender_addon/kk2blender/endfield_data.json, the numbers the Endfield look takes from Talos
Shader Tech Preview v0.1.8 (github nekochan1122/TalosShader-TechPreview).

Inputs (all local, none of them shipped with KK2Blender):
  --dec DIR        ILSpy output of BepInEx/plugins/EndFieldStudio/EndFieldStudio.dll (C# files and the
                   embedded EndField.materials.gz resource)
  --props FILE     shader property table: `props.txt` written by dump_shaders.py from the zipmod
  --ramps DIR      the common ramp textures from the Talos texture pack (only for the coarse fallback
                   ramps; optional)

What it writes: the light rig presets (RigPresets / RigValues), the character-page lights
(OverviewLights.PageData), the floats Talos sets on every Endfield material (LightRigFloats), the
shader property defaults of the five CharacterNPR shaders, and one value profile per Talos material
class (body, face, hair, cloth, iris, brow): the most common value of every property among the game
materials in EndField.materials.gz, with the common textures those materials use. Numbers only: no
texture, no shader and no code of Talos goes into the output.
"""

from __future__ import annotations

import argparse
import collections
import gzip
import json
import math
import os
import re
import statistics


def _num(x: str) -> float:
    x = re.sub(r"(\d)f\b", r"\1", x.strip())
    x = x.replace("(float)Math.PI", repr(math.pi)).replace("(float)Math.E", repr(math.e))
    x = x.replace("Math.PI", repr(math.pi)).replace("Math.E", repr(math.e))
    if not re.fullmatch(r"[-+*/().\deE ]+", x):
        raise ValueError(f"not a number expression: {x}")
    return float(eval(x))  # arithmetic only (checked above)


def _value(v: str):
    v = v.strip().rstrip(",")
    m = re.match(r"new (Color|Vector3|Vector4)\((.*)\)$", v)
    if m:
        return [_num(x) for x in m.group(2).split(",")]
    m = re.match(r"new string\[\d+\] \{(.*)\}$", v)
    if m:
        return [x.strip().strip('"') for x in m.group(1).split(",")]
    if v in ("true", "false"):
        return v == "true"
    if v.startswith('"'):
        return v.strip('"')
    return _num(v)


def _objects(src: str, cls: str):
    out = []
    for m in re.finditer(r"new " + cls + r"\s*\{(.*?)\n\t*\}", src, re.S):
        d = {}
        for line in m.group(1).splitlines():
            mm = re.match(r"(\w+) = (.*?),?$", line.strip())
            if mm:
                d[mm.group(1)] = _value(mm.group(2))
        out.append(d)
    return out


def _fields(src: str):
    """public float X = 1.5f; / public Color C = new Color(...); defaults of a class."""
    out = {}
    for m in re.finditer(r"public (float|int|bool|Color) (\w+)(?: = (.*?))?;", src):
        if m.group(3) is not None:
            out[m.group(2)] = _value(m.group(3))
    return out


def rigs_and_pages(dec):
    base = os.path.join(dec, "EndField")
    rv = _fields(open(os.path.join(base, "RigValues.cs"), encoding="utf-8").read())
    rigs = []
    for r in _objects(open(os.path.join(base, "RigPresets.cs"), encoding="utf-8").read(), "RigValues"):
        full = dict(rv)
        full.update(r)
        rigs.append(full)
    ol = open(os.path.join(base, "OverviewLights.cs"), encoding="utf-8").read()
    pages = {}
    for m in re.finditer(r'\{\s*"(\w+)",\s*new PageLight\[(\d+)\]\s*\{(.*?)\n\t\t\t\}\n\t\t\}', ol, re.S):
        lights = _objects(m.group(3), "PageLight")
        assert len(lights) == int(m.group(2)), m.group(1)
        pages[m.group(1)] = lights
    es = open(os.path.join(base, "EndFieldStudio.cs"), encoding="utf-8").read()
    i = es.find("LightRigFloats")
    lrf = {k: float(v) for k, v in re.findall(r'\{ "(_\w+)", ([-\d.]+)f \}', es[i:i + 1500])}
    cfg = {}
    for sec, key, val in re.findall(r'Config\.Bind\("([^"]+)", "([^"]+)", (?:defaultValue: )?([^,]+),', es):
        try:
            cfg[f"{sec}/{key}"] = _value(val)
        except (ValueError, SyntaxError):
            pass
    prof = re.search(r'Config\.Bind\("Lighting", "Character profile", "(\w+)"', es)
    return rv, rigs, pages, lrf, cfg, (prof.group(1) if prof else rigs[0]["Id"])


def shader_defaults(props_file):
    out, cur = {}, None
    for line in open(props_file, encoding="utf-8"):
        if line.startswith("====="):
            cur = line.split()[1].replace("EndField_", "")
            out[cur] = {}
            continue
        m = re.match(r"\s+(_\w+) '.*?' (\d) ([-\d.e]+) ([-\d.e]+) ([-\d.e]+) ([-\d.e]+)", line)
        if m and cur:
            kind = int(m.group(2))
            vals = [float(m.group(i)) for i in range(3, 7)]
            out[cur][m.group(1)] = vals if kind in (0, 1) else vals[0]  # 0 colour, 1 vector, 2/3 float/range
    return out


CLASSES = ("body", "face", "hair", "cloth", "iris", "brow")


def _class(name):
    n = name.lower()
    if "hairshadow" in n or "eyeshadow" in n or "eyewhiteshadow" in n or "_fx_" in n or n.startswith("m_fx"):
        return None
    for k in ("body", "face", "hair", "iris", "eyebrow", "brow", "cloth"):
        if k in n:
            return {"eyebrow": "brow"}.get(k, k)
    return None


def material_profiles(dec):
    rows = [l.split("\t", 1) for l in gzip.open(os.path.join(dec, "EndField.materials.gz"), "rt", encoding="utf-8")
            .read().splitlines() if "\t" in l]
    vals = collections.defaultdict(lambda: collections.defaultdict(list))
    texs = collections.defaultdict(lambda: collections.defaultdict(collections.Counter))
    count = collections.Counter()
    for name, js in rows:
        k = _class(name.split("/", 1)[1])
        if k is None:
            continue
        d = json.loads(js)
        count[k] += 1
        sp = d.get("m_SavedProperties", {})
        for p, v in sp.get("m_Floats", {}).items():
            vals[k][p].append(round(float(v), 6))
        for p, v in sp.get("m_Colors", {}).items():
            if isinstance(v, dict) and "r" in v:
                vals[k][p].append(tuple(round(float(v[c]), 6) for c in "rgba"))
        for p, v in sp.get("m_TexEnvs", {}).items():
            tn = (v.get("m_Texture") or {}).get("Name") or ""
            if "_common_" in tn.lower():
                texs[k][p][tn] += 1
    out = {}
    for k in CLASSES:
        prof = {"materials": count[k], "values": {}, "textures": {}}
        for p, vs in sorted(vals[k].items()):
            c = collections.Counter(vs)
            mode, n = c.most_common(1)[0]
            if n * 10 >= len(vs) * 4:  # a clear most common value (40 % or more): take it
                v, how = (list(mode) if isinstance(mode, tuple) else mode), "mode"
            elif isinstance(mode, tuple):  # spread out: the per-channel median
                v, how = [statistics.median(x[i] for x in vs) for i in range(len(mode))], "median"
            else:
                v, how = statistics.median(vs), "median"
            prof["values"][p] = {"mode": v, "how": how, "share": f"{n}/{len(vs)}"}
        for p, c in texs[k].items():
            name, n = c.most_common(1)[0]
            prof["textures"][p] = {"name": name, "share": f"{n}/{sum(c.values())}"}
        out[k] = prof
    # derived cloth sub-profiles: the most common smoothness / metallic among the glossy and metal ones
    cl = [json.loads(js) for name, js in rows if _class(name.split("/", 1)[1]) == "cloth"]
    fl = [m["m_SavedProperties"].get("m_Floats", {}) for m in cl]
    metal = [f for f in fl if f.get("_Metallic", 0) >= 0.5]
    gloss = [f for f in fl if f.get("_Metallic", 0) < 0.5 and f.get("_Smoothness", 0) >= 0.75]
    for tag, group in (("metal", metal), ("gloss", gloss)):
        sub = {}
        for p in ("_Metallic", "_Smoothness", "_Specular"):
            c = collections.Counter(round(float(f[p]), 6) for f in group if p in f)
            if c:
                sub[p] = {"mode": c.most_common(1)[0][0], "share": f"{c.most_common(1)[0][1]}/{sum(c.values())}"}
        out[f"cloth_{tag}"] = {"materials": len(group), "values": sub}
    return out


def fallback_ramps(ramp_dir, step=16):
    """Coarse control points of the common diffuse ramps (u, RGB, A), raw texel values / 255 as the
    shader reads them (it re-encodes sRGB-loaded data maps). Only used when no Talos folder is set."""
    if not ramp_dir:
        return {}
    from PIL import Image
    out = {}
    for key, fn in (("skin", "T_actor_common_body_01_RD.png"), ("hair", "T_actor_common_hair_01_RD.png"),
                    ("cloth", "T_actor_common_cloth_01_RD.png")):
        p = os.path.join(ramp_dir, fn)
        if not os.path.exists(p):
            continue
        im = Image.open(p).convert("RGBA")
        w = im.size[0]
        pts = []
        for i in list(range(0, w, step)) + [w - 1]:
            r, g, b, a = im.getpixel((i, 0))
            pts.append([round((i + 0.5) / w, 4), [round(r / 255, 4), round(g / 255, 4), round(b / 255, 4)], round(a / 255, 4)])
        out[key] = {"source": fn, "points": pts}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dec", required=True)
    ap.add_argument("--props", required=True)
    ap.add_argument("--ramps", default="")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    rv, rigs, pages, lrf, cfg, default_rig = rigs_and_pages(a.dec)
    data = {
        "source": "Talos Shader Tech Preview v0.1.8 (EndFieldStudio.dll, CharacterNPR zipmod); values only",
        "rig_class_defaults": rv,
        "default_rig": default_rig,
        "rigs": rigs,
        "pages": pages,
        "light_rig_floats": lrf,
        "config": cfg,
        "shader_defaults": shader_defaults(a.props),
        "class_profiles": material_profiles(a.dec),
        "fallback_ramps": fallback_ramps(a.ramps),
    }
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, sort_keys=False)
    print(f"wrote {a.out}: {len(rigs)} rigs, {len(pages)} pages, {len(data['class_profiles'])} profiles")


if __name__ == "__main__":
    main()
