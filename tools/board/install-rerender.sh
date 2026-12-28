#!/bin/bash
# Install kk2b-rerender from a checkout of this repository, run in WSL as root:  bash tools/board/install-rerender.sh
# WSL: /root/kk2b_rerender (tools + the add-on's pure modules) and /usr/local/bin/kk2b-rerender.
# Board: /var/lib/kk2b-render/bin/{kk2b-rerender,kk2b_frames.py} and /var/lib/kk2b-render/kk2b_render_chunk.py
# (the old one kept as kk2b_render_chunk.py.bak<date>). ffmpeg for WSL: /root/kk2b_tools/ffmpeg (fetched
# from the imageio-ffmpeg wheel when missing).
set -e
REPO=$(cd "$(dirname "$0")/../.." && pwd)
B="ssh -i /root/.ssh/id_ed25519_iecu -o BatchMode=yes root@192.168.5.200"
S="scp -i /root/.ssh/id_ed25519_iecu -o BatchMode=yes"
D=/root/kk2b_rerender
rm -rf $D.new && mkdir -p $D.new/tools/board $D.new/blender_addon
cp -r "$REPO/blender_addon/kk2blender" $D.new/blender_addon/
rm -rf $D.new/blender_addon/kk2blender/wheels $D.new/blender_addon/kk2blender/__pycache__
cp "$REPO/tools/audio_mix.py" $D.new/tools/
cp "$REPO"/tools/board/*.py "$REPO"/tools/board/*.sh $D.new/tools/board/
rm -rf $D && mv $D.new $D
install -m 755 "$REPO/tools/board/kk2b-rerender.sh" /usr/local/bin/kk2b-rerender
if [ ! -x /root/kk2b_tools/ffmpeg ]; then
  mkdir -p /root/kk2b_tools/dl && cd /root/kk2b_tools/dl
  python3 -m pip download imageio-ffmpeg --only-binary=:all: --no-deps --platform manylinux2014_x86_64 -d . -q
  python3 - <<'PY'
import glob, zipfile
z = zipfile.ZipFile(sorted(glob.glob("imageio_ffmpeg-*manylinux*x86_64.whl"))[-1])
n = [x for x in z.namelist() if "binaries/ffmpeg" in x][0]
open("/root/kk2b_tools/ffmpeg", "wb").write(z.read(n))
PY
  chmod +x /root/kk2b_tools/ffmpeg
fi
stamp=$(date +%Y%m%d)
$B "mkdir -p /var/lib/kk2b-render/bin && cd /var/lib/kk2b-render && { test -f kk2b_render_chunk.py.bak$stamp || cp -p kk2b_render_chunk.py kk2b_render_chunk.py.bak$stamp; }"
$S "$REPO/tools/board/kk2b_render_chunk.py" root@192.168.5.200:/var/lib/kk2b-render/kk2b_render_chunk.py
$S "$REPO/tools/board/kk2b-rerender-board.sh" root@192.168.5.200:/var/lib/kk2b-render/bin/kk2b-rerender
$S "$REPO/blender_addon/kk2blender/framespec.py" root@192.168.5.200:/var/lib/kk2b-render/bin/kk2b_frames.py
$B "chmod 755 /var/lib/kk2b-render/bin/kk2b-rerender"
echo "installed: WSL /usr/local/bin/kk2b-rerender, board /var/lib/kk2b-render/bin/kk2b-rerender"
