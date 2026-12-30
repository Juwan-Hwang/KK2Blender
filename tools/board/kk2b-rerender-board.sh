#!/bin/bash
# kk2b-rerender (board side): render only some frames of a KK2Blender export on the render board.
#
# usage (on the board, as root):
#   kk2b-rerender <export_dir | export_name> --frames LIST [options]
#   kk2b-rerender <export_dir | export_name> --time LIST   [options]
#   kk2b-rerender <export_dir | export_name> --from X [--to Y] [options]
#
#   LIST          frames "40-50,60" or times "80s-84s,1:20-1:25" ("A-" runs to the end); --time reads plain
#                 numbers as seconds. A time means the frame shown then: 80s = frame 2401 at 30 fps, and a
#                 range ending at a time stops before it (80s-84s = frames 2401-2520).
#   --from X      from frame/time X to the end (or to --to Y)
#   --out DIR     working folder holding scene.blend (default: the one kk2b-try30 uses, /opt/m/kk2b/work/out_<export>)
#   --frames-dir DIR  where the PNGs go (default <out>/rerender_frames); emptied first
#   --video MP4   also encode the frames as an MP4 (one contiguous range only), with --audio-wav's sound
#   --audio-wav W the sound for --video (starting at the range's first frame)
#   --patch-video MP4  also encode all the PNGs one after another as a lossless MP4 through the chunk
#                 encode (what the WSL kk2b-rerender splices into a chunk; same colour handling)
#   --reimport    import the export again even when scene.blend is up to date
#   --res N       output height (default 1080)
#   --lighting P  lighting preset (default studio)
#   --grading on|off   colour grading / bloom (default off, like the chunk queue)
#   --samples N   render samples (default: what the import set)
#   --engine eevee|cycles   (default: what the import set, EEVEE)
#   --export-text draw Text Plugin subtitles with the export's own pictures (default: a Blender font)
#   --char-cache DIR  where each character's KKBP import is kept between imports (default /opt/m/kk2b/work/char_cache/<export>;
#                 add-on 0.1.26+): the first import of an export makes it, later imports (other chunks) append
#                 from it. A new KKBP, Blender or bundle makes new files by itself.
#   --no-char-cache   import every character with KKBP (as before 0.1.26)
#   --keep-llm    don't stop/start seppia-serve (the caller does it, e.g. the WSL kk2b-rerender)
#   --dry-run     print the plan only
#
# Frames are on the export's own timeline (a chunk export staged by the WSL kk2b-rerender starts at 1).
# scene.blend is imported again when it is missing, when --reimport is given, or when the export's
# scene.json or the installed add-on changed since it was made; otherwise it is brought to the installed
# add-on's lights/look (refresh_look), as the chunk queue does. The LLM service (seppia-serve) is
# stopped while it runs and always started again afterwards (trap), unless --keep-llm.
set -u
ROOT=/var/lib/kk2b-render
PY=$ROOT/venv52/bin/python
CHUNK=$ROOT/kk2b_render_chunk.py
FRAMESPEC=$ROOT/bin/kk2b_frames.py
JOBDIRS="/opt/m/kk2b/work $ROOT/jobs $ROOT/work_rerender $ROOT/work_gradingoff"
WORK=/opt/m/kk2b/work
LOCK=/opt/m/kk2b/tmp/kk2b-rerender.lock
export HOME=$ROOT TMPDIR=/opt/m/kk2b/tmp KK2BLENDER_FONTS=$ROOT/fonts

die() { echo "kk2b-rerender: $*" >&2; exit 2; }

