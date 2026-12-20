import sys
from engine import *


def service(c, x, y, name, color, p=1.0, w=250, h=100, alpha=1.0):
    label_box(c, x, y, w, h, name, color, p, alpha=alpha, size=32)


def flow_dots(c, x1, y1, x2, y2, t, color, n=5, speed=0.6, alpha=1.0, r=7):
    for k in range(n):
        q = (t * speed + k / n) % 1.0
        circle(c, lerp(x1, x2, q), lerp(y1, y2, q), r, color, alpha * min(1, q * 6, (1 - q) * 6))


def gauge(c, x, y, value_ms, max_ms, color, label, alpha=1.0, w=520):
    rrect(c, x - w / 2, y - 18, w, 36, 18)
    c.set_source_rgba(*DIM, alpha * 0.6)
    c.fill()
    f = clamp(value_ms / max_ms)
    if f > 0:
        rrect(c, x - w / 2, y - 18, max(36, w * f), 36, 18)
        c.set_source_rgba(*color, alpha)
        c.fill()
    text(c, label, x - w / 2, y - 50, 28, GREY, alpha, anchor="l")
    text(c, f"{value_ms:,.0f} ms", x + w / 2, y - 50, 32, color, alpha, anchor="r", bold=True)


# ---------------- 1. title ----------------
def d_title(c, t, s):
    title_card(c, s, "prodproxy", "production evidence for AI coding agents", GREEN)


title = Scene("title", [
    "prodproxy gives an AI coding agent the one thing it's missing when it fixes a production bug: production.",
], d_title, tail=1.2)


# ---------------- 2. the problem ----------------
def d_problem(c, t, s):
    a = s.p(0, -0.3)
    text(c, "production", 560, 170, 30, GREY, a)
    box(c, 560, 400, 900, 380, GREY, a, fill=0.03, dash=True)
    service(c, 260, 400, "frontend", BLUE, a)
    service(c, 560, 400, "checkout", YELLOW, a)
    down = s.p(0, 2.2)
    service(c, 860, 400, "payment", mix(GREEN, RED, down), a)
    arrow(c, 390, 400, 430, 400, GREY, a)
    arrow(c, 690, 400, 730, 400, GREY, a)
    cross(c, 860, 400, 60, RED, s.p(0, 2.4))
    flow_dots(c, 20, 400, 128, 400, t, BLUE, n=3, alpha=a)
    lat = lerp(140, 8034, s.p(0, 2.8, 2.0))
    gauge(c, 560, 680, lat, 8500, mix(GREEN, RED, clamp(lat / 8000)), "checkout p95 latency", a)
    # the agent
    g = s.p(1, -0.2)
    if g > 0:
        box(c, 1450, 430, 560, 440, PURPLE, g, fill=0.08)
        text(c, "coding agent", 1450, 180, 30, GREY, g)
        for i in range(7):
            w = [380, 300, 420, 260, 340, 400, 220][i]
            rrect(c, 1450 - 230, 260 + 48 * i, w * g, 18, 9)
            c.set_source_rgba(*GREY, 0.35 * g)
            c.fill()
        text(c, "?", 1600, 330, 90, YELLOW, s.p(1, 2.5), bold=True)
        q = s.p(1, 4.8)
        if q > 0:
            c.save()
            c.translate(1450, 560)
            c.rotate(-0.12)
            box(c, 0, 0, 280, 80, RED, q, fill=0.15, lw=4)
            text(c, "fixed?", 0, 0, 44, RED, q, bold=True)
            c.restore()


problem = Scene("problem", [
    "Picture an online shop. While the payment service is down, checkouts hang for eight seconds.",
    "A coding agent gets the ticket. It can read the code, but it can't see production. So it guesses, and says "
    "fixed, with nothing to prove it.",
], d_problem, tail=1.2)


# ---------------- 3. read production ----------------
def d_read(c, t, s):
    service(c, 300, 420, "production", GREY, 1, w=300, h=380)
    label_box(c, 960, 420, 300, 160, "prodproxy", GREEN, s.p(0, -0.3), size=40)
    label_box(c, 1620, 420, 300, 160, "agent", PURPLE, 1, size=40)
    ok = s.p(0, 1.6)
    pill(c, 960, 260, "may I read?", YELLOW, s.p(0, 0.8), size=28, mono=False)
    check(c, 1080, 260, 30, GREEN, ok, lw=6)
    chips = [("traces", BLUE), ("logs", TEAL), ("metrics", ORANGE), ("database shape", PINK)]
    for i, (name, col) in enumerate(chips):
        q = s.p(0, 3.0 + 0.7 * i, 1.4)
        y = 300 + 80 * i
        x = lerp(300, 780, q)
        pill(c, x, y, name, col, min(1, q * 3) * (1 - ease((q - 0.9) / 0.1)), size=26, mono=False)
    lock = s.p(0, 3.0)
    if lock > 0:
        pill(c, 300, 660, "read-only", GREY, lock, size=26, mono=False)
    sm = s.p(1, 0)
    if sm > 0:
        arrow(c, 1115, 420, 1465, 420, GREEN, sm, label="summaries, never rows", lsize=28, loff=-30)
        flow_dots(c, 1120, 420, 1460, 420, t, GREEN, alpha=sm)


