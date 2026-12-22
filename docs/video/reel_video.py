"""prodproxy in under a minute, cut like a reel: one idea per shot, every cut on the beat, captions that work muted.

Drawn with cairo, music synthesised here (no samples), so nothing in it needs a licence. Fonts: Archivo, Source
Serif 4 and IBM Plex Mono (SIL Open Font License), installed under the local names PP Sans, PP Sans Semi,
PP Sans XBold, PP Serif and PP Mono. Numbers: examples/rdfailover/results/20261221-n10-1907-memory/README.md and
`python3 suite/verdict.py --score suite/runs.csv`.

Usage: python3 reel_video.py OUT_DIR [stills | scene ...]   then   ffmpeg -f concat -i OUT_DIR/list.txt ...
"""
import math, os, random, subprocess, sys, wave
import cairocffi as cairo
import numpy as np

W, H, FPS = 1920, 1080, 30
BPM = 100  # the pace of the shots and captions
BEAT = 60 / BPM
MUSIC_BPM = 120  # the music runs a little faster than the cuts
PAPER, INK, GREY, RULE = (1, 1, 1), (0, 0, 0), (0.36, 0.36, 0.36), (0.86, 0.86, 0.86)
RED, REDBG, GREEN, GREENBG = (0.784, 0.063, 0.180), (0.985, 0.925, 0.93), (0.0, 0.50, 0.29), (0.90, 0.965, 0.93)
L = 150


def clamp(x, a=0.0, b=1.0):
    return a if x < a else b if x > b else x


def ease(x):
    x = clamp(x)
    return 1 - (1 - x) ** 3


def text(cx, s, x, y, size, font="PP Sans XBold", color=INK, a=1.0, align="left"):
    cx.select_font_face(font)
    cx.set_font_size(size)
    w = cx.text_extents(s)[4]
    x = x - w if align == "right" else x - w / 2 if align == "center" else x
    cx.set_source_rgba(*color, a)
    cx.move_to(x, y)
    cx.show_text(s)
    return w


def width(cx, s, size, font="PP Sans XBold"):
    cx.select_font_face(font)
    cx.set_font_size(size)
    return cx.text_extents(s)[4]


def rect(cx, x, y, w, h, color, a=1.0):
    cx.set_source_rgba(*color, a)
    cx.rectangle(x, y, w, h)
    cx.fill()


def pop(cx, t, at, x, y, draw):
    """Draw something that pops in at time `at`: a quick scale from 112% to 100% around (x, y), fading in."""
    p = ease((t - at) / 0.18)
    if p <= 0:
        return
    s = 1.12 - 0.12 * p
    cx.save()
    cx.translate(x, y)
    cx.scale(s, s)
    cx.translate(-x, -y)
    cx.push_group()
    draw()
    cx.pop_group_to_source()
    cx.paint_with_alpha(p)
    cx.restore()


def words(cx, line, x, y, size, t, start, step, font="PP Sans XBold", color=INK):
    """A line whose words land one at a time, `step` seconds apart."""
    cx.select_font_face(font)
    cx.set_font_size(size)
    space = width(cx, " ", size, font)
    for i, wd in enumerate(line.split()):
        w = width(cx, wd, size, font)
        pop(cx, t, start + i * step, x + w / 2, y, lambda wd=wd, x=x: text(cx, wd, x, y, size, font, color))
        x += w + space


def base(cx, g, total):
    rect(cx, 0, 0, W, H, PAPER)
    rect(cx, 0, 0, W * clamp(g / total), 10, RED)  # progress, like a reel's
    text(cx, "prodproxy", L, 110, 38, "PP Sans XBold", INK)


# --- shots: (name, beats, draw(cx, t)) where t is seconds into the shot

def s_hook(cx, t):
    words(cx, "Your coding agent", L, 470, 130, t, 0.0, BEAT / 2)
    words(cx, "passed every test.", L, 620, 130, t, 0.75, BEAT / 2)


