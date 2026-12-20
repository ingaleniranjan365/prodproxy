# Match me: the first test bed

Before the Astronomy Shop, prodproxy was built against Match me: a small app with a Java gateway, a Python FastAPI
service in front of a small language model, Kafka, Postgres and a full observability stack. Its scripts and config are
in [`stack/`](../../stack/), and its answers file is
[`examples/slm-lab.answers.yaml`](../../examples/slm-lab.answers.yaml).

| Page | What it covers |
|---|---|
| [local-stack.md](local-stack.md) | Run the app and its observability on a laptop |
| [local-stack-architecture.html](local-stack-architecture.html) | The laptop setup as a diagram |
| [gke.md](gke.md) | The same app on a small GKE cluster |
| [gke-architecture.html](gke-architecture.html) | The GKE setup as a diagram, with verification results |

Nothing in the current demo or experiments depends on it.