read = Scene("read", [
    "With prodproxy, the agent first asks for a yes, and then reads production, read-only: traces, logs, metrics, "
    "and the shape of the database.",
    "What comes back is summaries, never rows.",
], d_read, tail=1.0)


# ---------------- 4. replica + 5. replay ----------------
def laptop(c, a):
    box(c, 960, 430, 1500, 620, GREY, a, fill=0.03, dash=True)
    text(c, "your laptop", 960, 100, 30, GREY, a)


def d_replica(c, t, s):
    laptop(c, 1)
    b = s.p(0, 0.8, 1.2)
    service(c, 960, 430, "checkout (copy)", YELLOW, b, w=330)
    text(c, "built from the code being changed", 960, 510, 24, GREY, s.p(0, 2.0))
    service(c, 520, 430, "frontend", BLUE, s.p(0, 3.0))
    service(c, 1400, 430, "payment", GREEN, s.p(0, 3.4))
    arrow(c, 650, 430, 790, 430, GREY, s.p(0, 3.6))
    arrow(c, 1130, 430, 1270, 430, GREY, s.p(0, 3.8))
    # replay
    r = s.p(1, 0)
    if r > 0:
        flow_dots(c, 240, 430, 390, 430, t, BLUE, n=6, speed=0.9, alpha=r)
        text(c, "production's traffic shape", 230, 370, 24, BLUE, r, anchor="l")
        cut = s.p(1, 3.5)
        cross(c, 1200, 430, 50, RED, cut)
        # timeline
        tl = s.p(1, 2.5)
        x0, x1, y = 560, 1360, 640
        line(c, x0, y, x1, y, GREY, 3, tl)
        rrect(c, lerp(x0, x1, 0.25), y - 14, (x1 - x0) * 0.3, 28, 8)
        c.set_source_rgba(*RED, 0.85 * tl)
        c.fill()
        text(c, "payment down 66 s", lerp(x0, x1, 0.4), y + 45, 26, RED, tl)
        text(c, "load's clock", x0 - 20, y, 24, GREY, tl, anchor="r")
        if tl > 0:
            px = lerp(x0, x1, clamp((t - s.c(1) - 2.5) / 6.0))
            circle(c, px, y, 10, WHITE, tl)


replica = Scene("replica", [
    "Then it builds a copy of the service on the laptop, from the code being changed, next to its real neighbours.",
    "And it replays production at the copy: the same traffic shape, and the outage itself, payment cut off for "
    "sixty-six seconds, on the load's clock.",
], d_replica, tail=1.5)


# ---------------- 6. reproduce, fix, prove ----------------
def d_prove(c, t, s):
    steps = [("reproduce", RED), ("fix the code", PURPLE), ("rebuild", YELLOW), ("replay", BLUE), ("compare", GREEN)]
    widths = [60 + text_w(c, n, 32, bold=True) for n, _ in steps]
    gap = 70
    x = (W - sum(widths) - gap * 4) / 2
    for i, (name, col) in enumerate(steps):
        q = s.p(0 if i == 0 else 1, 0.4 + (0 if i == 0 else 0.9 * (i - 1)))
        num_badge(c, x + 26, 200, i + 1, col, q)
        text(c, name, x + 60, 200, 32, WHITE, q, anchor="l", bold=True)
        x += widths[i]
        if i < 4:
            arrow(c, x + 10, 200, x + gap - 10, 200, GREY, ease((q - 0.5) / 0.5), lw=3, head=12)
        x += gap
    lp = s.p(2, 0.5)
    if lp > 0:  # the loop back from compare to fix
        c.set_source_rgba(*GREY, lp)
        c.set_line_width(3)
        c.set_dash([10, 8])
        c.move_to(1530, 235)
        c.curve_to(1530, 320, 760, 320, 760, 235)
        c.stroke()
        c.set_dash([])
        text(c, "until it holds", 1145, 330, 26, GREY, lp)
    gauge(c, 960, 520, 8034, 8500, RED, "before the fix: checkout p95", s.p(0, 1.4), w=1100)
    after = s.p(1, 4.6)
    gauge(c, 960, 700, lerp(8034, 478, after), 8500, mix(RED, GREEN, after), "after the fix, same outage, same load", s.p(1, 4.2), w=1100)
    st = s.p(2, 1.6)
    if st > 0:
        c.save()
        c.translate(1560, 860)
        c.rotate(-0.08)
        box(c, 0, 0, 300, 76, GREEN, st, fill=0.15, lw=4)
        text(c, "proved", 0, 0, 42, GREEN, st, bold=True)
        c.restore()


prove = Scene("prove", [
    "Step one is to reproduce. Before any fix, the copy shows the bug: checkout's p95 is eight thousand milliseconds.",
    "Then the agent changes the code. prodproxy rebuilds the copy, replays the same outage and load, and compares: "
    "four hundred and seventy-eight milliseconds.",
    "If the fix doesn't hold, the loop goes round again. When it does, it's proved, not claimed.",
], d_prove, tail=1.4)


