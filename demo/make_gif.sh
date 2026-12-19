#!/usr/bin/env bash
# Turns an mp4 into a README-sized GIF (960 px wide, 10 fps, two-pass palette).
#   bash demo/make_gif.sh showcase/markdown_composer.mp4 showcase/markdown_composer.gif
set -euo pipefail
in="$1"; out="$2"; pal="$(mktemp --suffix=.png)"
ffmpeg -v error -y -i "$in" -vf "fps=10,scale=960:-1:flags=lanczos,palettegen=stats_mode=diff" "$pal"
ffmpeg -v error -y -i "$in" -i "$pal" -lavfi "fps=10,scale=960:-1:flags=lanczos [x]; [x][1:v] paletteuse=dither=bayer:bayer_scale=5:diff_mode=rectangle" "$out"
rm -f "$pal"
ls -lh "$out"
