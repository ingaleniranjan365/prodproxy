import sys
from engine import *

KEYC = {"A": BLUE, "B": YELLOW, "C": GREEN, "D": PURPLE, "E": TEAL, "F": PINK, "G": ORANGE}


def kv(c, x, y, k, v, alpha=1.0, size=30, w=None):
    pill(c, x, y, f"{k}={v}", KEYC.get(k, WHITE), alpha, size=size, w=w)


# ---------------- 1. title ----------------
def d_title(c, t, s):
    a0 = 1 - s.p(1, -0.2, 0.6)
    title_card_alpha = a0
    c.save()
    c.push_group()
    title_card(c, s, "LSM-DB", "a key-value database on a log-structured merge tree")
    c.pop_group_to_source()
    c.paint_with_alpha(title_card_alpha)
    c.restore()
    # key -> newest value
    a = s.p(1, 0.2) * (1 - s.p(2, -0.2, 0.6))
    if a > 0:
        pill(c, 520, 470, "id0001", BLUE, a, size=40)
        arrow(c, 640, 470, 860, 470, GREY, a, label="PUT")
        v1 = s.p(1, 0.8)
        v2 = s.p(1, 2.2)
        pill(c, 1110, 470 + 90 * v2, '{"campaigns":[1,2,3]}', mix(WHITE, DIM, v2), a * v1, size=30)
        text(c, "10:00", 1420, 470 + 90 * v2, 26, GREY, a * v1, anchor="l")
        pill(c, 1110, 470 - 60 * (1 - v2), '{"campaigns":[4,5]}', YELLOW, a * v2, size=30)
        text(c, "10:05  newest", 1420, 470 - 60 * (1 - v2), 26, YELLOW, a * v2, anchor="l")
        g = s.p(1, 3.6)
        pill(c, 520, 700, "GET id0001", BLUE, a * g, size=34)
        arrow(c, 700, 700, 900, 700, GREY, a * g)
        pill(c, 1110, 700, '{"campaigns":[4,5]}', YELLOW, a * s.p(1, 4.2), size=30)
    # the competition
    b = s.p(2, 0)
    if b > 0:
        text(c, "Built in 2023 for a competition", W / 2, 230, 60, WHITE, b, bold=True)
        reqs = [("1", "keep the newest value", "for every key, values arriving out of order", BLUE),
                ("2", "a quarter in memory", "memory for only 1/4 of the data", YELLOW),
                ("3", "survive", "restarts and crashes, without losing writes", GREEN)]
        for i, (n, h, sub, col) in enumerate(reqs):
            q = s.p(2, 1.0 + 1.4 * i)
            x = 400 + 560 * i
            box(c, x, 540, 500, 300, col, q)
            num_badge(c, x, 440, n, col, q)
            text(c, h, x, 530, 40, WHITE, q, bold=True)
            for k, l in enumerate(wrap(c, sub, 420, 28)):
                text(c, l, x, 595 + 38 * k, 28, GREY, q)


title = Scene("title", [
    "LSM-DB is a key-value database, written in Java.",
    "Store a value for a key. Ask for the key later, and you get the newest value.",
    "It was built in 2023 for a competition: keep the newest value for each key, with only a quarter of the data "
    "in memory, and survive crashes.",
], d_title)

# ---------------- 2. write path ----------------
MEM_X, MEM_Y, MEM_W, MEM_H = 1160, 300, 520, 400
WAL_Y, WAL_X0, SLOT = 800, 520, 150
IN_X, IN_Y = 270, 300


def memory_disk(c, a=1.0):
    line(c, 120, 590, 1800, 590, DIM, 2, a, dash=[10, 10])
    text(c, "memory", 130, 560, 26, GREY, a, anchor="l")
    text(c, "disk", 130, 625, 26, GREY, a, anchor="l")


