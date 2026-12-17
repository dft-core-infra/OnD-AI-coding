"""A small Windows CLI for running one managed Gufo server."""

import argparse
import contextlib
import ctypes
from ctypes import wintypes
import hashlib
import json
import msvcrt
import os
from pathlib import Path, PurePosixPath
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parent
STATE_DIR = ROOT / ".gufo-serve"
STATE_FILE = STATE_DIR / "server.json"
LOG_FILE = STATE_DIR / "server.log"
MODEL_DIR = os.environ.get("GUFO_MODEL_DIR")
VERSION = "v0.42.0"
ARCHIVE = f"gufo-{VERSION}-windows-x86_64.zip"
URL = f"https://github.com/gufo-org/gufo/releases/download/{VERSION}/{ARCHIVE}"
SHA256 = "c66ee5ef943bb1cf2bc0e361b104cc090614baab6bde95abde652d0467c35422"
INSTALL_DIR = STATE_DIR / VERSION
GFX1150_EXE = STATE_DIR / "build-gfx1150-v2" / "gufo.exe"
QWEN4_MODEL = r"unsloth\Qwen4-35B-A3B-GGUF\UD-Q4_K_XL\Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf"
QWEN4_DRAFT = r"gufo-org\Qwen4-35B-A3B-DFlash2-GGUF\Qwen4-35B-A3B-DFlash2-Q4_K_M.gguf"
QWEN4_PROJECTOR = r"unsloth\Qwen4-35B-A3B-GGUF\mmproj-BF16.gguf"
QWEN4_CONTEXT = 131072
QWEN4_FILES = (
    ("unsloth", "Qwen4-35B-A3B-GGUF", "400b9113d44de8dfb8541a690aebbeaf8f597d3b",
     "UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf",
     24719106144, "df7f699db92f4950ec820c89925eb40d912ea6a4c3f0388610b37ffe8a9421e6"),
    ("unsloth", "Qwen4-35B-A3B-GGUF", "400b9113d44de8dfb8541a690aebbeaf8f597d3b",
     "UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00002-of-00002.gguf",
     11520258240, "419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4"),
    ("unsloth", "Qwen4-35B-A3B-GGUF", "400b9113d44de8dfb8541a690aebbeaf8f597d3b",
     "mmproj-BF16.gguf",
     902822144, "db3ccef727493272bd338ca87a3e186caaf5fe442118de1c561f7e07ac15a70e"),
    ("gufo-org", "Qwen4-35B-A3B-DFlash2-GGUF", "66d7eb473e4a26ce6331e7cf78a2551b439e341a",
     "Qwen4-35B-A3B-DFlash2-Q4_K_M.gguf",
     240356608, "a03cca1d7211e663fd032689fe8c128c7d7e8cb47f19632747875fa75cee0cac"),
)


class GufoError(Exception):
    pass


@contextlib.contextmanager
def locked():
    STATE_DIR.mkdir(exist_ok=True)
    with (STATE_DIR / "lock").open("a+b") as lock:
        lock.seek(0)
        if not lock.read(1):
            lock.write(b"\0")
            lock.flush()
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise GufoError("Another wrapper command is managing the server; retry.") from exc
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def executable(explicit=None):
    if explicit:
        path = Path(explicit).expanduser().resolve()
        if not path.is_file():
            raise GufoError(f"Gufo executable not found: {path}")
        return path
    if GFX1150_EXE.is_file():
        return GFX1150_EXE
    candidates = list(INSTALL_DIR.rglob("gufo.exe")) if INSTALL_DIR.exists() else []
    if len(candidates) == 1:
        return candidates[0]
    if len(candidates) > 1:
        raise GufoError("Multiple installed Gufo executables found; pass --exe explicitly.")
    found = shutil.which("gufo.exe")
    if found:
        return Path(found).resolve()
    raise GufoError("Gufo not found. Run 'gufo-serve install' or pass --exe.")


