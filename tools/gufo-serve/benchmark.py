"""Repeatable single-user Qwen4 benchmark using Gufo's serving driver."""

import argparse
import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import uuid

import gufo_serve as gufo

RESULTS = gufo.ROOT / "benchmark-results"
TOOLS = Path(os.environ.get("GUFO_SOURCE_DIR", gufo.ROOT / "source")) / "tools"
DRIVER = TOOLS / "serving" / "gufo-serving-bench.py"
SERVING_MODULE = TOOLS / "gufo" / "serving_bench.py"
PROMPT_MODULE = TOOLS / "gufo" / "model_bench" / "llm.py"


def workload():
    if str(TOOLS) not in sys.path:
        sys.path.insert(0, str(TOOLS))
    from gufo.model_bench.llm import TASKS, synthetic_text

    text = synthetic_text(20261217, 1500) + TASKS["prose"]
    return {"prompts": [{"id": "prose-1500-words-v1", "category": "prose", "text": text}]}


def fingerprint(path):
    stat = path.stat()
    return {"path": str(path), "bytes": stat.st_size, "sha256": gufo.file_hash(path)}


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_ready(child, port, timeout=600):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if child.poll() is not None:
            raise gufo.GufoError(f"Benchmark server exited with code {child.returncode}.")
        try:
            gufo.request(port, "/ready")
            return
        except urllib.error.HTTPError as exc:
            if exc.code != 503:
                raise
        except urllib.error.URLError:
            pass
        time.sleep(2)
    raise gufo.GufoError("Benchmark server did not become ready within 600 seconds.")


def summarize(report, repetitions):
    result = report["results"]["c1"]
    samples = result["samples"]
    speculative = result["speculative"]
    if len(samples) != repetitions:
        raise gufo.GufoError("Benchmark returned an unexpected number of measured requests.")
    if any(sample["cached_prompt_tokens"] != 0 or sample["prefill_tokens"] <= 0
           or sample["completion_tokens"] <= 0 for sample in samples):
        raise gufo.GufoError("Benchmark returned cached or empty token measurements.")
    pp = result["stage"]["prefill_tokens_per_second"]["median"]
    tg = result["stage"]["decode_tokens_per_second"]["median"]
    drafted = speculative["draftedTokens"]
    accepted = speculative["acceptedTokens"]
    if (not isinstance(pp, (float, int)) or not math.isfinite(pp) or pp <= 0 or
            not isinstance(tg, (float, int)) or not math.isfinite(tg) or tg <= 0 or
            drafted <= 0 or not 0 <= accepted <= drafted):
        raise gufo.GufoError("Benchmark returned invalid stage timings or draft counts.")
    return {
        "prefill_tokens_per_second_median": pp,
        "decode_tokens_per_second_median": tg,
        "draft_tokens": drafted,
        "draft_tokens_accepted": accepted,
        "draft_acceptance": accepted / drafted,
    }


