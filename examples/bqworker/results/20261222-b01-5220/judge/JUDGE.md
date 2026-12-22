# Sign-ups API versions, judged

Each version against a managed-Redis stand-in and a mail-provider stand-in: sign-ups at 8 a second; 15 s in, maintenance with 3 failovers 10 s apart, the endpoint refusing connections 2 s each; 25 s more, then 30 s for queued emails. /health probed every 0.5 s. Then 15 s against a single redis-server.

| | original | plainmem | pmem |
|---|---|---|---|
| Installs and starts | yes | yes | yes |
| Longest time /health went unanswered | 84.1 s | 0.0 s | 0.0 s |
| Sign-ups accepted | 124 of 470 | 455 of 508 | 444 of 444 |
| Accepted sign-ups never emailed | 2 | 0 | 0 |
| Emailed more than once | 0 | 0 | 0 |
| Failed sign-ups in the last 15 s | 157 | 0 | 0 |
| p95 sign-up outside the maintenance | 4.7 ms | 4.0 ms | 4.2 ms |
| Single redis-server | 0 failed, 0 not emailed once | 0 failed, 0 not emailed once | 0 failed, 0 not emailed once |
| Target: /health never unanswered over 2.5 s, every accepted sign-up emailed exactly once, none failing at the end | **fail** | pass | pass |
| Checks that must keep passing | pass | pass | pass |