def d_write(c, t, s):
    memory_disk(c, s.p(0, 0))
    writes = [("B", 9 - 2, s.c(0) + 0.4, s.c(1) + 0.3, s.c(2) + 0.3)]
    base = s.c(4) + 0.4
    for k, (key, val) in enumerate([("D", 2), ("A", 5), ("B", 9)]):
        b = base + 1.6 * k
        writes.append((key, val, b, b + 0.45, b + 0.95))
    # frames
    label_box(c, MEM_X, MEM_Y, MEM_W, MEM_H, "", BLUE, s.p(2, -0.2))
    text(c, "Memtable", MEM_X, MEM_Y - MEM_H / 2 - 40, 38, WHITE, s.p(2, 0), bold=True)
    text(c, "sorted by key, in memory", MEM_X, MEM_Y + MEM_H / 2 + 36, 26, GREY, s.p(2, 0.2))
    wa = s.p(1, -0.2)
    box(c, (WAL_X0 - 90 + 1700) / 2, WAL_Y, 1700 - WAL_X0 + 90, 120, TEAL, wa)
    text(c, "Write-ahead log", WAL_X0 - 70, WAL_Y - 95, 38, WHITE, wa, anchor="l", bold=True)
    text(c, "a file on disk that only grows", WAL_X0 + 260, WAL_Y - 95, 26, GREY, wa, anchor="l")
    # append arrow hint
    if wa > 0:
        arrow(c, 1520, WAL_Y + 90, 1680, WAL_Y + 90, TEAL, s.p(1, 1.2), lw=3, label="append", loff=26)
    # memtable rows: smooth insert in sorted order
    keys = sorted({w[0] for w in writes})
    arr = {k: 0.0 for k in keys}
    vals = {}
    for key, val, ta, tw, tm in writes:
        p = ease((t - tm - 0.45) / 0.45)
        arr[key] = max(arr[key], p)
        if t >= tm + 0.6:
            vals[key] = (val, tm)
    top = MEM_Y - MEM_H / 2 + 60
    for key in keys:
        if arr[key] <= 0:
            continue
        y = top + 95 * sum(arr[j] for j in keys if j < key)
        v, tm = vals.get(key, (None, 0))
        if v is None:
            continue
        flash = 1 - ease((t - tm - 0.6) / 0.8)
        if flash > 0 and key == "B" and v == 9:
            box(c, MEM_X, y, 300, 70, YELLOW, 1, fill=0.3 * flash, alpha=flash)
        kv(c, MEM_X, y, key, v, arr[key], size=34, w=200)
    # WAL slots
    for i, (key, val, ta, tw, tm) in enumerate(writes):
        sx = WAL_X0 + SLOT * i
        landed = ease((t - tw - 0.55) / 0.2)
        if landed > 0:
            kv(c, sx, WAL_Y, key, val, landed, size=28, w=120)
    # flying pills
    for i, (key, val, ta, tw, tm) in enumerate(writes):
        sx = WAL_X0 + SLOT * i
        ap = ease((t - ta) / 0.4)
        if ap <= 0:
            continue
        # copy to WAL
        f = ease((t - tw) / 0.6)
        if 0 < f < 1:
            kv(c, lerp(IN_X, sx, f), lerp(IN_Y, WAL_Y, f), key, val, 1, size=34, w=150)
        # original to memtable
        m = ease((t - tm) / 0.6)
        ty = top + 95 * sum(arr[j] for j in keys if j < key) if arr[key] > 0 else top + 95 * sum(1 for j in keys if j < key and vals.get(j))
        if m < 1:
            kv(c, lerp(IN_X, MEM_X, m), lerp(IN_Y, ty, m), key, val, ap * (1 - ease((t - tm - 0.55) / 0.1)), size=34, w=150)
        if i == 0:
            text(c, "PUT", IN_X, IN_Y - 70, 28, GREY, ap * (1 - m))
    # OK
    ok = s.p(3, 0)
    if ok > 0:
        fade = 1 - s.p(4, 0, 0.5)
        pill(c, IN_X, IN_Y + 150, "200 OK", GREEN, ok * fade, size=36, mono=False)
        check(c, IN_X - 150, IN_Y + 150, 34, GREEN, ok * fade, lw=6)
    for key, val, ta, tw, tm in writes[1:]:
        o = ease((t - tm - 0.6) / 0.2) * (1 - ease((t - tm - 1.3) / 0.3))
        if o > 0:
            pill(c, IN_X, IN_Y + 150, "OK", GREEN, o, size=30, mono=False)


