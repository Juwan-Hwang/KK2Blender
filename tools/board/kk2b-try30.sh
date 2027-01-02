#!/bin/bash
# kk2b-try30: a 30 s trial render of a KK2Blender export on the render board (frames 1-900, never more).
#
# usage (on the board, as root):   kk2b-try30 [export_dir | export_name | newest] [options]
#   export_dir   a folder holding scene.json; export_name is looked up in the job folders below;
#                newest (the default) takes the newest kk2b_* export there
#   --dry-run    check everything and print the plan; stops nothing, renders nothing
#   --res N      output height (default 1080; width is 16:9)
#   --export-text  draw Text Plugin subtitles with the export's own pictures (default: a Blender font, as
#                Studio plugin 0.1.11-0.1.12's pictures can miss letters)
#   --reimport   import the export again even when a scene.blend for it exists
#   --sim LIST   experimental Blender simulations instead of the recorded game result: all, or some of
#                cloth,bones,item_bones,particles (comma separated). They are set up and baked once over
#                frames 1-900 into sim.blend, which is then rendered; output <export>_try30s_sim.mp4
#
# What it does: imports the export with the installed add-on when there is no scene.blend for it yet
# (else brings the existing blend to the installed add-on's lights and look), mixes the first 30 s of
# the export's sound, renders frames 1-900 (fewer when the clip is shorter) and encodes an MP4 with the
# sound to  $RENDERS/<export>_try30s.mp4.  The LLM service (seppia-serve) is stopped while it runs and
# always started again afterwards (trap), even on failure or Ctrl-C.
set -u
ROOT=/var/lib/kk2b-render
PY=$ROOT/venv52/bin/python
CHUNK=$ROOT/kk2b_render_chunk.py
AUDIO_MIX=$ROOT/try30/tools/audio_mix.py
JOBDIRS="/opt/m/kk2b/work $ROOT/jobs"
WORK=/opt/m/kk2b/work
RENDERS=/opt/m/kk2b/renders
MAX_FRAME=900                       # hard cap: the first 30 s only, never above
LOCK=/opt/m/kk2b/tmp/kk2b-try30.lock
export HOME=$ROOT TMPDIR=/opt/m/kk2b/tmp KK2BLENDER_FONTS=$ROOT/fonts

die() { echo "kk2b-try30: $*" >&2; exit 2; }

target=newest dry=0 res=1080 text_font=1 reimport=0 sim=
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) dry=1 ;;
    --res) shift; res=${1:-}; [[ "$res" =~ ^[0-9]+$ ]] && [ "$res" -ge 144 ] && [ "$res" -le 2160 ] || die "--res wants 144-2160" ;;
    --export-text) text_font=0 ;;
    --text-font) text_font=1 ;;
    --reimport) reimport=1 ;;
    --sim) shift; sim=${1:-}; [[ "$sim" =~ ^(all|((cloth|bones|item_bones|particles),?)+)$ ]] || die "--sim wants all or cloth,bones,item_bones,particles" ;;
    --frames|--frame*|--end|--max*) die "the frame range is fixed at 1-$MAX_FRAME" ;;
    -h|--help) sed -n '2,18p' "$0"; exit 0 ;;
    -*) die "unknown option $1 (see --help)" ;;
    *) target=$1 ;;
  esac
  shift
done

# --- the export ---
if [ "$target" = newest ]; then
  exp=$(ls -1dt $(for d in $JOBDIRS; do ls -d "$d"/kk2b_*/ 2>/dev/null; done) 2>/dev/null | head -1)
  [ -n "$exp" ] || die "no kk2b_* export in $JOBDIRS"
elif [ -d "$target" ]; then
  exp=$target
else
  exp=
  for d in $JOBDIRS; do [ -d "$d/$target" ] && exp=$d/$target && break; done
  [ -n "$exp" ] || die "no export $target in $JOBDIRS"
fi
exp=$(cd "$exp" && pwd)
[ -f "$exp/scene.json" ] || die "$exp has no scene.json"
name=$(basename "$exp")
out=$WORK/out_$name
blend=$out/scene.blend
dest=$RENDERS/${name}_try30s.mp4
[ -n "$sim" ] && dest=$RENDERS/${name}_try30s_sim.mp4
wav=$out/try30_audio.wav

fps=$($PY -c "import json,sys; s=json.load(open(sys.argv[1])); print(int(s['bake']['fps']))" "$exp/scene.json" 2>/dev/null || echo 30)
count=$($PY -c "import json,sys; s=json.load(open(sys.argv[1])); print(int(s['bake']['frame_count']))" "$exp/scene.json" 2>/dev/null || echo 0)
last=$MAX_FRAME
if [[ "$count" =~ ^[0-9]+$ ]] && [ "$count" -gt 0 ] && [ "$count" -lt "$MAX_FRAME" ]; then last=$count; fi
[ "$last" -ge 1 ] && [ "$last" -le "$MAX_FRAME" ] || die "bad frame range 1-$last"