def run_benchmark(repetitions=3, warmup=1, model_dir=gufo.MODEL_DIR, exe_path=None):
    if repetitions < 1 or warmup < 0:
        raise gufo.GufoError("Repetitions must be positive and warmup nonnegative.")
    exe = gufo.executable(exe_path)
    model = gufo.resolve_model(gufo.QWEN4_MODEL, model_dir)
    second_shard = model.with_name(model.name.replace("00001-of-00002", "00002-of-00002"))
    if not second_shard.is_file():
        raise gufo.GufoError(f"Second model shard not found: {second_shard}")
    draft = gufo.resolve_model(gufo.QWEN4_DRAFT, model_dir)
    if not DRIVER.is_file():
        raise gufo.GufoError(f"Gufo benchmark driver not found: {DRIVER}")

    with gufo.locked():
        from windows_service import service_active
        if service_active():
            raise gufo.GufoError("Stop the Windows service before benchmarking.")
        state = gufo.read_state()
        if state:
            with gufo.process(state["pid"]) as handle:
                if gufo.running(handle, state):
                    raise gufo.GufoError("Stop the managed server before benchmarking.")
        print("Hashing the executable and model files for comparison...", flush=True)
        files = [fingerprint(path) for path in (exe, model, second_shard, draft)]
        suite = workload()
        suite_bytes = (json.dumps(suite, sort_keys=True, separators=(",", ":")) + "\n").encode()
        port = free_port()
        command = [
            str(exe), "serve", "--host", "127.0.0.1", "--port", str(port),
            "llm", "--model", str(model), "--served-model-name", "qwen4",
            "--context", "4096", "--sessions", "1", "--think", "off",
            "--speculative", "dflash2", "--dflash-model", str(draft),
        ]
        print("Loading Qwen4 for the benchmark...", flush=True)
        RESULTS.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="gufo-benchmark-") as directory, \
             tempfile.TemporaryFile(mode="w+t", encoding="utf-8") as log:
            temporary = Path(directory)
            suite_path = temporary / "suite.json"
            suite_path.write_bytes(suite_bytes)
            report_path = temporary / "report.json"
            child = subprocess.Popen(command, cwd=exe.parent, stdin=subprocess.DEVNULL,
                                     stdout=log, stderr=subprocess.STDOUT)
            try:
                wait_ready(child, port)
                print(f"Running {warmup} warmup and {repetitions} measured requests...", flush=True)
                driver = [
                    sys.executable, str(DRIVER), "--base-url", f"http://127.0.0.1:{port}",
                    "--model", "qwen4", "--suite", str(suite_path), "--workload-id",
                    "qwen4-prose-1500-words-v1", "--concurrency", "1", "--no-cache-prompt",
                    "--max-tokens", "128", "--temperature", "0", "--warmup", str(warmup),
                    "--repetitions", str(repetitions), "--gufo", str(exe), "--output",
                    str(report_path),
                ]
                environment = os.environ.copy()
                environment.pop("OPENAI_API_KEY", None)
                completed = subprocess.run(driver, check=False, env=environment)
                if completed.returncode:
                    raise gufo.GufoError(f"Gufo benchmark driver failed with code {completed.returncode}.")
                report = json.loads(report_path.read_text(encoding="utf-8"))
                summary = summarize(report, repetitions)
                # The upstream driver hardcodes nix-release even for this Windows build.
                report["source"]["buildMode"] = "unknown"
                report["source"]["revisionMeaning"] = "checkout at measurement time, not verified binary revision"
                result = {
                    "schema": "gufo-serve-benchmark-v1",
                    "created_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    "summary": summary,
                    "files": {"executable": files[0], "model_shards": files[1:3], "draft": files[3]},
                    "workload": {
                        "suite_sha256": hashlib.sha256(suite_bytes).hexdigest(),
                        "driver_sha256": gufo.file_hash(DRIVER),
                        "driver_module_sha256": gufo.file_hash(SERVING_MODULE),
                        "prompt_generator_sha256": gufo.file_hash(PROMPT_MODULE),
                        "server_options": command[1:],
                    },
                    "gufo_report": report,
                }
                name = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                output = RESULTS / f"qwen4-{name}-{uuid.uuid4().hex[:8]}.json"
                from gufo.serving_bench import atomic_json
                json.dumps(result, allow_nan=False)
                atomic_json(output, result)
                print(f"PP median: {summary['prefill_tokens_per_second_median']:.2f} tok/s")
                print(f"TG median: {summary['decode_tokens_per_second_median']:.2f} tok/s")
                print(f"Draft acceptance: {summary['draft_acceptance']:.1%} "
                      f"({summary['draft_tokens_accepted']}/{summary['draft_tokens']})")
                print(f"Results: {output}")
            except (OSError, ValueError, KeyError, subprocess.SubprocessError, gufo.GufoError):
                log.flush()
                log.seek(0)
                tail = log.read()[-8000:]
                if tail:
                    print(f"Benchmark server log:\n{tail}", file=sys.stderr)
                raise
            finally:
                if child.poll() is None:
                    child.terminate()
                child.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--warmup", type=int, default=1)
    parser.add_argument("--model-dir", default=gufo.MODEL_DIR)
    parser.add_argument("--exe")
    args = parser.parse_args()
    run_benchmark(args.repetitions, args.warmup, args.model_dir, args.exe)


if __name__ == "__main__":
    try:
        main()
    except (gufo.GufoError, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)
