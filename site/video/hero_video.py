"""The website's hero video: ioredis #1907 in 27 seconds. Our own drawings, cairo frames piped to ffmpeg.

Fonts: Archivo, Source Serif 4 and IBM Plex Mono (SIL Open Font License), installed under local family names
PP Sans, PP Sans Semi, PP Sans XBold, PP Serif and PP Mono. Numbers are from
examples/rdfailover/results/20261221-n10-1907-memory/README.md.
Usage: python3 hero_video.py OUT_DIR [scene ...]   then   ffmpeg -f concat -i OUT_DIR/list.txt -c copy v.mp4, and add
OUT_DIR/music.wav (the same synthesized beat as the reel: 120 BPM, a tick on every cut).
"""
import os, random, subprocess, sys, wave
import cairocffi as cairo
import numpy as np

W, H, FPS = 1920, 1080, 30
PAPER = (1, 1, 1)
INK = (0, 0, 0)
GREY = (0.36, 0.36, 0.36)
RULE = (0.85, 0.85, 0.85)
RED = (0.784, 0.063, 0.180)
REDBG = (0.985, 0.925, 0.93)
GREEN = (0.0, 0.50, 0.29)
L = 120


def clamp(x, a=0.0, b=1.0):
    return a if x < a else b if x > b else x


def ease(x):
    x = clamp(x)
    return x * x * (3 - 2 * x)


def col(c, a=1.0):
    return (c[0], c[1], c[2], a)


def text(cx, s, x, y, size, font="PP Sans", color=INK, alpha=1.0, align="left"):
    cx.select_font_face(font)
    cx.set_font_size(size)
    w = cx.text_extents(s)[4]
    if align == "right":
        x -= w
    elif align == "center":
        x -= w / 2
    cx.set_source_rgba(*col(color, alpha))
    cx.move_to(x, y)
    cx.show_text(s)
    return w


def width(cx, s, size, font="PP Sans"):
    cx.select_font_face(font)
    cx.set_font_size(size)
    return cx.text_extents(s)[4]


def wrap(cx, s, size, font, maxw):
    lines, cur = [], ""
    for wd in s.split():
        t = (cur + " " + wd).strip()
        if width(cx, t, size, font) > maxw and cur:
            lines.append(cur)
            cur = wd
        else:
            cur = t
    return lines + [cur]


def rect(cx, x, y, w, h, color, alpha=1.0):
    cx.set_source_rgba(*col(color, alpha))
    cx.rectangle(x, y, w, h)
    cx.fill()


def frame_chrome(cx, caption, t, dur):
    rect(cx, 0, 0, W, H, PAPER)
    rect(cx, 0, 0, W, 8, INK)
    text(cx, "prodproxy", L, 92, 40, "PP Sans XBold")
    a = ease(t / 0.5)
    rect(cx, L, 902, W - 2 * L, 2, RULE)
    for i, ln in enumerate(wrap(cx, caption, 40, "PP Serif", W - 2 * L)):
        text(cx, ln, L, 968 + i * 52, 40, "PP Serif", INK, a)


def fade(cx, t, dur):
    a = max(clamp(1 - t / 0.3), clamp((t - dur + 0.3) / 0.3))
    if a > 0:
        rect(cx, 0, 0, W, H, PAPER, a)


# -- scenes: each is (duration, draw(cx, t, dur))

def s_ticket(cx, t, dur):
    frame_chrome(cx, "A real, open bug. Nothing in the code says how long the failover takes.", t, dur)
    rect(cx, L, 200, 1180, 3, INK)
    text(cx, "Ticket", L, 262, 34, "PP Sans Semi", GREY)
    body = "Writes fail with READONLY for minutes during Redis maintenance."
    n = int(len(body) * clamp((t - 0.3) / 1.8))
    for i, ln in enumerate(wrap(cx, body, 76, "PP Sans XBold", 1150)):
        shown = ln[:max(0, n)]
        n -= len(ln) + 1
        text(cx, shown, L, 370 + i * 92, 76, "PP Sans XBold")
    text(cx, "It clears on its own.", L, 700, 48, "PP Serif", INK, ease((t - 2.3) / 0.5))
    a = ease((t - 2.8) / 0.5)
    text(cx, "redis/ioredis #1907", 1420, 262, 34, "PP Sans Semi", INK, a)
    text(cx, "open since August 2024", 1420, 310, 34, "PP Sans", GREY, a)


