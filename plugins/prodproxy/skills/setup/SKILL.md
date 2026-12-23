---
name: setup
description: Use when setting prodproxy up on a project for the first time, or when its answers file is missing or out of date. Drafts .prodproxy/answers.yaml from the repository (how to build and run the service, where production's traces, logs and metrics are, how to load it) and walks through the open questions.
---

# Set prodproxy up on this project

1. Call **`discover_project`**. It reads this repository (compose files, Dockerfiles, languages, OpenTelemetry, the
   observability stack, proto and OpenAPI files) and writes `.prodproxy/answers.yaml`, with `TODO` where it needs a
   person. If its answer lists `prerequisites_missing` (Docker or Podman, Node, a JDK...), tell the developer what to
   install, with the link it gives, and wait for them; don't install anything yourself.
2. Fill in what you can work out yourself from the code: the service to replicate, its port, a load script for its
   main request.
3. Ask the developer the remaining open questions one at a time, and edit the file with their answers. Typical ones:
   which service to replicate; whether the observability stack it found is really production's; the read-only login
   for logs.
4. Passwords never go in the answers file. They go in `.prodproxy/.env` as `KEY=VALUE` lines (for example
   `PRODPROXY_LOGS_PASSWORD=...`), which prodproxy reads at start and keeps out of git. Restart the session after
   adding one.
5. Check it works: `start_task` with a short description, `collect_production_signals`, `start_replica`, a short
   `replay_load`, then `stop_replica`. Tell the developer what prodproxy can see in production and what it can't.

A project with no observability at all doesn't need this: `start_task` sets up local evidence on its own
(`mode: local`), and the developer can connect production later with `discover_project`.

prodproxy needs [uv](https://docs.astral.sh/uv/) on the machine (without it this server doesn't start), and
Docker or Podman if the service runs in containers. Where the bug turns on what records look like, also ask whether
there is a staging database or pipeline prodproxy may read, read-only.