def s_broke(cx, t):
    j = 6 * math.sin(t * 60) * max(0, 1 - t / 0.4)  # a short shake on the cut
    words(cx, "Production", L + j, 470, 150, t, 0.0, 0.2, color=RED)
    words(cx, "still broke.", L + j, 640, 150, t, 0.3, 0.2, color=RED)


def s_never(cx, t):
    words(cx, "It has never", L, 470, 130, t, 0.0, BEAT / 2)
    words(cx, "seen production.", L, 620, 130, t, 0.75, BEAT / 2)


def s_attention(cx, t):
    def att():
        w = text(cx, "Attention", L, 400, 120, "PP Sans Semi", GREY)
        rect(cx, L - 6, 400 - 44, (w + 12) * ease((t - 0.6) / 0.3), 12, RED)
    pop(cx, t, 0.0, L + 300, 360, att)
    words(cx, "Observability is all", L, 560, 120, t, 1.1, 0.22)
    words(cx, "your coding agent needs.", L, 700, 120, t, 1.75, 0.22)


def chips(cx, t, items, y, start, color=INK, bg=(0.95, 0.95, 0.95)):
    x = L
    for i, it in enumerate(items):
        w = width(cx, it, 46, "PP Sans Semi") + 56
        def d(it=it, x=x, w=w):
            rect(cx, x, y - 58, w, 84, bg)
            text(cx, it, x + 28, y, 46, "PP Sans Semi", color)
        pop(cx, t, start + i * BEAT / 2, x + w / 2, y - 16, d)
        x += w + 24


def s_obs(cx, t):
    pop(cx, t, 0, L + 400, 360, lambda: text(cx, "Observability", L, 400, 150))
    pop(cx, t, 0.35, L + 200, 480, lambda: text(cx, "what happened", L, 490, 64, "PP Serif", GREY))
    chips(cx, t, ["traces", "logs", "metrics", "a provider's incident log"], 700, 0.7)


def s_data(cx, t):
    pop(cx, t, 0, L + 200, 360, lambda: text(cx, "Data", L, 400, 150))
    pop(cx, t, 0.35, L + 200, 480, lambda: text(cx, "what it happened to", L, 490, 64, "PP Serif", GREY))
    chips(cx, t, ["staging databases", "pipelines"], 700, 0.7)


def s_both(cx, t):
    words(cx, "prodproxy gives", L, 470, 140, t, 0.0, BEAT / 2)
    words(cx, "your agent both.", L, 630, 140, t, 0.75, BEAT / 2)


def s_privacy(cx, t):
    words(cx, "Read-only. Personal data replaced.", L, 330, 84, t, 0.0, 0.18)
    p = ease((t - 0.9) / 0.35)
    for i, (k, real, syn) in enumerate([("user=", "a.rao@acme-mail.com", "u-7f3a2c@example.test"),
                                        ("order=", "58213904", "91736025")]):
        y = 560 + i * 110
        a = ease((t - 0.5) / 0.2)
        kw = text(cx, k, L, y, 64, "PP Mono", GREY, a)
        text(cx, real, L + kw, y, 64, "PP Mono", INK, a * (1 - p))
        w = text(cx, syn, L + kw, y, 64, "PP Mono", GREEN, p)
        rect(cx, L + kw, y + 14, w * p, 5, GREEN)


def s_replica(cx, t):
    words(cx, "It builds your service", L, 330, 110, t, 0.0, BEAT / 2)
    words(cx, "on your laptop.", L, 460, 110, t, 0.75, BEAT / 2)
    p = ease((t - 1.1) / 0.4)
    if p > 0:
        x, y, w, h = L, 560, 760, 330
        cx.set_source_rgba(*INK, p)
        cx.set_line_width(8)
        cx.rectangle(x, y, w * p, h)
        cx.stroke()
        rect(cx, x - 60, y + h + 8, (w + 120) * p, 18, INK, p)
        text(cx, "replica", x + 40, y + 120, 72, "PP Sans Semi", INK, ease((t - 1.4) / 0.2))
        text(cx, "built from your working copy", x + 40, y + 200, 40, "PP Serif", GREY, ease((t - 1.5) / 0.2))