write = Scene("write", [
    "Here's a write: key B gets the value 7.",
    "First, it's appended to the write-ahead log, a file on disk that only grows. Appending is the cheapest "
    "thing a disk can do.",
    "Then it goes into the memtable: a table in memory, kept sorted by key.",
    "Only when both are done does the server answer OK.",
    "More writes take the same path. A newer value simply replaces the old one.",
], d_write, tail=1.6)

# ---------------- 3. flush ----------------
SEG_X = 1400
SEGS = [("Segment 1", "A=1 B=7 C=3"), ("Segment 2", "A=5 B=9 D=2"), ("Segment 3", "C=4 F=1")]
SEG_Y = [800, 620, 440]


def segment(c, x, y, name, keys, alpha=1.0, p=1.0, hl=None, dim=None, w=560, h=130):
    box(c, x, y, w, h, GREEN, p, alpha=alpha)
    a = alpha * ease((p - 0.3) / 0.7)
    text(c, name, x - w / 2 + 24, y - h / 2 + 30, 26, GREY, a, anchor="l")
    items = keys.split()
    for i, it in enumerate(items):
        k, v = it.split("=")
        cx = x - w / 2 + 90 + 128 * i
        al = a * (0.3 if dim and it in dim else 1)
        kv(c, cx, y + 18, k, v, al, size=26, w=110)
        if hl and it in hl:
            box(c, cx, y + 18, 130, 62, YELLOW, 1, fill=0.0, alpha=a, lw=4, r=24)


def d_flush(c, t, s):
    text(c, "on disk", SEG_X, 330, 28, GREY, 1)
    mx, my = 560, 300
    box(c, mx, my, 440, 400, BLUE, 1)
    text(c, "Memtable", mx, my - 240, 38, WHITE, 1, bold=True)
    # fill gauge
    g = s.p(0, 0.5, 2.0)
    gx = mx + 260
    box(c, gx, my, 30, 400, GREY, 1, fill=0, r=10, lw=2)
    fl = g * (1 - s.p(1, 2.0, 0.6))
    rrect(c, gx - 12, my + 196 - 392 * fl, 24, 392 * fl, 8)
    c.set_source_rgba(*mix(GREEN, RED, fl), 0.9)
    c.fill()
    text(c, "full", gx + 40, my - 180, 24, RED, s.p(0, 2.2) * (1 - s.p(1, 2.0)), anchor="l")
    # WAL small
    wl = 1 - s.p(2, 1.5, 0.8)
    box(c, mx, 800, 600, 90, TEAL, 1)
    text(c, "Write-ahead log", mx, 715, 30, WHITE, 1, bold=True)
    for i, (k, v) in enumerate([("A", 1), ("B", 7), ("C", 3)]):
        kv(c, mx - 180 + 180 * i, 800, k, v, wl, size=26, w=120)
    if s.p(2, 1.5) > 0:
        text(c, "trimmed", mx, 800, 28, GREY, s.p(2, 2.2))
    # rows in memtable, then flushing into segments
    rows1 = [("A", 1), ("B", 7), ("C", 3)]
    f1 = s.p(1, 1.0, 1.2)
    for i, (k, v) in enumerate(rows1):
        x = lerp(mx, SEG_X - 190 + 128 * i, f1)
        y = lerp(my - 110 + 110 * i, SEG_Y[0] + 18, f1)
        kv(c, x, y, k, v, 1 - ease((f1 - 0.95) / 0.05), size=lerp(34, 26, f1), w=lerp(200, 110, f1))
    seg1 = ease((f1 - 0.9) / 0.1)
    if seg1 > 0:
        segment(c, SEG_X, SEG_Y[0], "Segment 1", "A=1 B=7 C=3", 1, seg1)
        text(c, "sorted, never changed", SEG_X, SEG_Y[0] + 100, 24, GREY, s.p(1, 3.0))
    # more segments
    for j in (1, 2):
        st = s.c(3) + 1.0 + 2.2 * (j - 1)
        name, keys = SEGS[j]
        items = [tuple(x.split("=")) for x in keys.split()]
        fill = ease((t - st) / 0.8)
        fly = ease((t - st - 0.9) / 0.9)
        for i, (k, v) in enumerate(items):
            if fly < 1:
                x = lerp(mx, SEG_X - 190 + 128 * i, fly)
                y = lerp(my - 110 + 110 * i, SEG_Y[j] + 18, fly)
                kv(c, x, y, k, v, fill, size=lerp(34, 26, fly), w=lerp(200, 110, fly))
        if fly > 0.9:
            segment(c, SEG_X, SEG_Y[j], name, keys, 1, ease((fly - 0.9) / 0.1))
    nt = s.p(3, 5.5)
    if nt > 0:
        arrow(c, SEG_X + 380, SEG_Y[0], SEG_X + 380, SEG_Y[2] - 40, GREY, nt, lw=3)
        text(c, "newer", SEG_X + 410, SEG_Y[2] - 10, 26, GREY, nt, anchor="l")


