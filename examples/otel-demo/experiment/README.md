# The Astronomy Shop experiment

Claude Code with and without prodproxy on bugs planted in the forked Astronomy Shop. Background and results are in
[docs/EXPERIMENTS.md](../../../docs/EXPERIMENTS.md).

| File | What it does |
|---|---|
| [`run.sh`](run.sh) | One experiment: three arms (`plain`, `prodproxy`, `ladder`), blind trial copies, a grader that replays production-shaped orders |
| [`overnight.sh`](overnight.sh) | Brings the shop up, gives prodproxy a fresh read-only logs login, and runs several experiments unattended |
| [`publish.sh`](publish.sh) | Copies a run's shareable results (table, tickets, fixes, grades) into the repo |
| [`bugs/checkout-retry.env`](bugs/checkout-retry.env) | The payment-pending snowball, graded on orders after a payment outage |
| [`bugs/payment-redos.env`](bugs/payment-redos.env) | A regex that backtracks on a card number only production has, graded on payment latency |

```bash
BUG=payment-redos TICKET=symptoms bash examples/otel-demo/experiment/run.sh
bash examples/otel-demo/experiment/overnight.sh
```
