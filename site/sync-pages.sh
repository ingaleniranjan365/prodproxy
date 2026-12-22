#!/bin/sh
# Copies the page into docs/, which GitHub Pages serves at https://ingaleniranjan365.github.io/prodproxy/
set -e
cd "$(dirname "$0")/.."
cp site/public/index.html site/public/style.css docs/
mkdir -p docs/fonts docs/media
cp site/public/fonts/* docs/fonts/
cp site/public/media/* docs/media/