random.seed(1907)
BARS = 64
HEIGHTS = [0.55 + 0.45 * random.random() for _ in range(BARS)]
BAND = (22, 44)


def bars(cx, t, start, over, band, inside, fail, label=True):
    x0, x1, floor, top = L, W - L, 900, 460
    bw = (x1 - x0) / BARS
    if band:
        rect(cx, x0 + BAND[0] * bw, top - 20, (BAND[1] - BAND[0]) * bw, floor - top + 20,
             REDBG if fail else GREENBG)
        if label:
            text(cx, "the outage", x0 + BAND[0] * bw + 14, top + 26, 34, "PP Sans Semi", RED if fail else GREEN)
    shown = int(BARS * clamp((t - start) / over))
    for i in range(shown):
        h = HEIGHTS[i] * (floor - top - 70)
        x = x0 + i * bw + 3
        if band and BAND[0] <= i < BAND[1]:
            if fail:
                rect(cx, x, floor - h, bw - 6, h * 0.2, GREY)
                rect(cx, x, floor - h * 0.8, bw - 6, h * 0.8, RED)
            else:
                rect(cx, x, floor - h, bw - 6, h, GREEN)
        else:
            rect(cx, x, floor - h, bw - 6, h, GREY)
    rect(cx, x0, floor, x1 - x0, 3, INK)
    return shown


def s_traffic(cx, t):
    words(cx, "It replays production's traffic.", L, 330, 96, t, 0.0, 0.2)
    bars(cx, t, 0.6, 1.3, False, None, False)


def s_outage(cx, t):
    words(cx, "And the real outage.", L, 330, 96, t, 0.0, 0.2)
    shown = bars(cx, t, 0.3, 1.8, True, RED, True)
    done = sum(1 for i in range(min(shown, BAND[1])) if i >= BAND[0])
    n = int(1492 * done / (BAND[1] - BAND[0]))
    if shown > BAND[0]:
        text(cx, f"{n:,}", W - L, 250, 150, "PP Sans XBold", RED, 1, "right")
        text(cx, "failed writes", W - L, 300, 40, "PP Sans", GREY, 1, "right")


def s_fix(cx, t):
    words(cx, "The agent fixes the code.", L, 330, 110, t, 0.0, 0.2)
    for i, ln in enumerate(["+ on READONLY, ask the node its role",
                            "+ write to the primary it reports, once"]):
        pop(cx, t, 0.8 + i * BEAT, L + 600, 540 + i * 110,
            lambda ln=ln, i=i: text(cx, ln, L, 560 + i * 110, 60, "PP Mono", GREEN))


def s_same(cx, t):
    words(cx, "Same traffic. Same outage.", L, 330, 96, t, 0.0, 0.2)
    shown = bars(cx, t, 0.3, 1.8, True, GREEN, False)
    if shown >= BAND[0]:
        pop(cx, t, 0.3 + 1.8 * BAND[0] / BARS, W - L - 80, 220,
            lambda: (text(cx, "0", W - L, 250, 150, "PP Sans XBold", GREEN, 1, "right"),
                     text(cx, "failed", W - L, 300, 40, "PP Sans", GREY, 1, "right")))


def s_proven(cx, t):
    words(cx, "Proven.", L, 500, 170, t, 0.0, 0.2, color=GREEN)
    words(cx, "Not guessed.", L, 680, 170, t, BEAT, 0.2)