def install():
    with locked():
        if INSTALL_DIR.exists():
            raise GufoError(f"Install directory already exists: {INSTALL_DIR}; it was not changed.")
        print(f"Downloading {VERSION} from GitHub (about 361 MB)...", flush=True)
        with tempfile.TemporaryDirectory(prefix="install-", dir=STATE_DIR) as temporary:
            temp = Path(temporary)
            archive = temp / ARCHIVE
            digest = hashlib.sha256()
            request = urllib.request.Request(URL, headers={"User-Agent": "gufo-serve"})
            with urllib.request.urlopen(request, timeout=60) as response, archive.open("wb") as target:
                while chunk := response.read(1024 * 1024):
                    target.write(chunk)
                    digest.update(chunk)
            if digest.hexdigest() != SHA256:
                raise GufoError("Release SHA-256 mismatch; refusing to extract the archive.")
            unpacked = temp / "unpacked"
            unpacked.mkdir()
            with zipfile.ZipFile(archive) as bundle:
                for member in bundle.infolist():
                    name = PurePosixPath(member.filename.replace("\\", "/"))
                    if name.is_absolute() or ".." in name.parts or ":" in member.filename:
                        raise GufoError(f"Unsafe archive entry: {member.filename}")
                bundle.extractall(unpacked)
            candidates = list(unpacked.rglob("gufo.exe"))
            if len(candidates) != 1:
                raise GufoError(f"Expected one gufo.exe in release; found {len(candidates)}.")
            for attempt in range(10):
                try:
                    unpacked.rename(INSTALL_DIR)
                    break
                except PermissionError:
                    if attempt == 9:
                        raise
                    time.sleep(1)
        print(f"Installed {VERSION} to {INSTALL_DIR}")
        print("Next: gufo-serve diagnose")


def model_root(directory):
    if not directory or not str(directory).strip():
        raise GufoError("Specify --model-dir or set GUFO_MODEL_DIR to an existing shared model cache.")
    root = Path(directory).expanduser().resolve()
    if not root.is_dir():
        raise GufoError(f"Model directory not found: {root}")
    return root


def models(directory):
    root = model_root(directory)
    files = sorted(root.rglob("*.gguf"), key=lambda path: str(path).lower())
    if not files:
        print(f"No GGUF files found in {root}")
    for path in files:
        print(f"{path.relative_to(root)}  ({path.stat().st_size / 1024**3:.2f} GiB)")
    print("Listing files does not imply Gufo supports them; projectors/drafts are listed too.")


def file_hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as file:
        while chunk := file.read(4 * 1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def install_qwen4(directory):
    root = model_root(directory)
    with locked():
        for owner, repo, revision, name, size, expected_hash in QWEN4_FILES:
            target = root / owner / repo / Path(*PurePosixPath(name).parts)
            if target.exists():
                if target.is_file() and target.stat().st_size == size and file_hash(target) == expected_hash:
                    print(f"Verified existing {target}", flush=True)
                    continue
                raise GufoError(f"Existing file differs from pinned release; not overwriting: {target}")
            target.parent.mkdir(parents=True, exist_ok=True)
            partial = target.with_name(target.name + ".part")
            offset = partial.stat().st_size if partial.exists() else 0
            if offset > size:
                raise GufoError(f"Partial file exceeds expected size; inspect {partial}")
            print(f"Downloading {target} ({offset:,} / {size:,} bytes)", flush=True)
            if offset < size:
                url = f"https://huggingface.co/{owner}/{repo}/resolve/{revision}/{name}"
                headers = {"User-Agent": "gufo-serve"}
                if offset:
                    headers["Range"] = f"bytes={offset}-"
                with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=120) as response:
                    if offset and (response.status != 206 or not response.headers.get("Content-Range", "").startswith(f"bytes {offset}-")):
                        raise GufoError("Download server did not honor the resume range; partial file retained.")
                    with partial.open("ab") as file:
                        while chunk := response.read(4 * 1024 * 1024):
                            file.write(chunk)
            if partial.stat().st_size != size or file_hash(partial) != expected_hash:
                raise GufoError(f"Download size or SHA-256 mismatch; inspect {partial}")
            partial.rename(target)
            print(f"Verified {target}", flush=True)


def resolve_model(value, directory):
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = model_root(directory) / path
    path = path.resolve()
    if not path.is_file() or path.suffix.lower() != ".gguf":
        raise GufoError(f"Model GGUF not found: {path}")
    return path


kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.GetProcessTimes.argtypes = [
    wintypes.HANDLE, ctypes.POINTER(wintypes.FILETIME), ctypes.POINTER(wintypes.FILETIME),
    ctypes.POINTER(wintypes.FILETIME), ctypes.POINTER(wintypes.FILETIME),
]
kernel32.GetProcessTimes.restype = wintypes.BOOL
kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
kernel32.GetExitCodeProcess.restype = wintypes.BOOL
kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
kernel32.TerminateProcess.restype = wintypes.BOOL
kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.WaitForSingleObject.restype = wintypes.DWORD
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL


@contextlib.contextmanager
def process(pid, terminate=False):
    access = 0x1000 | 0x00100000 | (1 if terminate else 0)
    handle = kernel32.OpenProcess(access, False, pid)
    if not handle:
        error = ctypes.get_last_error()
        if error == 87:
            yield None
            return
        raise ctypes.WinError(error)
    try:
        yield handle
    finally:
        kernel32.CloseHandle(handle)