target= spec= seconds=0 from= to= out= fdir= video= wav= patch= reimport=0 res=1080 lighting=studio grading=off
samples= engine= text_font=1 keep_llm=0 dry=0 ccache=
while [ $# -gt 0 ]; do
  case "$1" in
    --frames) shift; spec=${1:-}; seconds=0 ;;
    --time) shift; spec=${1:-}; seconds=1 ;;
    --from) shift; from=${1:-} ;;
    --to) shift; to=${1:-} ;;
    --out) shift; out=${1:-} ;;
    --frames-dir) shift; fdir=${1:-} ;;
    --video) shift; video=${1:-} ;;
    --audio-wav) shift; wav=${1:-} ;;
    --patch-video) shift; patch=${1:-} ;;
    --reimport) reimport=1 ;;
    --res) shift; res=${1:-}; [[ "$res" =~ ^[0-9]+$ ]] && [ "$res" -ge 144 ] && [ "$res" -le 2160 ] || die "--res wants 144-2160" ;;
    --lighting) shift; lighting=${1:-} ;;
    --grading) shift; grading=${1:-}; [[ "$grading" =~ ^(on|off)$ ]] || die "--grading wants on or off" ;;
    --samples) shift; samples=${1:-}; [[ "$samples" =~ ^[0-9]+$ ]] || die "--samples wants a number" ;;
    --engine) shift; engine=${1:-}; [[ "$engine" =~ ^(eevee|cycles)$ ]] || die "--engine wants eevee or cycles" ;;
    --export-text) text_font=0 ;;
    --char-cache) shift; ccache=${1:-} ;;
    --no-char-cache) ccache=none ;;
    --keep-llm) keep_llm=1 ;;
    --dry-run) dry=1 ;;
    -h|--help) sed -n '2,39p' "$0"; exit 0 ;;
    -*) die "unknown option $1 (see --help)" ;;
    *) target=$1 ;;
  esac
  shift
done
[ -n "$target" ] || die "which export? (see --help)"
if [ -n "$from" ]; then
  [ -z "$spec" ] || die "give either --from or --frames/--time"
  spec="$from-${to}"; seconds=0
fi
[ -n "$spec" ] || die "which frames? --frames, --time or --from (see --help)"

# --- the export ---
if [ -d "$target" ]; then
  exp=$target
else
  exp=
  for d in $JOBDIRS; do [ -d "$d/$target" ] && exp=$d/$target && break; done
  [ -n "$exp" ] || die "no export $target in $JOBDIRS"
fi
exp=$(cd "$exp" && pwd)
[ -f "$exp/scene.json" ] || die "$exp has no scene.json"
name=$(basename "$exp")
[ -n "$out" ] || out=$WORK/out_$name
[ -n "$fdir" ] || fdir=$out/rerender_frames
blend=$out/scene.blend

read -r fps total < <($PY -c "import json,sys; s=json.load(open(sys.argv[1]))['bake']; print(float(s['fps']), int(s['frame_count']))" "$exp/scene.json") \
  || die "can't read fps/frame_count from $exp/scene.json"
ranges=$($PY "$FRAMESPEC" "$spec" "$fps" "$total" "$seconds") || die "bad frames '$spec'"
nframes=$($PY -c "import sys; print(sum(int(b)-int(a)+1 for a,_,b in (p.partition('-') for p in sys.argv[1].split(',')) for b in [b or a]))" "$ranges")
if [ -n "$video" ] && [[ "$ranges" == *,* ]]; then die "--video needs one contiguous range (got $ranges)"; fi

addon=$($PY - <<'EOF' 2>/dev/null
import tomllib, pathlib
p = pathlib.Path("/var/lib/kk2b-render/.config/blender")
m = sorted(p.glob("*/extensions/user_default/kk2blender/blender_manifest.toml"))
print(tomllib.loads(m[-1].read_text())["version"] if m else "not installed")
EOF
)
key="$(md5sum "$exp/scene.json" | cut -d' ' -f1) addon=$addon"
if [ $reimport = 1 ] || [ ! -s "$blend" ] || [ "$(cat "$out/.import_key" 2>/dev/null)" != "$key" ]; then step=import; else step=refresh; fi

echo "export      $exp ($total frames at $fps fps)"
echo "add-on      $addon"
echo "scene.blend $blend ($([ "$step" = import ] && echo 'import first' || echo 'up to date: refresh lights/look'))"
echo "frames      $ranges ($nframes frames) at ${res}p, lighting $lighting, grading $grading${samples:+, samples $samples}${engine:+, engine $engine}"
echo "PNGs        $fdir"
[ -n "$video" ] && echo "video       $video${wav:+ with sound $wav}"
[ -n "$patch" ] && echo "patch video $patch (lossless)"
[ "$addon" != "not installed" ] || die "the KK2Blender add-on isn't installed for $PY"
[ -x "$PY" ] && [ -f "$CHUNK" ] && [ -f "$FRAMESPEC" ] || die "missing $PY, $CHUNK or $FRAMESPEC"