# ---------------- 7. memory ----------------
def d_memory(c, t, s):
    text(c, "project memory, on your machine", W / 2, 140, 40, WHITE, s.p(0, -0.3), bold=True)
    gate = s.p(1, 0)
    # the gate
    box(c, 960, 470, 300, 300, YELLOW, gate, fill=0.06)
    text(c, "proven by", 960, 440, 28, GREY, gate)
    text(c, "a local replay?", 960, 485, 28, GREY, gate)
    # cards arriving
    cards = [("before/after proved", True), ("a guess", False), ("before/after proved", True)]
    for i, (lab, ok) in enumerate(cards):
        st = s.c(1) + 1.0 + 1.6 * i
        f = ease((t - st) / 1.0)
        if f <= 0:
            continue
        x = lerp(300, 960, min(1, f * 1.6))
        y = 470
        if f > 0.62:
            g = ease((f - 0.62) / 0.38)
            x = lerp(960, 1560 if ok else 960, g)
            y = lerp(470, 330 + 120 * (i // 2) if ok else 780, g)
        col = GREEN if ok else RED
        pill(c, x, y, lab, col, 1 if ok else 1 - 0.6 * ease((f - 0.8) / 0.2), size=24, mono=False)
    text(c, "remembered", 1560, 220, 28, GREEN, s.p(1, 2.0))
    text(c, "quarantined", 960, 840, 26, RED, s.p(1, 3.6))
    # fuzzy recall
    r = s.p(2, 0.3)
    if r > 0:
        pill(c, 1560, 760, "new ticket: checkout hangs", PURPLE, r, size=24, mono=False)
        arrow(c, 1560, 725, 1560, 480, PURPLE, s.p(2, 1.5), lw=3)
        text(c, "fuzzy match:", 1600, 590, 26, PURPLE, s.p(2, 2.2), anchor="l")
        text(c, "newest fix that held", 1600, 625, 26, PURPLE, s.p(2, 2.2), anchor="l")


memory = Scene("memory", [
    "Every fix is remembered on the developer's machine, so the next task starts ahead.",
    "But only runs that prove themselves get in. A guess, even a confident one, is quarantined.",
    "Next time, a similar problem is matched by a fuzzy key, and the newest fix that held comes back.",
], d_memory, tail=1.3)


# ---------------- 8. results ----------------
def d_results(c, t, s):
    text(c, "Blind trials on LSM-DB's bugs", W / 2, 150, 52, WHITE, s.p(0, -0.3), bold=True)
    text(c, "same ticket, hidden judge, six runs", W / 2, 215, 30, GREY, s.p(0, 0.5))
    rows = [("plain Claude Code", [1, 1, 1, 1, 0, 0], s.p(1, 0)), ("with prodproxy", [1, 1, 1, 1, 1, 1], s.p(2, 0))]
    for j, (name, res, a) in enumerate(rows):
        y = 420 + 200 * j
        text(c, name, 560, y, 40, WHITE, a, anchor="r", bold=True)
        for i, ok in enumerate(res):
            x = 680 + 140 * i
            q = ease((a * 2.2 - i * 0.25))
            circle(c, x, y, 52, GREEN if ok else RED, 0.18 * q)
            circle(c, x, y, 52, GREEN if ok else RED, q, fill=False, lw=4)
            (check if ok else cross)(c, x, y, 44, GREEN if ok else RED, q, lw=7)
        text(c, f"{sum(res)} of 6", 1600, y, 40, GREEN if sum(res) == 6 else YELLOW, a, bold=True)
    text(c, "a small sample, on one project: the trials continue", W / 2, 860, 30, GREY, s.p(3, 0))


results = Scene("results", [
    "Does it help? In blind trials on LSM-DB's bugs, each judged by a hidden test:",
    "plain Claude Code got four of six right.",
    "With prodproxy, six of six.",
    "A small sample, on one project, and the trials continue.",
], d_results, tail=1.2)


def d_end(c, t, s):
    end_card(c, s, "prodproxy", "github.com/ingaleniranjan365/prodproxy", "MCP server for coding agents · Apache 2.0", GREEN)


end = Scene("end", ["prodproxy is open source, under the Apache 2.0 license."], d_end, tail=2.5)

SCENES = [title, problem, read, replica, prove, memory, results, end]

if __name__ == "__main__":
    out = "/home/claude/videos/out/prodproxy-explainer.mp4"
    os.makedirs(os.path.dirname(out), exist_ok=True)
    if len(sys.argv) > 1 and sys.argv[1] == "stills":
        pts = [x.split("@") for x in sys.argv[2:]]
        print("\n".join(render(SCENES, out, stills=[(n, float(tt)) for n, tt in pts])))
        for sc in SCENES:
            print(sc.name, round(sc.T, 1), [round(x, 1) for x in sc.cues])
    else:
        render(SCENES, out, only=sys.argv[1:] or None)
