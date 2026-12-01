"""Endfield look: which kind of surface each character material is, from the card's own data only.

No per-character tables and no card or UV matching: a material is classified from what KKBP and the
bundle say about it (its Material Role, Material Template, Blend Mode, game shader name), its names
(Blender's and the game's) and its game values (gloss, metallic, specular). Every material gets a
kind, every kind maps to one Talos material class whose values it starts from (endfield_math.profile);
the UI can override the kind and the main values per material. Pure Python (no bpy), so it is unit
tested without Blender.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# The kinds the Endfield layer knows, in the order the UI lists them.
KINDS = ("skin", "face", "hair", "cloth", "gloss", "metal", "eye", "line", "mouth", "glass", "skip")
KIND_LABELS = {
    "skin": "Skin", "face": "Face", "hair": "Hair", "cloth": "Cloth (matte)", "gloss": "Glossy (leather, latex)",
    "metal": "Metal", "eye": "Eye (flat)", "line": "Brows / lashes / lines", "mouth": "Mouth (teeth, tongue)",
    "glass": "Glass / lens", "skip": "Leave as KKBP drew it",
}

_ROLE_KIND = {
    "body": "skin", "face": "face", "hair": "hair",
    "eye_l": "eye", "eye_r": "eye", "eye_white": "eye", "gag_eyes": "skip", "tears": "skip",
    "eyebrow": "line", "eyelash": "line", "eyelid": "line", "eyeline_upper": "line", "eyeline_lower": "line",
    "eyeline_shadow": "line", "nose_line": "line",
    "tongue": "mouth", "teeth": "mouth",
}
# Roles whose surface the "eyes and brows through bangs" layer draws in front of the hair.
THROUGH_BANGS_ROLES = frozenset({"eye_l", "eye_r", "eye_white", "eyebrow", "eyelash", "eyeline_upper",
                                 "eyeline_lower", "eyeline_shadow", "eyelid"})

# KKBP templates the layer can drive: they have the "shader" group with Light and Dark inputs.
DRIVABLE_TEMPLATES = ("KK Light Dark", "KK Light Dark Face", "KK Eye", "SVS Light Dark", "SVS Light Dark Face")

_TOKEN = re.compile(r"[a-z]+")
_METAL = {"metal", "metallic", "chain", "zip", "zipper", "buckle", "ring", "rings", "earring", "earrings",
          "piercing", "pierce", "gold", "silver", "steel", "iron", "chrome", "brass", "bronze", "copper",
          "dogtag", "tag", "necklace", "bracelet", "armor", "armour", "gun", "pistol", "rifle", "blade",
          "sword", "knife", "katana", "rivet", "stud", "studs", "clasp", "hook", "bell", "medal", "crown",
          "tiara", "gauntlet", "plate", "mecha", "mech", "kinzoku", "kusari"}
_GLOSS = {"leather", "latex", "rubber", "patent", "vinyl", "enamel", "pvc", "satin", "silk", "glossy",
          "shiny", "boots", "boot", "heel", "heels", "shoe", "shoes", "belt", "strap", "harness", "gloss"}
_GLASS = {"glass", "glasses", "lens", "lents", "megane", "visor", "goggle", "goggles", "crystal", "gem",
          "jewel", "bottle"}
_HAIR = {"hair", "kami", "maegami", "ahoge", "ponytail", "twintail", "braid", "bangs"}
# Game shader float values that say a surface is metal or glossy (KK, xukmi, KKUTS, Unity Standard...).
_METALLIC_FLOATS = ("_Metallic", "_metallic", "_Metalness", "_MetalMap_Power", "_MetallicIntensity")
_GLOSS_FLOATS = ("_Glossiness", "_Smoothness", "_SpecularPower", "_SpecularPowerNail", "_HighColor_Power",
                 "_Shininess", "_Gloss")


@dataclass
class MaterialInfo:
    """What is known about one material; every field is optional."""

    name: str = ""
    game_name: str = ""
    role: str | None = None
    template: str | None = None
    blend_mode: str | None = None  # opaque, cutout, alpha, glasses
    shader: str = ""
    floats: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Classified:
    kind: str
    reason: str
    drivable: bool  # the KKBP template has a Light/Dark shader group the layer can drive
    through_bangs: bool


def tokens(*names: str) -> set:
    out = set()
    for n in names:
        if not n:
            continue
        # split camelCase and digits too: "o_acs_ear_clamps00_r" -> acs, ear, clamps, r
        n = re.sub(r"([a-z])([A-Z])", r"\1 \2", n).lower()
        out.update(_TOKEN.findall(n))
    return out


def _float(floats: dict, names) -> float | None:
    for n in names:
        v = floats.get(n)
        if isinstance(v, (int, float)):
            return float(v)
    return None


def is_game_mask(*names: str) -> bool:
    """The material of the head's "o_Mask" quad (AlphaMaskMultiply): the game never draws it, but
    exports from before exporter 0.1.4 carry it and Blender draws it as a dark plate over the face."""
    for n in names:
        base = (n or "").split(".")[0].strip()
        if base in ("m_Mask", "o_Mask") or base.startswith("o_Mask("):
            return True
    return False


def classify(info: MaterialInfo) -> Classified:
    """The kind of surface `info` is, with the reason (for the report)."""
    template = info.template or ""
    drivable = template in DRIVABLE_TEMPLATES
    through = info.role in THROUGH_BANGS_ROLES
    if is_game_mask(info.name, info.game_name):
        return Classified("skip", "the game's o_Mask quad, never drawn in game (hidden)", False, False)
    if not drivable:
        why = f"template {template}" if template else "no KKBP template"
        return Classified("skip", f"{why}: not a light/dark material, left as KKBP drew it", False, through)
    if info.role in _ROLE_KIND:
        return Classified(_ROLE_KIND[info.role], f"KKBP role {info.role}", True, through)
    words = tokens(info.name, info.game_name, info.shader.rpartition("/")[2])
    shader = info.shader.lower()
    if info.blend_mode == "glasses" or words & _GLASS:
        return Classified("glass", "glasses blend mode" if info.blend_mode == "glasses"
                          else f"name ({', '.join(sorted(words & _GLASS))})", True, through)
    if "hair" in shader or words & _HAIR:
        return Classified("hair", "hair shader" if "hair" in shader else "hair name", True, through)
    metallic = _float(info.floats, _METALLIC_FLOATS)
    if metallic is not None and metallic >= 0.5:
        return Classified("metal", f"game metallic {metallic:.2f}", True, through)
    if words & _METAL:
        return Classified("metal", f"name ({', '.join(sorted(words & _METAL))})", True, through)
    gloss = _float(info.floats, _GLOSS_FLOATS)
    if words & _GLOSS:
        return Classified("gloss", f"name ({', '.join(sorted(words & _GLOSS))})", True, through)
    if gloss is not None and gloss >= 0.75:
        return Classified("gloss", f"game gloss {gloss:.2f}", True, through)
    if "skin" in shader:
        return Classified("skin", "skin shader", True, through)
    return Classified("cloth", "default for an outfit or accessory material", True, through)


# The values each kind starts from are not here: every kind takes the material values of a Talos
# material class (endfield_math.CLASS_OF_KIND / endfield_math.profile, from endfield_data.json).