def s_realbug(cx, t):
    words(cx, "A real open bug.", L, 470, 130, t, 0.0, 0.2)
    pop(cx, t, 0.6, L + 300, 600, lambda: text(cx, "redis/ioredis #1907", L, 640, 90, "PP Mono", GREY))


def s_judge(cx, t):
    pop(cx, t, 0, L + 400, 230, lambda: text(cx, "A hidden judge, the same maintenance", L, 260, 60, "PP Sans Semi", GREY))
    rows = [("Claude Code alone", "80", RED, "failed. It said: confirmed."),
            ("with prodproxy", "0", GREEN, "failed.")]
    for i, (who, n, c, note) in enumerate(rows):
        y = 520 + i * 260
        at = 0.4 + i * 1.2

        def d(who=who, n=n, c=c, note=note, y=y):
            rect(cx, L, y - 150, W - 2 * L, 3, RULE)
            text(cx, who, L, y, 64, "PP Sans Semi")
            text(cx, n, L + 1000, y + 20, 200, "PP Sans XBold", c, 1, "right")
            text(cx, note, L + 1040, y, 50, "PP Serif", GREY)
        pop(cx, t, at, L + 700, y - 40, d)


def s_score(cx, t):
    pop(cx, t, 0, L + 300, 230, lambda: text(cx, "Every run so far, scored like the K Prize", L, 260, 60, "PP Sans Semi", GREY))
    for i, (who, v, c) in enumerate([("Claude Code alone", -0.03, INK), ("with prodproxy", 0.72, GREEN)]):
        y = 560 + i * 260
        at = 0.4 + i * 1.0
        shown = v * ease((t - at) / 0.8)

        def d(who=who, c=c, y=y, shown=shown):
            text(cx, who, L, y, 64, "PP Sans Semi")
            text(cx, f"{shown:.2f}".replace("-", "\u2212"), W - L, y + 30, 220, "PP Sans XBold", c, 1, "right")
        pop(cx, t, at, L + 700, y - 40, d)


def s_cta(cx, t):
    def att():
        w = text(cx, "Attention", L, 300, 96, "PP Sans Semi", GREY)
        rect(cx, L - 6, 300 - 36, w + 12, 10, RED)
    pop(cx, t, 0.0, L + 240, 270, att)
    pop(cx, t, 0.25, L + 600, 410, lambda: text(cx, "Observability is all", L, 430, 110))
    pop(cx, t, 0.5, L + 600, 540, lambda: text(cx, "your coding agent needs.", L, 560, 110))
    pop(cx, t, 1.2, L + 500, 700, lambda: (rect(cx, L, 650, 1240, 100, (0.95, 0.95, 0.95)), rect(cx, L, 650, 10, 100, INK),
                                           text(cx, "/plugin install prodproxy@prodproxy", L + 40, 718, 50, "PP Mono")))
    pop(cx, t, 1.7, L + 500, 860, lambda: text(cx, "github.com/ingaleniranjan365/prodproxy", L, 880, 54, "PP Sans Semi", GREY))


SHOTS = [("hook", 4, s_hook), ("broke", 3, s_broke), ("never", 4, s_never), ("attention", 6, s_attention),
         ("obs", 4, s_obs), ("data", 4, s_data), ("both", 4, s_both), ("privacy", 4, s_privacy),
         ("replica", 4, s_replica), ("traffic", 4, s_traffic), ("outage", 5, s_outage), ("fix", 4, s_fix),
         ("same", 5, s_same), ("proven", 3, s_proven), ("realbug", 3, s_realbug), ("judge", 6, s_judge),
         ("score", 6, s_score), ("cta", 8, s_cta)]
TOTAL = sum(b for _, b, _ in SHOTS) * BEAT


def starts():
    out, g = {}, 0.0
    for n, b, _ in SHOTS:
        out[n] = g
        g += b * BEAT
    return out


