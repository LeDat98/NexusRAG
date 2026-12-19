#!/usr/bin/env bash
# Turns an mp4 into a README-sized GIF (two-pass palette).
#   bash demo/make_gif.sh showcase/markdown_composer.mp4 showcase/markdown_composer.gif
# Defaults suit the Markdown clip: 960 px wide, 10 fps, full length, 256 colours with dithering.
# The full demo is fast-forwarded into a ~44-second preview that stays under 8 MB:
#   SPEED=4.85 FPS=8 WIDTH=1200 COLORS=64 bash demo/make_gif.sh showcase/nexusrag_demo.mp4 showcase/nexusrag_demo.gif
set -euo pipefail
in="$1"; out="$2"; pal="$(mktemp --suffix=.png)"
SPEED="${SPEED:-1}"; FPS="${FPS:-10}"; WIDTH="${WIDTH:-960}"; COLORS="${COLORS:-256}"
if [ "$COLORS" -lt 256 ]; then dither="dither=none"; else dither="dither=bayer:bayer_scale=5"; fi
f="setpts=PTS/${SPEED},fps=${FPS},scale=${WIDTH}:-1:flags=lanczos"
ffmpeg -v error -y -i "$in" -vf "$f,palettegen=max_colors=${COLORS}:stats_mode=diff" "$pal"
ffmpeg -v error -y -i "$in" -i "$pal" -lavfi "$f [x]; [x][1:v] paletteuse=${dither}:diff_mode=rectangle" "$out"
rm -f "$pal"
ls -lh "$out"
