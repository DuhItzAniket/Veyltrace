#!/usr/bin/env bash
# Rebuild the launch film from scratch: sound cues, screen texture, every frame of both cuts, the mix.
#   VT_WORK=<work folder> BLENDER=<blender executable> VT_FONT=<Inter.woff2> bash build_film.sh [step]
# step: sfx | screen | frames | mix (default: all four in order). Frames render in 24-frame chunks
# and skip chunks already on disk, so an interrupted run resumes. The music is not downloaded here:
# put LICENSES.md's track at $VT_WORK/audio/music/round2/src/FantasyOrchestralTheme_1.mp3 first.
# The real console screen needs PLAYWRIGHT_CORE (and CONSOLE_DIR, a built console/); without them
# shot 9 shows the drawn stand-in (STORYBOARD.md, Rebuild).
set -euo pipefail
: "${VT_WORK:?set VT_WORK to the work folder of the film, outside the repo}"
HERE="$(cd "$(dirname "$0")" && pwd)"
STEP="${1:-all}"
F="$VT_WORK/renders/final"
C="$VT_WORK/audio/cues/final"
declare -A N=([sh01]=120 [sh02]=96 [sh03]=96 [sh04a]=40 [sh04b]=38 [sh04c]=38 [sh04d]=38 [sh04e]=38
  [sh05]=168 [sh06]=120 [sh07]=192 [sh08]=120 [sh09]=120 [sh10]=120)
ALL="sh01 sh02 sh03 sh04a sh04b sh04c sh04d sh04e sh05 sh06 sh07 sh08 sh09 sh10"

render() { # shot fmt(16x9|4x5)
  local res=1920x1080 out="$F/$2/$1" f=1 e have i
  [ "$2" = 4x5 ] && res=1080x1350
  mkdir -p "$out"
  while [ $f -le "${N[$1]}" ]; do
    e=$((f + 23)); [ $e -gt "${N[$1]}" ] && e=${N[$1]}
    have=1
    for i in $(seq $f $e); do [ -s "$(printf "%s/%s_%04d.png" "$out" "$1" "$i")" ] || have=0; done
    [ $have = 1 ] || "$BLENDER" -b --factory-startup -P "$HERE/blender/render.py" -- --shot "$1" \
      --frames "$f-$e" --out "$out" --samples 128 --res $res 2>&1 | grep -E "VT_RENDER|Traceback" || true
    f=$((e + 1))
  done
}

if [ "$STEP" = all ] || [ "$STEP" = sfx ]; then
  python "$HERE/make_sfx.py" "$VT_WORK/audio/sfx/synth"
fi
if [ "$STEP" = all ] || [ "$STEP" = screen ]; then
  python "$HERE/make_textures.py" "$VT_WORK/textures"
  if [ -n "${PLAYWRIGHT_CORE:-}" ] && [ -n "${CONSOLE_DIR:-}" ]; then
    node "$HERE/capture_verdict.mjs" "$CONSOLE_DIR" "$VT_WORK/textures" 960
  fi
fi
if [ "$STEP" = all ] || [ "$STEP" = frames ]; then
  : "${BLENDER:?set BLENDER to the Blender 5.3 executable}"
  mkdir -p "$C" "$VT_WORK/style-frames"
  for s in $ALL; do
    # shot 9 dissolves from the campus overview: the last frame of shot 3 (rendered just before)
    if [ $s = sh09 ]; then cp "$F/16x9/sh03/sh03_0096.png" "$VT_WORK/style-frames/sh03_f0096.png"; fi
    [ -s "$C/$s.json" ] || "$BLENDER" -b --factory-startup -P "$HERE/blender/render.py" -- --shot "$s" \
      --cues "$C/$s.json" 2>&1 | grep -E "VT_CUES|Traceback" || true
    render $s 16x9
    render $s 4x5
  done
fi
if [ "$STEP" = all ] || [ "$STEP" = mix ]; then
  for c in launch-16x9 launch-16x9-share launch-4x5 launch-4x5-share; do
    python "$HERE/make_clip.py" "$HERE/cuts/$c.json"
  done
fi
echo "done: $STEP"
