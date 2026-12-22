# Explainer videos

Watch them at https://ingaleniranjan365.github.io/prodproxy/video/. The files are here, each with a poster image.

The prodproxy video is a 50-second reel (`reel_video.py`): shots paced at 100 BPM, music at 120 BPM, no voice yet (it works muted,
like most reels are watched). Render: `python3 docs/video/reel_video.py /tmp/reel`, then join the shots with
`ffmpeg -f concat -i /tmp/reel/list.txt -c copy v.mp4` and add `/tmp/reel/music.wav`. The older 2-minute narrated
explainer's script is still here (`prodproxy_video.py`).

Narrated, animated explainers for the three repositories, drawn frame by frame:

| Script | Video | Length |
|---|---|---|
| `lsmdb_video.py` | LSM-DB: write path, flush, read path, merge, recovery, the 2023 bugs and the fixes | about 3:00 |
| `reel_video.py` | prodproxy in 50 seconds, cut like a reel: one idea per shot, every cut on the beat, captions throughout, synthesised music (`prodproxy-reel.mp4`) | 0:49 |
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
