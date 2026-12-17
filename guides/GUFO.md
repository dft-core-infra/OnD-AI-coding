# Optional Gufo CLI on Windows

This is an advanced, optional alternative to the repository's LM Studio
reference stack, not a replacement for the [quickstart](../QUICKSTART.md).
It pairs a Windows CLI wrapper with Gufo, Qwen4 Q4 and an OpenAI-compatible
local API. The included wrapper is experimental and needs a compatible Gufo
build, a shared model cache, substantial memory and time to download models.
It is not a validated 16/32 GiB quickstart.

> **Use boundary:** For personal or isolated lab hardware only. Do not install
> on organization-managed devices, use organizational accounts, or process
> organizational data. Follow the repository's [security guidance](../SECURITY.md).

Start with the [wrapper instructions](../tools/gufo-serve/README.md), choose
an existing model cache, and check driver, memory and model-license
requirements. Start with a context appropriate to your hardware and measure
it under realistic workloads. The service is optional, manually started and
localhost-only by default; Gufo has no authentication. Do not expose it on a
network without a separate security review and appropriate access controls.

An isolated 64 GiB Windows experiment on an AMD Radeon 890M used a locally
built gfx1150 Gufo executable and Qwen4 35B-A3B UD-Q4_K_XL with DFlash2:

| Observation | Result | Scope |
| --- | --- | --- |
| Serving benchmark | PP median 853.08 tokens/s; TG median 25.67 tokens/s; draft acceptance 194/260 (74.6%) | Three measured synthetic requests, 1,796 prompt and 128 generated tokens each, 4,096 context |
| Context capacity | 130,027 prompt tokens and two generated tokens completed in 135 seconds | 131,072 context; synthetic repeated prompt; minimum observed available system memory 8.16 GiB |

These are measurements from one setup, not guaranteed performance or proof of
long-context quality or reliable iterative agentic coding. An individual
function-tool call worked, but a full IDE agent workflow has not been
validated. Compare only matching workloads, builds and system states.

The wrapper's output can contain local paths and machine information; review
and sanitize any contribution before sharing.
