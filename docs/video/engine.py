"""Tiny animation engine: cairo frames piped to ffmpeg, Piper narration, scene timing from the narration."""
import hashlib, math, os, subprocess, wave
import cairocffi as cairo
import numpy as np

W, H, FPS = 1920, 1080, 30
VOICE = "/tmp/voice/en-us-lessac-medium.onnx"
CACHE = "/home/claude/videos/cache"
os.makedirs(CACHE, exist_ok=True)

BG = (0.075, 0.078, 0.09)
WHITE = (0.93, 0.93, 0.93)
GREY = (0.55, 0.57, 0.6)
DIM = (0.32, 0.33, 0.36)
BLUE = (0.35, 0.77, 0.87)
YELLOW = (0.96, 0.83, 0.27)
GREEN = (0.51, 0.76, 0.40)
RED = (0.99, 0.38, 0.33)
TEAL = (0.36, 0.82, 0.70)
PURPLE = (0.65, 0.52, 0.85)
ORANGE = (1.0, 0.55, 0.25)
PINK = (0.92, 0.42, 0.65)
FONT = "Inter"
MONO = "DejaVu Sans Mono"


def clamp(x, a=0.0, b=1.0):
    return a if x < a else b if x > b else x


def ease(x):
    x = clamp(x)
    return x * x * (3 - 2 * x)


def lerp(a, b, p):
    return a + (b - a) * p


def mix(c1, c2, p):
    return tuple(lerp(x, y, p) for x, y in zip(c1, c2))


# ---------- narration ----------
def synth(text):
    key = hashlib.sha1(text.encode()).hexdigest()[:16]
    path = f"{CACHE}/{key}.wav"
    if not os.path.exists(path):
        subprocess.run(["python3", "-m", "piper", "-m", VOICE, "-f", path, "--length_scale", "1.0"],
                       input=text.encode(), check=True, capture_output=True)
    with wave.open(path) as w:
        sr = w.getframerate()
        data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    return data, sr


class Scene:
    """lines: list of (spoken, caption) or strings. draw(c, t, s) draws one frame."""

    def __init__(self, name, lines, draw, lead=0.5, gap=0.35, tail=0.9, min_len=0):
        self.name, self.draw = name, draw
        self.lines = [(l, l) if isinstance(l, str) else l for l in lines]
        self.lead, self.gap, self.tail, self.min_len = lead, gap, tail, min_len

    def build(self):
        self.cues, self.ends, chunks, t = [], [], [], self.lead
        sr = 22050
        for spoken, _ in self.lines:
            data, sr = synth(spoken)
            self.cues.append(t)
            d = len(data) / sr
            self.ends.append(t + d)
            chunks.append((t, data))
            t += d + self.gap
        T = max(t - self.gap + self.tail, self.min_len)
        self.frames = int(round(T * FPS))
        self.T = self.frames / FPS
        audio = np.zeros(int(round(self.T * sr)), dtype=np.int16)
        for st, data in chunks:
            i = int(st * sr)
            audio[i:i + len(data)] = data[:max(0, len(audio) - i)]
        self.audio, self.sr = audio, sr
        return self

    def c(self, i):
        return self.cues[i]

    def p(self, i, off=0.0, dur=0.8):
        """eased progress starting at cue i (+off seconds), lasting dur."""
        return ease((self.t - self.cues[i] - off) / dur)

    def at(self, sec, dur=0.8):
        return ease((self.t - sec) / dur)


