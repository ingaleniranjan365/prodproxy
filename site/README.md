# prodproxy website

One static page in `public/`. It's live on GitHub Pages at https://ingaleniranjan365.github.io/prodproxy/:
`site/sync-pages.sh` copies it into `docs/`, which Pages serves from `main`. Firebase Hosting (below) is an
alternative for a `.web.app` address.

## Look at it locally

```bash
python3 -m http.server -d site/public 8000    # then open http://localhost:8000
```

## Publish

GitHub Pages: run `site/sync-pages.sh`, commit, push to `main`.

Firebase Hosting, if you want a `.web.app` address:

```bash
cd site
firebase login                                # once
firebase projects:create prodproxy-site       # once; any free project id
firebase deploy --only hosting --project prodproxy-site
```

## What's in it

- `public/index.html`, `public/style.css`: the page. No scripts beyond play and pause for the video, no trackers, no
  third-party requests.
- `public/media/hero.mp4` and `poster.jpg`: the 28-second hero video, drawn for this project by `video/hero_video.py`
  (`python3 video/hero_video.py /tmp/hv`, then join the scenes with `ffmpeg -f concat -i /tmp/hv/list.txt -c copy` and add
  `/tmp/hv/music.wav`, the reel's synthesized beat fitted to these scenes).
  Its numbers come from [ioredis #1907, runs n10 and n11](../examples/rdfailover/results/20261221-n10-1907-memory/README.md).
- `public/media/overview.svg`: the same picture as `docs/img/overview.svg`. `overview-phone.svg` is the same in one
  column, shown on narrow screens.
- `public/fonts/`: Archivo, Source Serif 4 and IBM Plex Mono, self-hosted, under the SIL Open Font License (licences
  alongside).

No stock photos or third-party images are used, so there is nothing to attribute beyond the fonts.

## Keeping the numbers current

The results chart and tables repeat the README's: scores from `python3 suite/verdict.py --score suite/runs.csv` (plain with
plainmem, prodproxy with pmem), and the per-bug rows from [EXPERIMENTS.md](../docs/EXPERIMENTS.md). Update both
together.