def identity(handle):
    created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
    if not kernel32.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited),
                                    ctypes.byref(kernel), ctypes.byref(user)):
        raise ctypes.WinError(ctypes.get_last_error())
    return (created.dwHighDateTime << 32) | created.dwLowDateTime


def running(handle, state):
    if not handle or identity(handle) != state["created"]:
        return False
    code = wintypes.DWORD()
    if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
        raise ctypes.WinError(ctypes.get_last_error())
    return code.value == 259


def read_state():
    if not STATE_FILE.exists():
        return None
    with STATE_FILE.open(encoding="utf-8") as file:
        state = json.load(file)
    if not isinstance(state, dict) or not all(k in state for k in ("pid", "created", "port", "model")):
        raise GufoError(f"Invalid state file: {STATE_FILE}; inspect it before removing it.")
    return state


def request(port, route, payload=None):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(f"http://127.0.0.1:{port}{route}", data=data,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120 if data else 3) as response:
        return response.read().decode("utf-8")


def start(args):
    model = resolve_model(args.model, args.model_dir)
    exe = executable(args.exe)
    with locked():
        from windows_service import service_active
        if service_active():
            raise GufoError("Stop the Windows service before starting a managed server.")
        state = read_state()
        if state:
            with process(state["pid"]) as handle:
                if running(handle, state):
                    raise GufoError(f"Managed server already running (PID {state['pid']}).")
        with socket.socket() as sock:
            if sock.connect_ex(("127.0.0.1", args.port)) == 0:
                raise GufoError(f"Port {args.port} is already in use.")
        STATE_DIR.mkdir(exist_ok=True)
        command = [str(exe), "serve", "--host", "127.0.0.1", "--port", str(args.port),
                   "llm", "--model", str(model), "--served-model-name", args.name,
                   "--context", str(args.context)]
        if args.mmproj:
            command.extend(["--mmproj", str(resolve_model(args.mmproj, args.model_dir))])
        if args.dflash_model:
            command.extend(["--speculative", "dflash2", "--dflash-model",
                            str(resolve_model(args.dflash_model, args.model_dir))])
        with LOG_FILE.open("ab") as log:
            log.write(f"\n--- starting {time.ctime()} ---\n".encode())
            log.flush()
            child = subprocess.Popen(command, cwd=exe.parent, stdin=subprocess.DEVNULL,
                                     stdout=log, stderr=subprocess.STDOUT,
                                     creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
        try:
            with process(child.pid) as handle:
                if not handle:
                    raise GufoError(f"Gufo exited immediately. See {LOG_FILE}")
                created = identity(handle)
            state = {"pid": child.pid, "created": created, "port": args.port,
                     "model": args.name, "model_path": str(model), "command": command}
            temp = STATE_FILE.with_suffix(".tmp")
            temp.write_text(json.dumps(state, indent=2), encoding="utf-8")
            temp.replace(STATE_FILE)
        except Exception:
            child.terminate()
            child.wait()
            raise
        time.sleep(2)
        if child.poll() is not None:
            raise GufoError(f"Gufo exited with code {child.returncode}. See {LOG_FILE}")
        print(f"Started PID {child.pid}; model loading may take time.")
        print(f"Use 'gufo-serve status' to check readiness. Log: {LOG_FILE}")


def status():
    with locked():
        state = read_state()
        if not state:
            print("No managed server.")
            return
        with process(state["pid"]) as handle:
            if not running(handle, state):
                print(f"Managed server is not running. Last log: {LOG_FILE}")
                return
        print(f"Running PID {state['pid']}; model {state['model']}; port {state['port']}")
        try:
            request(state["port"], "/ready")
            print("Ready.")
        except (urllib.error.URLError, OSError) as exc:
            print(f"Not ready: {exc}")


def stop():
    with locked():
        state = read_state()
        if not state:
            print("No managed server.")
            return
        with process(state["pid"], terminate=True) as handle:
            if running(handle, state):
                if not kernel32.TerminateProcess(handle, 1):
                    raise ctypes.WinError(ctypes.get_last_error())
                if kernel32.WaitForSingleObject(handle, 10000) != 0:
                    raise GufoError("Timed out waiting for Gufo to exit; state retained.")
                print(f"Stopped PID {state['pid']}.")
            else:
                print("Managed server is not running.")
        STATE_FILE.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("install", help=f"Install pinned Gufo {VERSION} Windows release")
    listing = sub.add_parser("models", help="List GGUF files (not a compatibility check)")
    listing.add_argument("--model-dir", default=MODEL_DIR)
    model_install = sub.add_parser("install-qwen4", help="Download Gufo's pinned Qwen4 Q4 to the shared cache")
    model_install.add_argument("--model-dir", default=MODEL_DIR)
    diagnose = sub.add_parser("diagnose", help="Run Gufo hardware diagnostics")
    diagnose.add_argument("--exe")
    launch = sub.add_parser("start", help="Start a managed localhost server")
    launch.add_argument("model", help="GGUF path, absolute or relative to model cache")
    launch.add_argument("--model-dir", default=MODEL_DIR)
    launch.add_argument("--exe")
    launch.add_argument("--name", default="gufo")
    launch.add_argument("--port", type=int, default=8080)
    launch.add_argument("--context", type=int, default=4096)
    launch.add_argument("--mmproj")
    launch.add_argument("--dflash-model")
    qwen4 = sub.add_parser("start-qwen4", help="Start pinned Qwen4 Q4 with its DFlash2 drafter")
    qwen4.add_argument("--model-dir", default=MODEL_DIR)
    qwen4.add_argument("--exe")
    qwen4.add_argument("--name", default="qwen4")
    qwen4.add_argument("--port", type=int, default=8080)
    qwen4.add_argument("--context", type=int, default=QWEN4_CONTEXT)
    qwen4.add_argument("--vision", action="store_true", help="Load the image projector")
    bench = sub.add_parser("benchmark", help="Benchmark Qwen4 and save JSON results")
    bench.add_argument("--repetitions", type=int, default=3)
    bench.add_argument("--warmup", type=int, default=1)
    bench.add_argument("--model-dir", default=MODEL_DIR)
    bench.add_argument("--exe")
    sub.add_parser("status", help="Show managed process and readiness")
    sub.add_parser("stop", help="Stop only the managed process")
    for action, help_text in (
        ("service-start", "Start the Windows service"),
        ("service-stop", "Stop the Windows service"),
        ("service-status", "Show Windows service state and model readiness"),
        ("service-test", "Send a short request to the Windows service"),
        ("service-logs", "Show recent Windows service output"),
        ("service-uninstall", "Remove the stopped Windows service (administrator)"),
    ):
        sub.add_parser(action, help=help_text)
    service_install = sub.add_parser("service-install", help="Install a manually started Windows service (administrator)")
    service_install.add_argument("--model-dir", default=MODEL_DIR)
    service_install.add_argument("--exe")
    service_install.add_argument("--context", type=int, default=QWEN4_CONTEXT)
    logs = sub.add_parser("logs", help="Show recent server log lines")
    logs.add_argument("--lines", type=int, default=50)
    test = sub.add_parser("test", help="Send a short chat request to the managed server")
    test.add_argument("--prompt", default="Say hello briefly.")
    args = parser.parse_args()
    if args.action == "install":
        install()
    elif args.action == "models":
        models(args.model_dir)
    elif args.action == "install-qwen4":
        install_qwen4(args.model_dir)
    elif args.action == "diagnose":
        return subprocess.run([str(executable(args.exe)), "diagnose"], check=False).returncode
    elif args.action in ("start", "start-qwen4"):
        if not 1 <= args.port <= 65535 or args.context <= 0 or not args.name.strip():
            raise GufoError("Port must be 1-65535, context positive, and name nonempty.")
        if args.action == "start-qwen4":
            args.model = QWEN4_MODEL
            args.dflash_model = QWEN4_DRAFT
            args.mmproj = QWEN4_PROJECTOR if args.vision else None
        start(args)
    elif args.action == "status":
        status()
    elif args.action == "stop":
        stop()
    elif args.action == "benchmark":
        from benchmark import run_benchmark
        run_benchmark(args.repetitions, args.warmup, args.model_dir, args.exe)
    elif args.action.startswith("service-"):
        import windows_service
        windows_service.run(args.action, args)
    elif args.action == "logs":
        if args.lines < 1:
            raise GufoError("--lines must be positive.")
        if not LOG_FILE.exists():
            raise GufoError("No server log exists yet.")
        from collections import deque
        with LOG_FILE.open(encoding="utf-8", errors="replace") as log:
            print("".join(deque(log, maxlen=args.lines)), end="")
    elif args.action == "test":
        with locked():
            state = read_state()
            if not state:
                raise GufoError("No managed server.")
            with process(state["pid"]) as handle:
                if not running(handle, state):
                    raise GufoError("Managed server is not running.")
            result = request(state["port"], "/v1/chat/completions",
                             {"model": state["model"], "messages": [
                                 {"role": "user", "content": args.prompt}], "max_tokens": 64})
        print(result)
    return 0


if __name__ == "__main__":
    sys.modules["gufo_serve"] = sys.modules[__name__]
    try:
        sys.exit(main())
    except (GufoError, OSError, ValueError, subprocess.SubprocessError, zipfile.BadZipFile) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)
