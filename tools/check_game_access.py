#!/usr/bin/env python3
"""Lists the game members the Studio plugin uses that aren't public in the game's own Assembly-CSharp.

The plugin builds against IllusionLibs' publicized reference assemblies, where every member is public,
so reading a private field compiles, but the game's Mono throws FieldAccessException / MethodAccessException
when the method using it runs (Studio 0.1.10-0.1.13 lost every dynamic bone setting this way:
DynamicBone.m_Particles). Reach such members by reflection instead.

    ilspycmd -il kk_plugin/bin/KK2Blender.Studio.dll > plugin.il
    python3 tools/check_game_access.py <game>/CharaStudio_Data/Managed/Assembly-CSharp.dll plugin.il

Needs `pip install dnfile`. The game's DLL is not in the repository (copyrighted); exit code 1 when
something non-public is used.
"""
import re
import sys

import dnfile

USE = re.compile(r"(?:ldflda?|stfld|ldsflda?|stsfld|call|callvirt|newobj|ldftn) [^\n]*?"
                 r"\['Assembly-CSharp(?:-firstpass)?'\]([^\s(]+)::([A-Za-z_0-9.<>`]+)")


def main(dll, il):
    uses = {}
    for line in open(il, encoding="utf-8", errors="replace"):
        m = USE.search(line)
        if m:
            kind = "f" if re.search(r"\b(ldflda?|stfld|ldsflda?|stsfld)\b", line) else "m"
            uses[(m.group(1), m.group(2), kind)] = True
    pe = dnfile.dnPE(dll)
    t = pe.net.mdtables
    nested = {r.NestedClass.row_index: r.EnclosingClass.row_index for r in (t.NestedClass or [])}
    rows = list(t.TypeDef)

    def fullname(i):
        r = rows[i - 1]
        if i in nested:
            return fullname(nested[i]) + "/" + str(r.TypeName)
        ns = str(r.TypeNamespace or "")
        return (ns + "." if ns else "") + str(r.TypeName)

    def public(i):
        r = rows[i - 1]
        ok = bool(r.Flags.tdPublic or r.Flags.tdNestedPublic)
        return ok and (i not in nested or public(nested[i]))

    types = {fullname(i): i for i in range(1, len(rows) + 1)}
    bad = []
    for tn, mem, kind in sorted(uses):
        tn = re.sub(r"<.*", "", tn)
        i = types.get(tn)
        if i is None:
            continue
        r = rows[i - 1]
        lst = [x.row for x in (r.FieldList if kind == "f" else r.MethodList)]
        found = [x for x in lst if str(x.Name) == mem]
        if not found:
            continue
        ok = any((x.Flags.fdPublic if kind == "f" else x.Flags.mdPublic) for x in found) and public(i)
        if not ok:
            bad.append(f"{tn}::{mem}")
    print("\n".join(bad) if bad else f"all {len(uses)} game members used are public")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:3]))