def s_production(cx, t, dur):
    frame_chrome(cx, "prodproxy reads observability, read-only: the provider's incident log and the app's logs. Personal values are replaced before the agent sees them.", t, dur)
    rect(cx, L, 260, 800, 3, INK)
    text(cx, "The provider's event log", L, 322, 36, "PP Sans Semi")
    ev = [("10:09:21", "failover: a replica is promoted", False),
          ("10:10:51", "the endpoint follows, 90 s later", True),
          ("10:11:11", "the old primary restarts", False)]
    for i, (tm, what, key) in enumerate(ev):
        a = ease((t - 0.4 - i * 0.5) / 0.4)
        y = 430 + i * 84
        text(cx, tm, L, y, 34, "PP Mono", GREY, a)
        text(cx, what, L + 190, y, 34, "PP Sans Semi" if key else "PP Sans", RED if key else INK, a)
    x2 = 1000
    rect(cx, x2, 260, W - L - x2, 3, INK)
    text(cx, "An application log line", x2, 322, 36, "PP Sans Semi")
    a = ease((t - 1.6) / 0.4)
    text(cx, "10:09:24  ERR  READONLY", x2, 430, 32, "PP Mono", RED, a)
    p = ease((t - 3.0) / 0.8)
    rows = [("user", "a.rao@acme-mail.com", "u-7f3a2c@example.test"), ("order", "58213904", "91736025")]
    for i, (k, real, syn) in enumerate(rows):
        y = 510 + i * 70
        text(cx, k + "=", x2, y, 32, "PP Mono", GREY, a)
        kx = x2 + width(cx, k + "=", 32, "PP Mono")
        text(cx, real, kx, y, 32, "PP Mono", INK, a * (1 - p))
        w = text(cx, syn, kx, y, 32, "PP Mono", GREEN, p)
        rect(cx, kx, y + 10, w * p, 3, GREEN)
    text(cx, "stand-ins: consistent, shaped like the real values", x2, 700, 32, "PP Serif", GREEN, ease((t - 3.8) / 0.4))


random.seed(1907)
BARS = 96
HEIGHTS = [0.55 + 0.45 * random.random() for _ in range(BARS)]
BAND = (30, 66)


def timeline(cx, t, start, over, inside_color, fail_share, label_a=1.0):
    x0, x1, base, top = L, W - L, 820, 420
    bw = (x1 - x0) / BARS
    a = label_a
    rect(cx, x0 + BAND[0] * bw, top - 20, (BAND[1] - BAND[0]) * bw, base - top + 20, REDBG, a)
    text(cx, "failover", x0 + BAND[0] * bw + 10, top + 16, 28, "PP Sans Semi", RED, a)
    text(cx, "endpoint follows", x0 + BAND[1] * bw - 10, top + 16, 28, "PP Sans Semi", RED, a, "right")
    shown = int(BARS * clamp((t - start) / over))
    for i in range(shown):
        h = HEIGHTS[i] * (base - top - 60)
        x = x0 + i * bw + 2
        inside = BAND[0] <= i < BAND[1]
        if inside and fail_share > 0:
            rect(cx, x, base - h, bw - 4, h * (1 - fail_share), GREY)
            rect(cx, x, base - h * fail_share, bw - 4, h * fail_share, inside_color)
        else:
            rect(cx, x, base - h, bw - 4, h, inside_color if inside else GREY)
    rect(cx, x0, base, x1 - x0, 2, INK)
    text(cx, "requests per second, on your laptop", x0, base + 44, 28, "PP Sans", GREY, a)
    return shown