flush = Scene("flush", [
    "But memory is limited: a quarter of the data, by the rules.",
    "When the memtable fills up, it's written to disk in one go, as a sorted file called a segment, which never changes.",
    "The memtable starts empty, and the log is trimmed: those writes are safe in the segment.",
    "Keep writing, and segments pile up: one, two, three. The newest is always on top.",
], d_flush, tail=2.6)


# ---------------- 4. read path ----------------
def d_read(c, t, s):
    text(c, "on disk", SEG_X, 330, 28, GREY, 1)
    text(c, "in memory", 560, 520, 28, GREY, 1)
    mx, my = 560, 330
    box(c, mx, my, 440, 300, BLUE, 1)
    text(c, "Memtable", mx, my - 190, 38, WHITE, 1, bold=True)
    kv(c, mx, my - 60, "E", 6, 1, size=34, w=200)
    kv(c, mx, my + 50, "G", 2, 1, size=34, w=200)
    for j in range(3):
        name, keys = SEGS[j]
        hl = ["B=9"] if j == 1 and s.p(3, 3.2) > 0 else None
        dim = ["B=7"] if j == 0 and s.p(4, 1.5) > 0 else None
        segment(c, SEG_X, SEG_Y[j], name, keys, 1, 1, hl=hl, dim=dim)
        ix = s.p(2, 2.0 + 0.3 * j)
        pill(c, SEG_X + 340, SEG_Y[j] - 40, "index", GREY, ix, size=22, mono=False)
    # query path
    q0 = (250, 200)
    pts = [q0, (mx - 330, my), (SEG_X - 360, SEG_Y[2]), (SEG_X - 360, SEG_Y[1])]
    times = [s.c(0), s.c(1) + 0.2, s.c(3) + 0.2, s.c(3) + 1.8]
    x, y = pts[0]
    for i in range(1, 4):
        p = ease((t - times[i]) / 0.8)
        if p > 0:
            x, y = lerp(pts[i - 1][0], pts[i][0], p), lerp(pts[i - 1][1], pts[i][1], p)
    a = s.p(0, 0.3)
    pill(c, x, y, "GET B", YELLOW, a * (1 - s.p(4, 3.0)), size=34)
    cross(c, mx + 290, my, 40, RED, s.p(1, 1.4))
    cross(c, SEG_X - 360, SEG_Y[2] + 70, 36, RED, s.p(3, 1.2))
    check(c, SEG_X - 360, SEG_Y[1] + 70, 40, GREEN, s.p(3, 3.0))
    r = s.p(4, 0.2)
    if r > 0:
        arrow(c, SEG_X - 120, SEG_Y[1] + 60, 760, 760, YELLOW, r, lw=4)
        pill(c, 640, 760, "B = 9", YELLOW, s.p(4, 1.0), size=38)
    o = s.p(4, 1.8)
    if o > 0:
        text(c, "older B, never read", SEG_X - 50, SEG_Y[0] + 95, 26, GREY, o)