def render(out, name, beats, draw, g0):
    dur = beats * BEAT
    tmp = os.path.join(out, f"{name}.part.mp4")
    ff = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{W}x{H}",
                           "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-crf", "20", "-preset", "veryfast",
                           "-pix_fmt", "yuv420p", tmp], stdin=subprocess.PIPE)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    cx = cairo.Context(surf)
    for f in range(int(round(dur * FPS))):
        t = f / FPS
        base(cx, g0 + t, TOTAL)
        draw(cx, t)
        surf.flush()
        ff.stdin.write(bytes(surf.get_data()))
    ff.stdin.close()
    if ff.wait() == 0:
        os.replace(tmp, os.path.join(out, f"{name}.mp4"))


def music(path):
    """Kick on every beat, a hat on the off-beat, a bass line, a tick on every cut, a riser into the big lines."""
    sr = 44100
    n = int(TOTAL * sr) + sr
    mix = np.zeros(n, np.float32)
    rng = np.random.default_rng(7)

    def add(at, sig, gain):
        i = int(at * sr)
        j = min(n, i + len(sig))
        mix[i:j] += gain * sig[: j - i]

    tk = np.arange(int(0.35 * sr)) / sr
    kick = np.sin(2 * np.pi * (45 * tk + 60 * (1 - np.exp(-tk * 30)) / 30)) * np.exp(-tk * 9)
    th = np.arange(int(0.05 * sr)) / sr
    hat = np.diff(rng.standard_normal(len(th) + 1)).astype(np.float32) * np.exp(-th * 90)
    tick = np.diff(rng.standard_normal(int(0.03 * sr) + 1)).astype(np.float32) * np.exp(-np.arange(int(0.03 * sr)) / sr * 150)
    roots = [55.0, 43.65, 65.41, 49.0]  # A1 F1 C2 G1, one bar each
    mb = 60 / MUSIC_BPM
    tb = np.arange(int(mb * sr)) / sr
    s = starts()
    quiet = (s["broke"], s["broke"] + 3 * BEAT)  # the beat drops out under "Production still broke."
    beats = int(TOTAL / mb)
    for b in range(beats):
        at = b * mb
        if quiet[0] <= at < quiet[1]:
            continue
        add(at, kick, 0.9)
        add(at + mb / 2, hat, 0.12)
        f = roots[(b // 4) % 4]
        bass = (np.sin(2 * np.pi * f * tb) + 0.3 * np.sin(2 * np.pi * 2 * f * tb)) * np.exp(-tb * 2.5)
        add(at, bass, 0.35)
    for name in s:
        add(s[name], tick, 0.25)
    for name in ("attention", "cta"):  # a short noise riser into the two headline shots
        r = int(1.0 * sr)
        ramp = np.linspace(0, 1, r) ** 2
        add(s[name] - 1.0, rng.standard_normal(r).astype(np.float32) * ramp * 0.08, 1.0)
    mix /= max(1e-6, np.abs(mix).max()) / 0.7
    mix = mix[: int(TOTAL * sr)]
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((mix * 32767).astype(np.int16).tobytes())


if __name__ == "__main__":
    out = sys.argv[1]
    os.makedirs(out, exist_ok=True)
    s = starts()
    if len(sys.argv) > 2 and sys.argv[2] == "stills":
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
        cx = cairo.Context(surf)
        for n, b, draw in SHOTS:
            t = b * BEAT - 0.05
            base(cx, s[n] + t, TOTAL)
            draw(cx, t)
            surf.write_to_png(os.path.join(out, f"still-{n}.png"))
        sys.exit()
    names = sys.argv[2:] or [n for n, _, _ in SHOTS]
    for n, b, draw in SHOTS:
        if n in names:
            render(out, n, b, draw, s[n])
    with open(os.path.join(out, "list.txt"), "w") as fh:
        fh.writelines(f"file '{n}.mp4'\n" for n, _, _ in SHOTS)
    music(os.path.join(out, "music.wav"))
    print(f"{TOTAL:.1f} s")
