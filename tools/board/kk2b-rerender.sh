#!/bin/bash
# WSL launcher for kk2b-rerender (installed as /usr/local/bin/kk2b-rerender; the tools live in
# /root/kk2b_rerender, a copy of this repository's tools/ and blender_addon/kk2blender/).
# From Windows:  wsl kk2b-rerender <export> --time 80-84      See kk2b_rerender.py --help.
exec python3 /root/kk2b_rerender/tools/board/kk2b_rerender.py "$@"
