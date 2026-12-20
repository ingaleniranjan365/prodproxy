import sys
from engine import *


def flow_dots(c, x1, y1, x2, y2, t, color, n=4, speed=0.7, alpha=1.0, r=7):
    for k in range(n):
        q = (t * speed + k / n) % 1.0
        circle(c, lerp(x1, x2, q), lerp(y1, y2, q), r, color, alpha * min(1, q * 6, (1 - q) * 6))


def d_title(c, t, s):
    title_card(c, s, "otel-attach", "OpenTelemetry for any project, without touching its code", ORANGE)


title = Scene("title", [
    "otel-attach gives a project standard OpenTelemetry observability, without touching its code.",
], d_title, tail=1.2)

LOGS = ["INFO  server started on 8081", "INFO  PUT /element/id0042", "INFO  GET /latest/element/id0042",
        "WARN  merge took 812 ms", "INFO  PUT /element/id0043", "INFO  GET /latest/element/id0007",
        "INFO  segment 12 flushed", "INFO  PUT /element/id0044"]


def d_before(c, t, s):
    a = s.p(0, -0.3) * (1 - s.p(1, -0.2, 0.6))
    label_box(c, 420, 420, 360, 200, "your service", BLUE, a, size=38)
    box(c, 1150, 420, 720, 420, GREY, a, fill=0.05)
    text(c, "stdout", 820, 235, 26, GREY, a, anchor="l")
    k0 = int(t * 2.2)
    for i in range(7):
        line_ = LOGS[(k0 + i) % len(LOGS)]
        text(c, line_, 830, 280 + 50 * i, 26, GREY, a * 0.9, anchor="l", mono=True)
    arrow(c, 600, 420, 790, 420, GREY, a)
    for i, name in enumerate(["traces", "metrics", "dashboard"]):
        q = s.p(0, 2.5 + 0.6 * i) * (1 - s.p(1, -0.2, 0.6))
        x = 300 + 240 * i
        pill(c, x, 750, name, DIM, q, size=28, mono=False, tcolor=GREY)
        cross(c, x, 750, 40, RED, s.p(0, 2.9 + 0.6 * i) * (1 - s.p(1, -0.2, 0.3)))
    d = s.p(1, 0)
    if d > 0:
        docs = ["Java agent flags", "Collector pipelines", "Jaeger v2 config", "Prometheus OTLP", "Grafana provisioning",
                "OTEL_* variables", "exporters", "span metrics"]
        for i, name in enumerate(docs):
            q = s.p(1, 0.3 + 0.35 * i)
            x = 300 + (i % 4) * 440 + 30 * math.sin(t + i)
            y = 330 + (i // 4) * 220 + 20 * math.cos(t * 0.8 + i)
            c.save()
            c.translate(x, y)
            c.rotate(0.08 * math.sin(i * 1.7))
            box(c, 0, 0, 380, 120, ORANGE, q, fill=0.1)
            text(c, name, 0, 0, 30, WHITE, q, bold=True)
            c.restore()


before = Scene("before", [
    "Most services start life printing logs to the screen, and nothing else: no traces, no metrics, no dashboard.",
    "Doing it properly takes a day of reading: which agent fits the language, the collector's pipelines, Jaeger, "
    "Prometheus, Grafana, and the settings that tie them together.",
], d_before, tail=1.0)

STEPS = [("detect", BLUE), ("plan", YELLOW), ("attach", GREEN), ("verify", PURPLE)]


def steps_bar(c, s, active=-1, a=1.0):
    for i, (name, col) in enumerate(STEPS):
        x = 420 + 360 * i
        on = active < 0 or i == active
        num_badge(c, x - 70, 110, i + 1, col if on else DIM, a)
        text(c, name, x - 35, 110, 34, WHITE if on else GREY, a, anchor="l", bold=True)
        if i < 3:
            arrow(c, x + 110, 110, x + 220, 110, GREY, a, lw=3, head=12)


FILES = ["build.gradle", "conf/config.json", "src/main/java/com/vertx/MainVerticle.java",
         "src/main/resources/logback.xml", "src/main/java/com/vertx/http/HttpRoutes.java", "README.md"]
FACTS = [("Java · Gradle", 0), ("Vert.x", 0), ("entry: com.vertx.MainVerticle", 2), ("port 8081", 1),
         ("logging: SLF4J", 3), ("existing route: /metrics", 4)]


def d_detect(c, t, s):
    steps_bar(c, s, -1 if t < s.c(1) else 0, s.p(0, -0.3))
    a = s.p(1, -0.2)
    if a <= 0:
        return
    text(c, "the repository (read, never run)", 520, 250, 28, GREY, a)
    box(c, 520, 560, 720, 520, GREY, a, fill=0.04)
    shown = int(clamp((t - s.c(1) - 1.4) / 1.0 + 1, 0, len(FACTS)))
    hl = FACTS[shown - 1][1] if shown else -1
    for i, f in enumerate(FILES):
        y = 350 + 70 * i
        on = i == hl
        if on:
            rrect(c, 180, y - 24, 680, 48, 10)
            c.set_source_rgba(*BLUE, 0.25)
            c.fill()
        text(c, f, 200, y, 24, WHITE if on else GREY, a, anchor="l", mono=True)
    for j, (fact, src) in enumerate(FACTS):
        q = ease((t - s.c(1) - 1.4 - 1.0 * j) / 0.6)
        pill(c, 1420, 330 + 90 * j, fact, BLUE, q, size=28, mono=False)


detect = Scene("detect", [
    "otel-attach turns all of that into four steps.",
    "Detect reads the repository without running it: the language, the framework, the main entry point, the port, "
    "the logging library, and any metrics already there.",
], d_detect, tail=1.0)

OBS = ["compose.yaml", "otelcol-config.yaml", "jaeger-config.yaml", "prometheus.yaml", "grafana/provisioning/",
       "otel.env", "run-with-otel.sh", "INSTRUMENT.md"]


def d_attach(c, t, s):
    steps_bar(c, s, 1 if t < s.c(1) else 2)
    text(c, ".observability/", 700, 240, 34, GREEN, 1, bold=True, mono=True, anchor="l")
    for i, f in enumerate(OBS):
        planned = s.p(0, 0.6 + 0.35 * i)
        written = s.p(1, 0.5 + 0.3 * i)
        y = 310 + 62 * i
        col = mix(YELLOW, GREEN, written)
        rrect(c, 700, y - 22, 26, 44, 6)
        c.set_source_rgba(*col, planned * (0.35 + 0.65 * written))
        c.fill()
        text(c, f, 750, y, 26, mix(GREY, WHITE, written), planned, anchor="l", mono=True)
    text(c, "plan: shown first, nothing written", 1400, 360, 28, YELLOW, s.p(0, 0.4) * (1 - s.p(1, 0)))
    w = s.p(1, 0.3)
    if w > 0:
        text(c, "attach: written here only", 1400, 360, 28, GREEN, w)
        label_box(c, 330, 620, 340, 160, "your code", BLUE, w, sub="not edited", size=34)
        c.set_source_rgba(*BLUE, w)
        check(c, 330, 760, 30, GREEN, s.p(1, 1.5), lw=6)


attach = Scene("attach", [
    "Plan shows every file it would write, before writing anything.",
    "Attach writes them into one folder, dot observability, and never edits your code.",
], d_attach, tail=1.0)


def d_pipe(c, t, s):
    a = s.p(0, -0.3)
    label_box(c, 240, 500, 300, 150, "your service", BLUE, a, sub="run-with-otel.sh", size=32)
    col = s.p(0, 1.5)
    label_box(c, 760, 500, 300, 150, "Collector", ORANGE, col, sub="OpenTelemetry", size=34)
    for k, (name, sub, color, y) in enumerate([("Jaeger", "traces", TEAL, 300), ("Prometheus", "metrics", RED, 500),
                                                ("OpenSearch", "logs", YELLOW, 700)]):
        q = s.p(0, 3.0 + 0.6 * k)
        label_box(c, 1260, y, 280, 120, name, color, q, sub=sub, size=32)
        arrow(c, 910, 500, 1115, y, GREY, q, lw=3)
        flow_dots(c, 915, 500, 1110, y, t + k, color, n=3, alpha=q)
    arrow(c, 390, 500, 605, 500, GREY, col, label="OTLP", lsize=26)
    flow_dots(c, 395, 500, 600, 500, t, BLUE, alpha=col)
    g = s.p(1, 0.5)
    label_box(c, 1700, 500, 260, 420, "Grafana", PURPLE, g, sub="dashboard", size=34)
    for y in (300, 500, 700):
        arrow(c, 1405, y, 1565, y if y == 500 else lerp(y, 500, 0.5), GREY, g, lw=2, head=10)
    st = s.p(2, 0)
    if st > 0:
        text(c, "the same layout and versions as the OpenTelemetry Astronomy Shop", W / 2, 860, 30, GREY, st)


pipe = Scene("pipe", [
    "Your service starts through a small wrapper that attaches OpenTelemetry. Its spans, metrics and logs go to a "
    "collector, which feeds Jaeger, Prometheus and OpenSearch,",
    "with Grafana on top.",
    "The layout follows the OpenTelemetry Astronomy Shop.",
], d_pipe, tail=1.0)


def d_verify(c, t, s):
    steps_bar(c, s, 3)
    sigs = [("test span", TEAL, "Jaeger"), ("test metric", RED, "Prometheus"), ("test log", YELLOW, "OpenSearch"),
            ("dashboards", PURPLE, "Grafana")]
    for i, (sig, col, back) in enumerate(sigs):
        y = 330 + 130 * i
        q = s.p(0, 0.5 + 0.8 * i)
        pill(c, 420, y, sig, col, q, size=28, mono=False, w=260)
        arrow(c, 560, y, 1180, y, GREY, q, lw=3)
        label_box(c, 1380, y, 300, 90, back, col, q, size=30)
        check(c, 1600, y, 34, GREEN, s.p(0, 1.2 + 0.8 * i), lw=6)
    # LSM-DB finding
    f = s.p(1, 0)
    if f > 0:
        c.set_source_rgba(*BG, f)
        c.paint()
        text(c, "First run, on LSM-DB", W / 2, 220, 52, WHITE, f, bold=True)
        pill(c, 640, 480, "GET /metrics", BLUE, s.p(1, 0.8), size=34)
        arrow(c, 800, 480, 1060, 480, GREY, s.p(1, 1.2))
        pill(c, 1300, 480, "500 Invalid registry: null", RED, s.p(1, 1.8), size=30)
        text(c, "LSM-DB's own metrics endpoint had always been broken", W / 2, 620, 34, WHITE, s.p(1, 2.8))
        text(c, "the collector's scrape logged it; the dashboard's error panel showed it", W / 2, 690, 30, GREY, s.p(2, 0))


verify = Scene("verify", [
    "Verify sends a test span, a test metric and a test log, and asks each backend whether it arrived.",
    "On LSM-DB, it found a bug on the first run: the database's own metrics endpoint had always failed.",
    "The collector's scrape logged it, and the dashboard showed it.",
], d_verify, tail=1.2)


def d_end(c, t, s):
    a = s.p(0, -0.3)
    label_box(c, 640, 330, 380, 150, "otel-attach", ORANGE, a, sub="makes a project observable", size=38)
    label_box(c, 1280, 330, 380, 150, "prodproxy", GREEN, a, sub="reads it, read-only", size=38)
    arrow(c, 835, 330, 1085, 330, GREY, s.p(0, 1.0))
    e = s.p(1, 0)
    if e > 0:
        text(c, "otel-attach", W / 2, 600, 80, WHITE, e, bold=True)
        pill(c, W / 2, 710, "github.com/ingaleniranjan365/otel-attach", ORANGE, s.p(1, 0.4), size=36)
        text(c, "CLI and MCP server · Apache 2.0", W / 2, 800, 30, GREY, s.p(1, 0.9))


end = Scene("end", [
    "It's also the first half of prodproxy: otel-attach makes a project observable, and prodproxy reads that, "
    "read-only, to build a replica for a coding agent.",
    "otel-attach is open source, under the Apache 2.0 license.",
], d_end, tail=2.5)

SCENES = [title, before, detect, attach, pipe, verify, end]

if __name__ == "__main__":
    out = "/home/claude/videos/out/otel-attach-explainer.mp4"
    os.makedirs(os.path.dirname(out), exist_ok=True)
    if len(sys.argv) > 1 and sys.argv[1] == "stills":
        pts = [x.split("@") for x in sys.argv[2:]]
        print("\n".join(render(SCENES, out, stills=[(n, float(tt)) for n, tt in pts])))
        for sc in SCENES:
            print(sc.name, round(sc.T, 1), [round(x, 1) for x in sc.cues])
    else:
        render(SCENES, out, only=sys.argv[1:] or None)