# ---------- drawing helpers ----------
def font(c, size, bold=False, mono=False):
    c.select_font_face(MONO if mono else FONT, cairo.FONT_SLANT_NORMAL,
                       cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
    c.set_font_size(size)


def text(c, s, x, y, size=40, color=WHITE, alpha=1.0, anchor="c", bold=False, mono=False):
    if alpha <= 0.003:
        return 0
    font(c, size, bold, mono)
    e = c.text_extents(s)
    fe = c.font_extents()
    if anchor == "c":
        tx = x - e[4] / 2
    elif anchor == "r":
        tx = x - e[4]
    else:
        tx = x
    ty = y + (fe[0] - fe[1]) / 2
    c.set_source_rgba(*color, alpha)
    c.move_to(tx, ty)
    c.show_text(s)
    return e[4]


def text_w(c, s, size=40, bold=False, mono=False):
    font(c, size, bold, mono)
    return c.text_extents(s)[4]


def wrap(c, s, maxw, size, bold=False):
    font(c, size, bold)
    words, lines, cur = s.split(), [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if c.text_extents(t)[4] > maxw and cur:
            lines.append(cur)
            cur = w
        else:
            cur = t
    if cur:
        lines.append(cur)
    return lines


def rrect(c, x, y, w, h, r):
    r = min(r, w / 2, h / 2)
    c.new_path()
    c.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    c.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    c.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    c.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    c.close_path()


def box(c, x, y, w, h, color, p=1.0, fill=0.14, r=16, lw=3, alpha=1.0, dash=False):
    """Box centred at (x,y). p draws the outline on, then fades the fill in."""
    if p <= 0 or alpha <= 0:
        return
    x0, y0 = x - w / 2, y - h / 2
    rrect(c, x0, y0, w, h, r)
    c.set_source_rgba(*color, fill * alpha * ease((p - 0.4) / 0.6))
    c.fill_preserve()
    per = 2 * (w + h)
    c.set_line_width(lw)
    c.set_source_rgba(*color, alpha)
    if dash:
        c.set_dash([12, 9])
    elif p < 1:
        c.set_dash([per * ease(p / 0.7), per * 2])
    c.stroke()
    c.set_dash([])


def label_box(c, x, y, w, h, title, color, p=1.0, sub=None, alpha=1.0, size=38, fill=0.14, sub_size=26, dash=False):
    box(c, x, y, w, h, color, p, fill=fill, alpha=alpha, dash=dash)
    a = alpha * ease((p - 0.3) / 0.7)
    if sub:
        text(c, title, x, y - sub_size * 0.65, size, WHITE, a, bold=True)
        text(c, sub, x, y + size * 0.62, sub_size, GREY, a)
    else:
        text(c, title, x, y, size, WHITE, a, bold=True)


def line(c, x1, y1, x2, y2, color, lw=3, alpha=1.0, dash=None):
    c.set_source_rgba(*color, alpha)
    c.set_line_width(lw)
    if dash:
        c.set_dash(dash)
    c.move_to(x1, y1)
    c.line_to(x2, y2)
    c.stroke()
    c.set_dash([])


def arrow(c, x1, y1, x2, y2, color=GREY, p=1.0, lw=4, alpha=1.0, head=18, label=None, lsize=26, loff=-24):
    if p <= 0 or alpha <= 0:
        return
    ex, ey = lerp(x1, x2, p), lerp(y1, y2, p)
    ang = math.atan2(ey - y1, ex - x1)
    bx, by = ex - head * 0.8 * math.cos(ang), ey - head * 0.8 * math.sin(ang)
    line(c, x1, y1, bx, by, color, lw, alpha)
    c.set_source_rgba(*color, alpha)
    c.move_to(ex, ey)
    c.line_to(ex - head * math.cos(ang - 0.42), ey - head * math.sin(ang - 0.42))
    c.line_to(ex - head * math.cos(ang + 0.42), ey - head * math.sin(ang + 0.42))
    c.close_path()
    c.fill()
    if label:
        mx, my = (x1 + x2) / 2, (y1 + y2) / 2
        text(c, label, mx, my + loff, lsize, GREY, alpha * ease((p - 0.5) / 0.5))


def pill(c, x, y, s, color, alpha=1.0, size=32, mono=True, w=None, h=None, fill=0.9, tcolor=None):
    if alpha <= 0:
        return
    tw = text_w(c, s, size, bold=not mono, mono=mono)
    w = w or tw + size * 1.1
    h = h or size * 1.7
    rrect(c, x - w / 2, y - h / 2, w, h, h / 2.6)
    c.set_source_rgba(*color, alpha * fill)
    c.fill()
    text(c, s, x, y, size, tcolor or (0.07, 0.07, 0.08), alpha, mono=mono, bold=not mono)


def check(c, x, y, s, color=GREEN, p=1.0, lw=8):
    if p <= 0:
        return
    pts = [(x - s * 0.5, y), (x - s * 0.15, y + s * 0.35), (x + s * 0.55, y - s * 0.45)]
    c.set_source_rgba(*color, 1)
    c.set_line_width(lw)
    c.set_line_cap(cairo.LINE_CAP_ROUND)
    c.set_line_join(cairo.LINE_JOIN_ROUND)
    l1 = math.dist(pts[0], pts[1])
    l2 = math.dist(pts[1], pts[2])
    d = (l1 + l2) * ease(p)
    c.move_to(*pts[0])
    if d <= l1:
        q = d / l1
        c.line_to(lerp(pts[0][0], pts[1][0], q), lerp(pts[0][1], pts[1][1], q))
    else:
        c.line_to(*pts[1])
        q = (d - l1) / l2
        c.line_to(lerp(pts[1][0], pts[2][0], q), lerp(pts[1][1], pts[2][1], q))
    c.stroke()
    c.set_line_cap(cairo.LINE_CAP_BUTT)


def cross(c, x, y, s, color=RED, p=1.0, lw=8):
    if p <= 0:
        return
    c.set_source_rgba(*color, 1)
    c.set_line_width(lw)
    c.set_line_cap(cairo.LINE_CAP_ROUND)
    q1, q2 = ease(p / 0.5), ease((p - 0.5) / 0.5)
    c.move_to(x - s / 2, y - s / 2)
    c.line_to(x - s / 2 + s * q1, y - s / 2 + s * q1)
    c.stroke()
    if q2 > 0:
        c.move_to(x + s / 2, y - s / 2)
        c.line_to(x + s / 2 - s * q2, y - s / 2 + s * q2)
        c.stroke()
    c.set_line_cap(cairo.LINE_CAP_BUTT)


def circle(c, x, y, r, color, alpha=1.0, fill=True, lw=3):
    c.new_path()
    c.arc(x, y, r, 0, 2 * math.pi)
    c.set_source_rgba(*color, alpha)
    if fill:
        c.fill()
    else:
        c.set_line_width(lw)
        c.stroke()


def num_badge(c, x, y, n, color, alpha=1.0, r=26):
    circle(c, x, y, r, color, alpha)
    text(c, str(n), x, y + 1, r * 1.15, (0.07, 0.07, 0.08), alpha, bold=True)


def title_card(c, s, title, sub, color=BLUE):
    a = s.p(0, -0.4, 1.0)
    text(c, title, W / 2, H / 2 - 60, 120, WHITE, a, bold=True)
    w = text_w(c, title, 120, bold=True)
    line(c, W / 2 - w / 2 * a, H / 2 + 20, W / 2 + w / 2 * a, H / 2 + 20, color, 5, a)
    text(c, sub, W / 2, H / 2 + 90, 44, GREY, s.p(0, 0.3, 1.0))


def end_card(c, s, title, url, note=None, color=BLUE):
    a = s.p(0, -0.4, 1.0)
    text(c, title, W / 2, H / 2 - 80, 96, WHITE, a, bold=True)
    pill(c, W / 2, H / 2 + 40, url, color, s.p(0, 0.4, 0.8), size=40)
    if note:
        text(c, note, W / 2, H / 2 + 140, 34, GREY, s.p(0, 1.0, 0.8))


# ---------- rendering ----------
def caption(c, s, t):
    for i, (st, en) in enumerate(zip(s.cues, s.ends)):
        if st - 0.15 <= t <= en + 0.35:
            a = clamp((t - st + 0.15) / 0.25) * clamp((en + 0.35 - t) / 0.25)
            cap = s.lines[i][1]
            if not cap:
                return
            lines = wrap(c, cap, 1500, 34)
            y0 = H - 40 - 46 * len(lines)
            rrect(c, W / 2 - 820, y0 - 16, 1640, 46 * len(lines) + 20, 14)
            c.set_source_rgba(0, 0, 0, 0.55 * a)
            c.fill()
            for k, l in enumerate(lines):
                text(c, l, W / 2, y0 + 8 + 46 * k + 12, 34, WHITE, 0.95 * a)
            return


def render(scenes, out, only=None, stills=None):
    """Render scenes to out.mp4. stills: list of (scene_name, seconds) to save as PNGs instead."""
    work = out + ".parts"
    os.makedirs(work, exist_ok=True)
    for s in scenes:
        s.build()
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    c = cairo.Context(surf)
    c.set_antialias(cairo.ANTIALIAS_GOOD)

    def frame(s, t):
        s.t = t
        c.set_source_rgb(*BG)
        c.paint()
        c.save()
        s.draw(c, t, s)
        c.restore()
        caption(c, s, t)
        f = min(clamp(t / 0.35), clamp((s.T - t) / 0.35))
        if f < 1:
            c.set_source_rgba(*BG, 1 - f)
            c.paint()

    if stills:
        byname = {s.name: s for s in scenes}
        paths = []
        for name, t in stills:
            frame(byname[name], t)
            p = f"{work}/still-{name}-{t:.1f}.png"
            surf.write_to_png(p)
            paths.append(p)
        return paths

    total = 0
    for i, s in enumerate(scenes):
        part = f"{work}/{i:02d}-{s.name}.mp4"
        total += s.T
        if only and s.name not in only and os.path.exists(part):
            continue
        tmp = part[:-4] + ".tmp.mp4"
        ff = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgra",
                               "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-crf", "20",
                               "-preset", "veryfast", "-pix_fmt", "yuv420p", "-r", str(FPS), tmp],
                              stdin=subprocess.PIPE)
        for k in range(s.frames):
            frame(s, k / FPS)
            surf.flush()
            ff.stdin.write(bytes(surf.get_data()))
        ff.stdin.close()
        if ff.wait() == 0:
            os.replace(tmp, part)
        else:
            raise SystemExit(f"ffmpeg failed on {s.name}")
        print(f"  {s.name}: {s.T:.1f}s", flush=True)
    # audio
    audio = np.concatenate([s.audio for s in scenes])
    wav = f"{work}/audio.wav"
    with wave.open(wav, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(scenes[0].sr)
        w.writeframes(audio.tobytes())
    lst = f"{work}/list.txt"
    with open(lst, "w") as f:
        for i, s in enumerate(scenes):
            f.write(f"file '{os.path.abspath(f'{work}/{i:02d}-{s.name}.mp4')}'\n")
    video = f"{work}/video.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", video], check=True)
    tmp = out[:-4] + ".tmp.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", video, "-i", wav, "-map", "0:v", "-map", "1:a",
                    "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-af", "loudnorm=I=-16:TP=-1.5",
                    "-movflags", "+faststart", "-shortest", tmp], check=True)
    os.replace(tmp, out)
    print(f"{out}: {total:.1f}s")