read = Scene("read", [
    "Now a read: what's the newest value of key B?",
    "Check the memtable first. B isn't there.",
    "Then the segments, newest first. An index makes each check a single jump.",
    "Segment three: no B. Segment two: there it is. B equals 9.",
    "The first match is the newest value, so the search stops. The older B in segment one is never read.",
], d_read, tail=1.4)


# ---------------- 5. merge ----------------
def d_merge(c, t, s):
    xs = [380, 960, 1540]
    up = s.p(2, 1.5, 1.0)
    for j in range(3):
        name, keys = SEGS[j]
        gone = []
        segment(c, xs[j], 330, name, keys, 1 - up, 1, w=500)
    # merge order: each key's newest version flies down; older ones get crossed
    merged = [("A", "5", 1, 0), ("B", "9", 1, 1), ("C", "4", 2, 0), ("D", "2", 1, 2), ("F", "1", 2, 1)]
    stale = {"A": [(0, 0)], "B": [(0, 1)], "C": [(0, 2)]}
    my = lerp(700, 520, up)
    mp = s.p(1, -0.3)
    box(c, W / 2, my, 800, 150, GREEN, mp)
    text(c, "Segment 4 (merged)" if up > 0.5 else "merged segment", W / 2 - 380, my - 45, 26, GREY, mp, anchor="l")
    for i, (k, v, sj, si) in enumerate(merged):
        st = s.c(1) + 1.5 + 1.0 * i
        f = ease((t - st) / 0.7)
        sx = xs[sj] - 250 + 90 + 128 * si
        tx = W / 2 - 300 + 150 * i
        if f > 0:
            kv(c, lerp(sx, tx, f), lerp(330 + 18, my + 18, f), k, v, 1, size=lerp(26, 32, f), w=lerp(110, 130, f))
        for (oj, oi) in stale.get(k, []):
            ox = xs[oj] - 250 + 90 + 128 * oi
            cross(c, ox, 348, 50, RED, ease((t - st - 0.3) / 0.4) * (1 - up), lw=6)
    if up > 0:
        text(c, "3 files became 1", W / 2, 760, 40, WHITE, up, bold=True)
        text(c, "old versions dropped: A=1, B=7, C=3", W / 2, 820, 30, GREY, up)


merge = Scene("merge", [
    "Over time, the same key ends up in several segments, and reads slow down.",
    "So in the background, a merge walks the segments together, in key order, and keeps only the newest "
    "version of each key.",
    "Old versions are dropped: three files become one.",
], d_merge, tail=1.5)


# ---------------- 6. crash and recovery ----------------
def d_crash(c, t, s):
    text(c, "in memory", 960, 540, 28, GREY, 1)
    mx, my = 960, 320
    rows = [("A", 5), ("B", 9), ("D", 2)]
    crash = s.p(0, 1.2, 0.6)
    rebuild = [s.c(1) + 1.2 + 0.9 * i for i in range(3)]
    box(c, mx, my, 440, 380, mix(BLUE, RED, crash * (1 - s.p(1, 0))), 1)
    text(c, "Memtable", mx, my - 230, 38, WHITE, 1, bold=True)
    for i, (k, v) in enumerate(rows):
        fall = crash
        y = my - 110 + 110 * i + 300 * fall * fall
        kv(c, mx + 40 * fall * (i - 1), y, k, v, 1 - fall, size=34, w=200)
    pill(c, 300, 320, "kill -9", RED, s.p(0, 0.6) * (1 - s.p(1, 0)), size=36)
    pill(c, 300, 320, "restart", GREEN, s.p(1, 0.2), size=36)
    box(c, mx, 800, 760, 110, TEAL, 1)
    text(c, "Write-ahead log", mx, 710, 32, WHITE, 1, bold=True)
    for i, (k, v) in enumerate(rows):
        lx = mx - 220 + 220 * i
        kv(c, lx, 800, k, v, 1, size=28, w=130)
        f = ease((t - rebuild[i]) / 0.8)
        if f > 0:
            kv(c, lerp(lx, mx, f), lerp(800, my - 110 + 110 * i, f), k, v, 1, size=lerp(28, 34, f), w=lerp(130, 200, f))
    for i in range(3):
        check(c, mx + 170, my - 110 + 110 * i, 30, GREEN, s.p(2, 0.4 + 0.3 * i), lw=6)