[ -n "$ccache" ] || ccache=$WORK/char_cache/$name
cmd_import="$PY $CHUNK -- $exp $out phase import"
[ "$ccache" = none ] || cmd_import="$cmd_import char_cache $ccache"
opts="phase unity res $res frames $ranges frames_dir $fdir text_font $text_font refresh_look 1 lighting $lighting"
[ "$grading" = off ] && opts="$opts grading_off 1"
[ -n "$samples" ] && opts="$opts samples $samples"
[ -n "$engine" ] && opts="$opts engine $engine"
if [ -n "$video" ]; then
  opts="$opts encode 1 video $video"
  if [ -n "$wav" ]; then opts="$opts audio 1 audio_wav $wav"; else opts="$opts audio 0"; fi
else
  opts="$opts encode 0 audio 0"
fi
[ -n "$patch" ] && opts="$opts patch_video $patch"
cmd_render="$PY $CHUNK -- $exp $out $opts"
if [ $dry = 1 ]; then
  echo "--- dry run: would run"
  [ $keep_llm = 1 ] || echo "systemctl stop seppia-serve"
  [ "$step" = import ] && echo "$cmd_import"
  echo "rm -rf $fdir"
  echo "$cmd_render"
  [ $keep_llm = 1 ] || echo "systemctl reset-failed seppia-serve; systemctl start seppia-serve"
  exit 0
fi

mkdir -p "$(dirname "$LOCK")" "$out"
exec 9>"$LOCK"
flock -n 9 || die "another kk2b-rerender is running"
log=$out/rerender.log
restore() { systemctl reset-failed seppia-serve 2>/dev/null; systemctl start seppia-serve; echo "seppia-serve $(systemctl is-active seppia-serve)"; }
if [ $keep_llm = 1 ]; then
  trap 'rc=$?; echo "kk2b-rerender finished rc=$rc $(date)"' EXIT
else
  trap 'rc=$?; restore; echo "kk2b-rerender finished rc=$rc $(date)"' EXIT
fi
trap 'exit 130' INT TERM
echo "log         $log"
# after a board reboot the render folder's bind mount is gone (as the chunk queue does it)
if ! mountpoint -q $ROOT; then
  mount --bind /opt/update/kk2b-render $ROOT && mount -o remount,exec /opt/update && mount -o remount,exec,bind $ROOT || die "can't mount $ROOT"
fi
if [ $keep_llm = 0 ]; then systemctl stop seppia-serve; sleep 3; fi
set -o pipefail
if [ "$step" = import ]; then
  echo "== importing (takes a while)"
  rm -f "$out/.import_key"
  $cmd_import 2>&1 | tee -a "$log" | { grep --line-buffered -E 'IMPORT_SECONDS|SAVE_SECONDS|character cache|Traceback|Error' || true; } \
    || die "import failed, see $log"
  echo "$key" > "$out/.import_key"
fi
rm -rf "$fdir"
[ -n "$video" ] && rm -f "$video"
[ -n "$patch" ] && rm -f "$patch"
echo "== rendering $ranges"
$cmd_render 2>&1 | tee -a "$log" | { grep --line-buffered -E "Saved: .*\.(png|mp4)|RENDER_SECONDS|LOAD_SECONDS|Traceback|Error" | sed -u 's/.*Saved: /saved /' || true; } \
  || die "render failed, see $log"
got=$(ls "$fdir"/*.png 2>/dev/null | wc -l)
[ "$got" -eq "$nframes" ] || die "rendered $got PNGs, expected $nframes, see $log"
if [ -n "$video" ]; then [ -s "$video" ] || die "no video, see $log"; fi
if [ -n "$patch" ]; then [ -s "$patch" ] || die "no patch video, see $log"; fi
echo "done: $got PNGs in $fdir${video:+, video $video}"
