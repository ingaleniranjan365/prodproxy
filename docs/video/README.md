# Explainer videos

Watch them at https://ingaleniranjan365.github.io/prodproxy/video/. The files are here: `*-explainer.mp4`, with a
poster image for each.

Narrated, animated explainers for the three repositories, drawn frame by frame:

| Script | Video | Length |
|---|---|---|
| `lsmdb_video.py` | LSM-DB: write path, flush, read path, merge, recovery, the 2023 bugs and the fixes | about 3:00 |
| `prodproxy_video.py` | prodproxy: read production, replica, replay, reproduce, prove, memory, results | about 2:00 |
| `otel_video.py` | otel-attach: detect, plan, attach, verify, the pipeline, the LSM-DB finding | about 1:40 |

`engine.py` draws with cairo and narrates with [Piper](https://github.com/rhasspy/piper), using its `en-us-lessac-medium`
voice. Each scene's length comes from its narration, and its animations are timed to the start of each sentence.
Captions are burnt in.

```bash
pip install cairocffi numpy piper-tts      # and ffmpeg; the voice from Piper's v0.0.2 release, in /tmp/voice
python3 docs/video/prodproxy_video.py                       # renders the whole video to /home/claude/videos/out (OUT in the script)
python3 docs/video/prodproxy_video.py results               # renders one scene again and reassembles
python3 docs/video/prodproxy_video.py stills results@12     # draws a still to check a frame
```

The numbers in the videos come from the published runs ([EXPERIMENTS.md](../EXPERIMENTS.md)). When a new run changes
them, update the scene's narration and render that scene again.
