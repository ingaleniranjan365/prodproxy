# Preflight: a job's setup on a copy of its target, before the real run

prodproxy's idea is a replica of production before a fix reaches it. The preflight applies the same idea to a
deployment. A job that runs on a rented machine (a training run on a GPU VM, a container on Cloud Run) usually fails
first on its setup: a compiler the image doesn't have, a download that comes back incomplete, a flag a binary doesn't
take. On the real machine each of these costs a full start, and only the first one shows, because the job stops
there. The preflight runs the same setup on a replica, which is the same image with no GPU, for a few cents. It keeps
going after each failure and checks the rest of the setup independently, so one run lists every setup failure with
the log lines that explain it.

**Status (31 Dec 2026):** on the `target-preflight` branch, not released. Tested here on a simulated target and on
llama.cpp's real build tree. The first run on a real Google Cloud replica is still to come
([the case](../examples/gpujob/README.md)).

## Why it exists

On 30 and 31 December, slm-lab's training job ran on a spot L4 GPU machine. Its training worked, but the test after it
needed llama.cpp built for the GPU. Over four tries and most of a day, that build failed on three different setup
problems, and each one only showed once the one before it was fixed:

1. The machine image has gcc but no C++ compiler, so CMake couldn't configure.
2. With g++-12 installed, nvcc still looked for `g++`, which doesn't exist, because the build never named a host
   compiler for CUDA.
3. llama.cpp's prebuilt web UI, downloaded from Hugging Face at build time, came without files its build checks.

Each try meant renting a GPU machine, waiting for its setup, reading its log, fixing and starting again, with Claude
Opus 5.5 at its maximum effort doing the fixing. All three problems are setup, and none of
them needs a GPU to show up. A cheap copy of the machine would have shown all three in one run.

## How to use it

```bash
prodproxy preflight init job.sh --scan small.sh \
    --image-family pytorch-2-9-cu129-ubuntu-2204-nvidia-580 --image-project deeplearning-platform-release
# read job.preflight.yaml: its steps are what the replica runs
prodproxy preflight run job.preflight.yaml --bucket MY_BUCKET     # prints the worst case, asks, then waits
prodproxy preflight report RUN_ID                                  # the reports, later
```

From an agent, the MCP tools are `preflight_plan`, `preflight_run` and `preflight_report`. `preflight_run` starts nothing
until the developer has seen the cost and said yes.

## The plan

`init` reads the job script and drafts a plan for you to read and edit:

- **steps**: the job's setup, in order. This covers installs, downloads, clones, environment variables, folders and
  CMake configure and build. A step's variables, functions and current folder carry over to the next step, as they would
  in the script. A subshell that does setup (for example a build started in the background) is unpacked into steps.
- **not_run**: what is in the job but left out, each with its reason:
  - waits for the GPU;
  - uploads to the job's bucket, and deleting the machine;
  - the job's real work (training, serving, its tests);
  - blocks that run only on a condition;
  - shell control such as `trap`, `exec` and `exit`.

  If one of these is really setup, move it into steps.
- **target**: the image and a machine for the replica, and the metadata the job reads from the metadata server
  (`${VAR}` values come from your environment, so plans hold no bucket names).
- **binaries**: binaries the job runs and the flags it passes them, found in the scripts given with `--scan`.
- **python**: scripts the job runs, and the interpreter it runs them with.
- **build**: `steps-only` (the default) configures, then runs the build's own download and generate steps. `full` also
  compiles everything, which is slower.

A plan records the job's checksum, and `run` warns when the job has changed since the plan was drafted.

## What a run checks

Every check runs even when an earlier one failed.

| Check | What it does |
|---|---|
| image | What the image has before any step: C, C++ and CUDA compilers, cmake, ninja, python3. It warns when there is a C compiler but no C++ one |
| step N | Each setup step, with its exit code and the lines of its log that explain a failure |
| nvcc | For each CUDA configure, nvcc builds a small program (compile and link, as CMake's compiler check does) with the host compiler that build would use. That is `CMAKE_CUDA_HOST_COMPILER` or `CUDAHOSTCXX` if the build names one, and otherwise nvcc's default: gcc for the host side and `g++` to link |
| lookahead | When a configure fails on a missing compiler, the replica installs the C++ compiler that matches the image's gcc (g++-12 for gcc 12). This is the obvious fix, and it happens on the replica only. For a CUDA build that names no host compiler, nvcc is tried once more with that compiler installed but not named. That is the next failure a job meets if it only installs a compiler. Then the configure runs again in a scratch folder with the compiler named, to see what comes after |
| build-steps | The build's own download and generate steps (Ninja's custom commands), each run alone. A step that only warns, such as a download that failed and was skipped, is reported as a warning |
| full-build | Everything compiled, keep going (only with `build: full`) |
| binary | Binaries built here accept the flags the job passes (from `--help`) |
| python | The job's Python scripts compile, and the imports they need to start are installed. Imports inside `try` blocks and functions count as optional |

During the steps, small stand-ins sit first on PATH. Uploads to a `gs://` destination and deleting the machine are
skipped, so a preflight never writes to the job's real outputs. `nvidia-smi` succeeds, so a GPU wait ends. A cmake
wrapper records what each configure was asked to do (its folder, arguments and environment), which the nvcc, lookahead
and build-steps checks need.

## Replicas and cost

- **gce**: a spot machine from the job's image family on a standard disk. Spot keeps the cost down; the standard disk
  doesn't count against the SSD quota. No GPU driver is installed. Google deletes the machine at the plan's
  `max_minutes` whatever happens, and the replica also deletes itself once its report is in the bucket. Before
  starting, `run` prints the worst case and refuses anything above the plans' `max_usd`. The worst case uses the
  on-demand price, which is the most a spot machine can cost. An e2-standard-8 for 45 minutes is at most $0.21. A
  typical run takes 10 to 20 minutes and costs a few cents.
- **docker**: the job's container image, with docker or podman. If the image has no python3, it is installed for the
  preflight itself.
- **local**: this machine. Use it for tests, or for a target that is this machine. Its steps really run here.

## What it can't do

- It checks setup, not the job's work. A training run that runs out of GPU memory, or a model that is too slow on the
  processor, needs the real target.
- A step that depends on what a service returns on the day can pass on the replica and fail later, or the other way
  round. llama.cpp's UI download is an example: it depends on what Hugging Face serves.
- `init` reads common shell. Heredocs, `case` blocks and generated scripts need a person to check the plan.
- Build steps are only checked for Ninja builds.
- The docker backend is written but hasn't been run yet. The gce backend's first real run is the case below.

## The case

[examples/gpujob](../examples/gpujob/README.md) contains the job before its fixes and after them, a plan for each, a
judge, and the script that runs both on real replicas.