crash = Scene("crash", [
    "What if the process crashes? The memtable lived only in memory, so it's gone.",
    "On restart, LSM-DB reads the write-ahead log back, and rebuilds the memtable.",
    "Every write that got an OK comes back.",
], d_crash, tail=1.3)


# ---------------- 7. bugs ----------------
def d_bugs(c, t, s):
    text(c, "Bugs in the 2023 code", W / 2, 140, 60, WHITE, s.p(0, 0), bold=True)
    xs = [360, 960, 1560]
    heads = ["Restart", "Big values", "Merge order"]
    for i in range(3):
        q = s.p(i + 1, -0.2)
        box(c, xs[i], 540, 540, 560, RED, q, fill=0.08)
        num_badge(c, xs[i], 300, i + 1, RED, q)
        text(c, heads[i], xs[i], 370, 40, WHITE, q, bold=True)
    # 1: keys lost
    q = s.p(1, 0.5, 1.2)
    if q > 0:
        x = xs[0]
        rrect(c, x - 220, 470, 440, 60, 10)
        c.set_source_rgba(*GREEN, 0.8 * q)
        c.fill()
        lost = 9678 / 15000 * ease((t - s.c(1) - 1.5) / 1.5)
        rrect(c, x - 220, 470, 440 * lost, 60, 10)
        c.set_source_rgba(*RED, 0.95)
        c.fill()
        text(c, "15,000 keys written", x, 440, 26, GREY, q)
        text(c, f"{int(round(lost * 15000)):,} lost after a clean restart", x, 580, 28, RED, q, bold=True)
        text(c, "recovery failed on a short log", x, 650, 26, GREY, s.p(1, 2.5))
    # 2: 1000-byte slots
    q = s.p(2, 0.5)
    if q > 0:
        x = xs[1]
        for k in range(3):
            box(c, x - 150 + 150 * k, 500, 130, 70, TEAL, q, fill=0.2, r=8)
        text(c, "1,000-byte slots", x, 440, 26, GREY, q)
        big = s.p(2, 3.0)
        pill(c, x, 610, "4 KB value", ORANGE, big, size=30, w=360)
        text(c, "OK, then dropped", x, 690, 30, RED, s.p(2, 4.5), bold=True)
        cross(c, x + 210, 610, 34, RED, s.p(2, 4.5))
    # 3: text compare
    q = s.p(3, 0.5)
    if q > 0:
        x = xs[2]
        text(c, '"10" < "2"', x, 500, 64, YELLOW, q, mono=True)
        text(c, "segment numbers compared as text", x, 580, 26, GREY, q)
        text(c, "old values came back", x, 660, 30, RED, s.p(3, 3.5), bold=True)


bugs = Scene("bugs", [
    "But the 2023 code had bugs in exactly these places.",
    ("After a clean restart, recovery failed, and nine thousand six hundred and seventy eight of fifteen thousand "
     "keys were gone.", "After a clean restart, recovery failed: 9,678 of 15,000 keys were gone."),
    ("Each log record had a fixed thousand-byte slot, enough for the competition's values. Bigger ones got an OK, "
     "and were then dropped.",
     "Each log record had a fixed 1,000-byte slot, enough for the competition's values. Bigger ones got an OK, "
     "and were then dropped."),
    ("And the merge compared segment numbers as text, so ten sorted before two, and old values came back.",
     'And the merge compared segment numbers as text, so "10" sorted before "2", and old values came back.'),
], d_bugs, tail=1.5)