if [ $reimport = 1 ] || [ ! -s "$blend" ]; then step=import; else step=refresh; fi
addon=$($PY - <<'EOF' 2>/dev/null
import tomllib, pathlib
p = pathlib.Path("/var/lib/kk2b-render/.config/blender")
m = sorted(p.glob("*/extensions/user_default/kk2blender/blender_manifest.toml"))
print(tomllib.loads(m[-1].read_text())["version"] if m else "not installed")
EOF
)
free=$(df -Pk /opt/m | awk 'NR==2{print int($4/1048576)}')
old=0   # the previous trial's frames, deleted before rendering
[ -d "$out/unity/frames" ] && old=$(du -sk "$out/unity/frames" | awk '{print int($1/1048576)}')

echo "export      $exp"
echo "add-on      $addon"
echo "scene.blend $blend ($([ "$step" = import ] && echo 'import first' || echo 'exists: refresh lights/look'))"
echo "frames      1-$last at ${fps} fps, ${res}p"
echo "sound       first $last frames -> $wav"
echo "output      $dest"
echo "disk        ${free} GB free on /opt/m (+${old} GB of old frames to delete)"
echo "LLM         seppia-serve $(systemctl is-active seppia-serve) (stopped during the job, started again after)"
[ $((free + old)) -ge 4 ] || die "less than 4 GB free on /opt/m (900 frames at 1080p take about 3 GB)"
[ -x "$PY" ] && [ -f "$CHUNK" ] && [ -f "$AUDIO_MIX" ] || die "missing $PY, $CHUNK or $AUDIO_MIX"
[ "$addon" != "not installed" ] || die "the KK2Blender add-on isn't installed for $PY"

cmd_import="$PY $CHUNK -- $exp $out phase import"
opts="phase unity res $res frames 1-$last max_frame $MAX_FRAME audio 1 audio_wav $wav text_font $text_font"
[ "$step" = refresh ] && opts="$opts refresh_look 1"
cmd_sim=
if [ -n "$sim" ]; then
  cmd_sim="$PY $CHUNK -- $exp $out phase sim sim ${sim%,} frames 1-$last max_frame $MAX_FRAME"
  opts="$opts blend $out/sim.blend"
fi
cmd_render="$PY $CHUNK -- $exp $out $opts"
cmd_audio="$PY $AUDIO_MIX $exp $wav 0 $last"
if [ $dry = 1 ]; then
  echo "--- dry run: would run"
  echo "systemctl stop seppia-serve"
  [ "$step" = import ] && echo "$cmd_import"
  [ -n "$cmd_sim" ] && echo "$cmd_sim"
  echo "$cmd_audio"
  echo "rm -rf $out/unity/frames"
  echo "$cmd_render"
  echo "cp $out/unity/video.mp4 $dest"
  echo "systemctl reset-failed seppia-serve; systemctl start seppia-serve"
  exit 0
fi

mkdir -p "$(dirname "$LOCK")" "$RENDERS" "$out"
exec 9>"$LOCK"
flock -n 9 || die "another kk2b-try30 is running"
log=$out/try30.log
restore() { systemctl reset-failed seppia-serve 2>/dev/null; systemctl start seppia-serve; echo "seppia-serve $(systemctl is-active seppia-serve)"; }
trap 'rc=$?; restore; echo "kk2b-try30 finished rc=$rc $(date)"' EXIT
trap 'exit 130' INT TERM
echo "log         $log"
systemctl stop seppia-serve
sleep 3
set -o pipefail
if [ "$step" = import ]; then
  echo "== importing (takes a while)"
  $cmd_import >>"$log" 2>&1 || die "import failed, see $log"
fi
if [ -n "$cmd_sim" ]; then
  echo "== Blender simulation ($sim), baked once over frames 1-$last"
  $cmd_sim >>"$log" 2>&1 || die "simulation failed, see $log"
  grep -a "^SIM_" "$log" | tail -8
fi
echo "== sound"
$cmd_audio >>"$log" 2>&1 || { echo "sound not mixed (rendering without it), see $log"; rm -f "$wav"; }
rm -rf "$out/unity/frames"
echo "== rendering frames 1-$last"
$cmd_render >>"$log" 2>&1 || die "render failed, see $log"
[ -s "$out/unity/video.mp4" ] || die "no video, see $log"
cp "$out/unity/video.mp4" "$dest.part" && mv "$dest.part" "$dest"
echo "done: $dest ($(du -h "$dest" | cut -f1))"
