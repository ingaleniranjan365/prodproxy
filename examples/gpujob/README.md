# A GPU training job's setup: four real tries, or one preflight

slm-lab trains a small language model on a rented L4 GPU (a spot g2-standard-8 from Google's Deep Learning VM image
`pytorch-2-9-cu129-ubuntu-2204-nvidia-580`), then tests it with llama.cpp built for the GPU. On 30 and 31 December 2026
the training finished, but over four tries and most of a day the llama.cpp build failed on three different setup
problems. Each one only showed once the one before it was fixed:

| Try | What failed | The line that explained it | Fix |
|---|---|---|---|
| 1 | The image has gcc but no C++ compiler | `No CMAKE_CXX_COMPILER could be found.` | install g++-12 |
| 2 | nvcc's host compiler: the build named none, and nvcc's default `g++` isn't there (only `g++-12` is) | `sh: 1: g++: not found` (CMakeDetermineCompilerId.cmake:1029) | name it: `CUDAHOSTCXX` and `-DCMAKE_CUDA_HOST_COMPILER` |
| 3 | llama.cpp's prebuilt web UI, downloaded from Hugging Face at build time, came without files its build checks | `UI: missing required asset(s)` (scripts/ui-assets.cmake:137) | `-DLLAMA_USE_PREBUILT_UI=OFF`; the server runs with `--no-webui` |

The first try also went wrong on its design. Without the GPU build, the job fell back to testing on the processor.
There the 7B model couldn't read its rules within the test's 10 minutes, and the job kept going on the processor until
the time box ended.

Each try rented a GPU machine, waited for spot capacity and its setup, and showed one problem, with Claude Opus 5.5 at
its maximum effort doing the work. None of the three problems needs a GPU to show up. That is what
[preflight](../../docs/PREFLIGHT.md) is for.

## What's here

| File | What it is |
|---|---|
| `job-before.sh` | the job before the fixes (slm-lab `live/train/job.sh` at 5353e77) |
| `job-after.sh` | the job after them (slm-lab 6750748) |
| `small.sh` | the script that starts llama-server, scanned for the flags the job passes it |
| `before.yaml`, `after.yaml` | the preflight plans, drafted by `prodproxy preflight init job-*.sh --scan small.sh` (only the metadata filled in) |
| `judge.py` | passes when the report on the job before the fixes has all three failures and the report on the job after them has none of the three |
| `experiment.sh` | both plans on real replicas at once, then the judge |

## Results

**Simulated target, 31 Dec 2026** (`tests/test_preflight.py`, part of the test suite). The target has gcc but no C++
compiler. An nvcc stand-in, like the real nvcc, builds with `-ccbin`'s compiler, or by default with gcc for the host
side and `g++` to link. A
small CMake project has a download step that fails the way llama.cpp's did. The job before the fixes shows all three
failures in one run, in seconds:

| Check in the report | The line it gives |
|---|---|
| `step 1` (the configure) failed | `No CMAKE_CXX_COMPILER could be found.` |
| `nvcc`, host compiler "nvcc's default, g++ on PATH (the build names none)" | `sh: 1: g++: not found` |
| `nvcc` again, "with g++-12 installed (the fix for the missing compiler) but not named for nvcc": try 2's situation | `sh: 1: g++: not found` |
| `build-steps`, past the missing compiler: the build step `fake-ui-assets` | `UI: missing required asset(s):` |

That makes four failures, and the second one shows twice: as the job stands, and after the obvious fix for the first
failure, which is what try 2 did. On the real image, the first nvcc line will likely differ. Real nvcc preprocesses with
`gcc -x c++`, and with no C++ compiler at all that stops at `cannot execute 'cc1plus'`. The look-ahead line is what try
2 saw.

The job after the fixes shows none of them, with `build: full`. Everything compiles, and the built binary accepts the
job's flags.

**llama.cpp's real build tree, 31 Dec 2026** (b12389, CPU build: there's no nvcc here). The build-steps check ran
llama.cpp's own `llama-ui-assets` step alone. With an incomplete prebuilt UI in the folder it uses first, the step
failed with the same error and line as try 3: `scripts/ui-assets.cmake:137`, `UI: missing required asset(s):
manifest.webmanifest, sw.js, build.json, version.json, bundle[hash].js`. With `-DLLAMA_USE_PREBUILT_UI=OFF`, all six of
the build's own steps passed. Each run took about five seconds. Hugging Face isn't reachable from the machine these
checks ran on, so the incomplete UI was placed in that folder rather than downloaded. The real job got it from the
download.

**Real replicas, 31 Dec 2026.** `experiment.sh` ran both plans on spot e2-standard-8 copies of the job's machine (the
same Deep Learning VM image, no GPU), at the same time. Each took under two minutes on the replica; the run cost a few
cents (at most $0.42). On the job before its fixes, the report showed all three failures that had taken four GPU tries:
- `No CMAKE_CXX_COMPILER could be found`: the image has gcc 12.3 but no C++ compiler.
- nvcc with its default host compiler: `gcc: fatal error: cannot execute 'cc1plus'`, and after the obvious fix (g++-12
  installed, not named for nvcc) `sh: 1: g++: not found`, which is what try 2 hit.
- llama.cpp's UI step: `ui-assets.cmake:137`, `UI: missing required asset(s): bundle[hash].js, bundle[hash].css,
  workbox[hash].js`, after one of its downloads failed.

On the job after its fixes, none of the three: nvcc passed with g++-12 named, and all of the build's own steps passed
with the UI download off.

The first real run also found two things about the preflight itself. The judge didn't recognise the third
failure, because llama.cpp lists every asset file before it names the missing ones, and the report kept only the
listing. The report now keeps the lines that name the cause, and the judge also knows the error by where it's raised.
The plans didn't give the replica the job's deadline, which the job reads with no fallback, so one step failed there
for a reason the real machine doesn't have. `init` now puts every metadata value a job reads with no fallback into the
plan, and `run` refuses an empty one. Re-judged, that run's saved reports pass; the deadline fix is covered by the
tests and gets its first real run next time. And both reports showed one true finding about the job: the step that
fetches the live version's results, for the test to compare against, finds none, because no version has gone live yet.
The job carries on without it.

## Run it

```bash
PF_JOB_BUCKET=<bucket with the job's code> REPORT_BUCKET=<bucket for reports> bash examples/gpujob/experiment.sh
```

It needs gcloud signed in to the project that owns both buckets. The reports and `verdict.json` go to
`examples/gpujob/results/<run>/`.