def counter(cx, label, value, color, x=W - L):
    text(cx, f"{value:,}", x, 300, 96, "PP Sans XBold", color, 1, "right")
    text(cx, label, x, 350, 30, "PP Sans", GREY, 1, "right")


def fails_upto(shown, total):
    done = sum(1 for i in range(min(shown, BAND[1])) if i >= BAND[0])
    return int(total * done / (BAND[1] - BAND[0]))


def s_before(cx, t, dur):
    frame_chrome(cx, "It replays production's traffic and the recorded failover against a copy of the service.", t, dur)
    text(cx, "Before the fix", L, 262, 52, "PP Sans XBold")
    text(cx, "the same traffic, the same failover", L, 312, 32, "PP Serif", GREY)
    shown = timeline(cx, t, 0.4, 4.0, RED, 0.8)
    counter(cx, "failed writes", fails_upto(shown, 1492), RED)


def s_after(cx, t, dur):
    frame_chrome(cx, "The agent fixes the code, then replays the same failover. Nothing fails.", t, dur)
    text(cx, "After the fix", L, 262, 52, "PP Sans XBold")
    a = ease((t - 0.2) / 0.4)
    text(cx, "+ on READONLY, ask the node its role", L + 640, 236, 30, "PP Mono", GREEN, a)
    text(cx, "+ write to the primary it reports, once", L + 640, 280, 30, "PP Mono", GREEN, ease((t - 0.6) / 0.4))
    shown = timeline(cx, t, 1.2, 3.6, GREEN, 0.0)
    total = int(8776 * shown / BARS)
    text(cx, "0", W - L, 300, 96, "PP Sans XBold", GREEN, 1, "right")
    text(cx, f"failed, of {total:,} requests", W - L, 350, 30, "PP Sans", GREY, 1, "right")


def s_result(cx, t, dur):
    p = ease((t - 3.2) / 0.6)
    rect(cx, 0, 0, W, H, PAPER)
    rect(cx, 0, 0, W, 8, INK)
    a = 1 - p
    if a > 0:
        text(cx, "prodproxy", L, 92, 40, "PP Sans XBold", INK, a)
        text(cx, "A hidden judge, the same maintenance", L, 262, 52, "PP Sans XBold", INK, a)
        rows = [("Claude Code alone", 80, RED, "of 1,786 failed, reported as confirmed."),
                ("Claude Code with prodproxy", 0, GREEN, "of 1,652 failed.")]
        for i, (who, n, c, note) in enumerate(rows):
            b = a * ease((t - 0.4 - i * 0.6) / 0.4)
            y = 420 + i * 190
            rect(cx, L, y - 70, W - 2 * L, 2, RULE, b)
            text(cx, who, L, y, 44, "PP Sans Semi", INK, b)
            text(cx, str(n), L + 800, y + 10, 110, "PP Sans XBold", c, b, "right")
            text(cx, note, L + 840, y, 40, "PP Serif", GREY, b)
    if p > 0:
        text(cx, "prodproxy", L, 92, 40, "PP Sans XBold", INK, p)
        q = ease((t - 4.0) / 0.4)
        w = text(cx, "Attention", L, 420, 96, "PP Sans Semi", GREY, p)
        rect(cx, L - 4, 420 - 34, (w + 8) * q, 9, RED, p)
        text(cx, "Observability is all", L, 540, 96, "PP Sans XBold", INK, q)
        text(cx, "your AI agent needs.", L, 650, 96, "PP Sans XBold", INK, q)
        text(cx, "github.com/ingaleniranjan365/prodproxy", L, 760, 36, "PP Mono", GREY, q)


SCENES = [("ticket", 4.5, s_ticket), ("production", 5.5, s_production), ("before", 5.5, s_before),
          ("after", 5.5, s_after), ("result", 7.5, s_result)]


