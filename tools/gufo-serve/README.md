# Gufo Serve

An optional Windows CLI wrapper for Gufo, separate from the repository's
LM Studio quickstart. It manages one local server, a Qwen4 model download,
an optional manual Windows service, and repeatable benchmark output.
See the [Gufo guide](../../guides/GUFO.md) before installation.

> **Use boundary:** For personal or isolated lab hardware only. Do not install
> on organization-managed devices, use organizational accounts, or process
> organizational data. See the repository's [security guidance](../../SECURITY.md).

## Prerequisites

- Windows 11, Python 3 and a Gufo-compatible GPU and drivers.
- An existing shared model cache with enough free space. This wrapper does not
  create a new model-store root or delete existing models.
- A compatible Gufo executable and its accompanying runtime files. The
  `install` command can download the pinned official Windows release; the
  correct build depends on the GPU. Use `--exe` for a different build.
- Qwen4 Q4 requires about 37.4 GB of disk for both shards and companions, and
  substantial unified memory when running. The 64 GiB experiment described
  in the guide is not a guarantee for other hardware or workloads.

From this directory, create the wrapper's isolated Python environment:

```powershell
py -3 -m venv .venv
$env:GUFO_MODEL_DIR = 'D:\path\to\existing\model-cache'
.\gufo-serve.cmd install
.\gufo-serve.cmd diagnose
.\gufo-serve.cmd models
```

Replace the example with your own existing cache path; `GUFO_MODEL_DIR` lasts
for the current PowerShell session. Alternatively pass `--model-dir` to
`models`, `install-qwen4`, `start-qwen4`, `benchmark`, or `service-install`.
No Python packages are required. The executable directory must remain intact:
Gufo uses DLLs and kernel libraries alongside the executable.

`install` downloads Gufo v0.42.0 and verifies the pinned SHA-256. A successful
hardware diagnostic does not guarantee inference works. On one gfx1150 system
the official release failed with a GPU kernel error; a Qwen4-only build from
the existing Gufo source checkout worked. Follow upstream
[Windows build documentation](https://github.com/gufo-org/gufo/blob/3803461f11310375ad34a6a8453b2420ca49b920/BUILD-WINDOWS.md)
for build prerequisites. The wrapper prefers a local
`.gufo-serve\build-gfx1150-v2\gufo.exe` if present; pass `--exe` to override.
No compiled binaries or build dependencies are included here.

## Qwen4

Check model licenses and available space before downloading. The following
downloads Gufo's pinned Q4 shards, DFlash2 drafter and optional image projector
into the selected shared cache; existing mismatched files are not overwritten.
Each file is checked against its pinned size and SHA-256.

```powershell
.\gufo-serve.cmd install-qwen4
.\gufo-serve.cmd start-qwen4 --context 32768
.\gufo-serve.cmd status
.\gufo-serve.cmd test
.\gufo-serve.cmd stop
```

`start-qwen4` defaults to 131,072 context tokens and enables DFlash2. Choose
`--context` according to measured free memory, GPU compatibility and workload;
even 32K has not been validated on every system. Gufo loads the model and
allocates memory at startup, before requests. The integrated GPU and CPU can
share system RAM; do not add their figures as independent memory pools.
Vision via `--vision` is available but has not been tested here.

The CLI-managed server listens on `127.0.0.1:8080`. Point local
OpenAI-compatible clients to `http://127.0.0.1:8080/v1`. Gufo has no
authentication. A running process is not necessarily ready; use `status`.
Inspect recent output with `.\gufo-serve.cmd logs`.

## Optional Windows service

The service is manual-start and runs as the built-in Local Service account.
Its default listener is **localhost only**; no firewall rule is created.
The account needs read access to the chosen model cache and working GPU
access. It loads the model at service startup and retains memory while idle.
Installation requires an elevated PowerShell. Use `--exe` to specify a
compatible self-contained Gufo runtime when needed.

```powershell
$env:GUFO_MODEL_DIR = 'D:\path\to\existing\model-cache'
.\gufo-serve.cmd service-install --context 32768
.\gufo-serve.cmd service-start
.\gufo-serve.cmd service-status
.\gufo-serve.cmd service-test
.\gufo-serve.cmd service-logs
.\gufo-serve.cmd service-stop
```

The service uses the system-wide name `GufoServe`; check for an existing
service before installing or operating it. Installation copies the selected
runtime into a protected `%ProgramData%\GufoServe` directory; it does not
copy model weights. A verified WinSW 2.12.0 binary hosts Gufo and its logs are
under that directory. Start/stop may also require administrator rights.
`service-uninstall` removes the registration after stopping the service but
leaves the runtime directory for deliberate removal. Reinstall after changing
the executable or service parameters.

## Benchmark

Use the existing pinned Gufo source checkout; do not make another clone if you
already have it. Set `GUFO_SOURCE_DIR` to that checkout. If you have none,
obtain the upstream source separately and check out commit
`3803461f11310375ad34a6a8453b2420ca49b920` before benchmarking. The wrapper
does not modify that checkout.

```powershell
$env:GUFO_SOURCE_DIR = 'D:\path\to\existing\gufo-checkout'
.\gufo-serve.cmd benchmark
```

Stop the managed or Windows service first: the benchmark starts its own
private server and must not compete with another model instance. It uses
Gufo's HTTP benchmark driver, synthetic prose, one session, a 4,096-token
context, one warmup and three measured requests by default. This fixed
workload remains separate from the serving context. Use `--model-dir`, `--exe`,
`--warmup` and `--repetitions` to select the inputs.

JSON results are written to the gitignored `benchmark-results` folder and
include machine details and local paths. Review and sanitize them before
sharing; never commit model files, logs, local build outputs, credentials or
raw device-specific results. The actual executable and model files are hashed
for comparability, which can take time.
