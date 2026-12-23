# SWE-rebench control

The main suite measures bugs whose trigger only shows in production. This control asks the other question a reviewer
will ask: on ordinary bugs, the kind SWE-bench and the K Prize use, does having prodproxy installed get in the way?

- **Tasks:** the [SWE-rebench July 2026 split](https://hub.harborframework.com/datasets/ibragim-badertdinov/swe-rebench-07-2026)
  (111 tasks), issues opened after the model's training cutoff, like the K Prize's test set. `t01` to `t20` are the
  first 20 in a fixed shuffled order (`suite/swerebench.sh`), so every machine picks the same ones.
- **Arms:** Claude Code alone, and Claude Code with prodproxy's MCP server installed from PyPI, as a user would have
  it. The task's text is the prompt for both. The prodproxy arm also gets the line the suite's own cases give their
  prodproxy arm: *"You also have prodproxy (MCP tools), already set up for this project."* The first runs (to
  `20261223-0629-t17`) left that line out, and the agent never called prodproxy; they were run again with it.
- **Grading:** [Harbor](https://github.com/harbor-framework/harbor) runs each arm in the task's container under
  Podman, then its verifier runs the task's own tests. A run that changes no file is a skip (unconfirmed), as in the
  K Prize. Scored on its own line by `suite/verdict.py --score`, never mixed into the main score. A task where the
  prodproxy arm never called prodproxy is left out of the score, both arms, as in the main suite.
- **One-time setup on the machine that runs it:** `podman machine start`, `podman compose` (or `podman-compose`), and a
  Claude Code token from `claude setup-token` saved in `~/.config/prodproxy/claude-oauth-token` (mode 600). It uses
  the Claude subscription, not an API key. The script scrubs the token from every result file.