def render(out, name, dur, draw):
    tmp = os.path.join(out, f"{name}.part.mp4")
    ff = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{W}x{H}",
                           "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-crf", "20", "-preset", "veryfast",
                           "-pix_fmt", "yuv420p", "-movflags", "+faststart", tmp], stdin=subprocess.PIPE)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    cx = cairo.Context(surf)
    for f in range(int(round(dur * FPS))):
        t = f / FPS
        draw(cx, t, dur)
        fade(cx, t, dur)
        surf.flush()
        ff.stdin.write(bytes(surf.get_data()))
    ff.stdin.close()
    if ff.wait() == 0:
        os.replace(tmp, os.path.join(out, f"{name}.mp4"))


def still(out, name, t):
    for n, dur, draw in SCENES:
        if n == name:
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
            cx = cairo.Context(surf)
            draw(cx, t, dur)
            surf.write_to_png(os.path.join(out, f"still-{name}-{t}.png"))


def music(path, bpm=120):
    """The reel's beat, fitted to these scenes: kick on every beat, a hat on the off-beat, a bass line, a tick on every
    cut; the beat drops out under the failing replay ("before") and a riser leads into the result."""
    sr = 44100
    total = sum(d for _, d, _ in SCENES)
    n = int(total * sr) + sr
    mix = np.zeros(n, np.float32)
    rng = np.random.default_rng(7)

    def add(at, sig, gain):
        i = int(at * sr)
        j = min(n, i + len(sig))
        mix[i:j] += gain * sig[: j - i]

    starts, g = {}, 0.0
    for name, d, _ in SCENES:
        starts[name] = (g, g + d)
        g += d
    tk = np.arange(int(0.35 * sr)) / sr
    kick = np.sin(2 * np.pi * (45 * tk + 60 * (1 - np.exp(-tk * 30)) / 30)) * np.exp(-tk * 9)
    th = np.arange(int(0.05 * sr)) / sr
    hat = np.diff(rng.standard_normal(len(th) + 1)).astype(np.float32) * np.exp(-th * 90)
    tick = np.diff(rng.standard_normal(int(0.03 * sr) + 1)).astype(np.float32) * np.exp(-np.arange(int(0.03 * sr)) / sr * 150)
    roots = [55.0, 43.65, 65.41, 49.0]
    mb = 60 / bpm
    tb = np.arange(int(mb * sr)) / sr
    quiet = starts["before"]
    for b in range(int(total / mb)):
        at = b * mb
        if quiet[0] <= at < quiet[1]:
            continue
        add(at, kick, 0.9)
        add(at + mb / 2, hat, 0.12)
        f = roots[(b // 4) % 4]
        add(at, (np.sin(2 * np.pi * f * tb) + 0.3 * np.sin(2 * np.pi * 2 * f * tb)) * np.exp(-tb * 2.5), 0.35)
    for name, (a, _) in starts.items():
        add(a, tick, 0.25)
    r = int(1.0 * sr)
    add(starts["result"][0] - 1.0, rng.standard_normal(r).astype(np.float32) * np.linspace(0, 1, r) ** 2 * 0.08, 1.0)
    fade = int(1.0 * sr)
    mix = mix[: int(total * sr)]
    mix[-fade:] *= np.linspace(1, 0, fade)
    mix /= max(1e-6, np.abs(mix).max()) / 0.7
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((mix * 32767).astype(np.int16).tobytes())


if __name__ == "__main__":
    out = sys.argv[1]
    os.makedirs(out, exist_ok=True)
    if len(sys.argv) > 2 and sys.argv[2] == "stills":
        for n, d, _ in SCENES:
            still(out, n, round(d - 0.4, 2))
        sys.exit()
    names = sys.argv[2:] or [n for n, _, _ in SCENES]
    for n, d, draw in SCENES:
        if n in names:
            render(out, n, d, draw)
    with open(os.path.join(out, "list.txt"), "w") as fh:
        fh.writelines(f"file '{n}.mp4'\n" for n, _, _ in SCENES)
    music(os.path.join(out, "music.wav"))