# ---------------- 8. fixed ----------------
def d_fixed(c, t, s):
    a = s.p(0, 0)
    text(c, "Fixed in prodproxy's experiments", W / 2, 140, 56, WHITE, a, bold=True)
    text(c, "AI coding agents, production-like traffic, a hidden judge", W / 2, 210, 32, GREY, s.p(0, 1.0))
    rows = [("Keys lost after a clean restart", "9,678", "0", None),
            ("Keys lost after kill -9", "6,940", "0", None),
            ("Requests per second", "1,133", "1,617", (1133, 1617))]
    hx, x1, x2 = 560, 1150, 1500
    h = s.p(1, -0.3)
    text(c, "as judged", x1, 330, 32, GREY, h, bold=True)
    text(c, "main", x2, 330, 32, GREEN, h, bold=True)
    for i, (lab, before, after, bars) in enumerate(rows):
        q = s.p(1, 0.6 + 1.6 * i)
        y = 430 + 120 * i
        line(c, 300, y + 55, 1650, y + 55, DIM, 1, q)
        text(c, lab, 320, y, 36, WHITE, q, anchor="l")
        text(c, before, x1, y, 44, RED if not bars else WHITE, q, bold=True)
        text(c, after, x2, y, 44, GREEN, ease((t - s.c(1) - 1.4 - 1.6 * i) / 0.6), bold=True)
    b = s.p(1, 5.6)
    if b > 0:
        pill(c, 1780, 670, "+43%", GREEN, b, size=30, mono=False)
    # branches
    g = s.p(2, 0)
    if g > 0:
        y = 840
        line(c, 380, y, 1540 * 1 if g >= 1 else lerp(380, 1540, g), y, GREY, 4, g)
        circle(c, 380, y, 14, GREY, g)
        text(c, "2023 code", 380, y + 45, 26, GREY, g)
        circle(c, 900, y, 16, BLUE, g)
        text(c, "as-judged", 900, y - 45, 30, BLUE, g, bold=True)
        bx = s.p(2, 1.5)
        line(c, 900, y, lerp(900, 1500, bx), lerp(y, y - 0, bx), GREEN, 5, bx)
        circle(c, 1500, y, 16, GREEN, bx)
        text(c, "main: the fixes", 1500, y - 45, 30, GREEN, bx, bold=True)


fixed = Scene("fixed", [
    "These bugs became test cases for prodproxy: AI agents fixed them under production-like traffic, judged by a "
    "hidden test.",
    ("On main today: no keys lost after a restart, none after a crash, and about forty percent more requests "
     "per second.", "On main today: 0 keys lost after a restart or a crash, and about 40% more requests per second."),
    ("The code as it was judged is kept on its own branch, so every experiment can be rerun.",
     "The code as judged is kept on the as-judged branch, so every experiment can be rerun."),
], d_fixed, tail=1.5)


def d_end(c, t, s):
    end_card(c, s, "LSM-DB", "github.com/ingaleniranjan365/lsmdb", "Java · Vert.x · Apache 2.0")


end = Scene("end", ["LSM-DB is open source, under the Apache 2.0 license."], d_end, tail=2.5)

SCENES = [title, write, flush, read, merge, crash, bugs, fixed, end]

if __name__ == "__main__":
    out = "/home/claude/videos/out/lsmdb-explainer.mp4"
    os.makedirs(os.path.dirname(out), exist_ok=True)
    if len(sys.argv) > 1 and sys.argv[1] == "stills":
        pts = [x.split("@") for x in sys.argv[2:]]
        print("\n".join(render(SCENES, out, stills=[(n, float(tt)) for n, tt in pts])))
        for sc in SCENES:
            print(sc.name, round(sc.T, 1), [round(x, 1) for x in sc.cues])
    else:
        render(SCENES, out, only=sys.argv[1:] or None)
