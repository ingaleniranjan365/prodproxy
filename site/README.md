# prodproxy website

One static page in `public/`, hosted on Firebase Hosting's free plan. Nothing is deployed from here automatically.

## Look at it locally

```bash
python3 -m http.server -d site/public 8000    # then open http://localhost:8000
```

## Publish

```bash
cd site
firebase login                                # once
firebase projects:create prodproxy-site       # once; any free project id
firebase deploy --only hosting --project prodproxy-site
```

## What's in it

- `public/index.html`, `public/style.css`: the page. No scripts beyond play and pause for the video, no trackers, no
  third-party requests.
- `public/media/hero.mp4` and `poster.jpg`: the 27-second hero video, drawn for this project by `video/hero_video.py`
  (`python3 video/hero_video.py /tmp/hv`, then join the scenes with `ffmpeg -f concat -i /tmp/hv/list.txt -c copy`).
  Its numbers come from [ioredis #1907, runs n10 and n11](../examples/rdfailover/results/20261221-n10-1907-memory/README.md).
- `public/media/overview.svg`: the same picture as `docs/img/overview.svg`.
- `public/fonts/`: Archivo, Source Serif 4 and IBM Plex Mono, self-hosted, under the SIL Open Font License (licences
  alongside).

No stock photos or third-party images are used, so there is nothing to attribute beyond the fonts.

## Keeping the numbers current

The results tables repeat the README's: scores from `python3 suite/verdict.py --score suite/runs.csv` (plain with
plainmem, prodproxy with pmem), and the per-bug rows from [EXPERIMENTS.md](../docs/EXPERIMENTS.md). Update both
together.
