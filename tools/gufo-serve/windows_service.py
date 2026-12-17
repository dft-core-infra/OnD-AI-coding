"""Windows service deployment and control."""

from collections import deque
import ctypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

import gufo_serve as gufo

NAME = "GufoServe"
DEPLOYMENT = Path(os.environ["ProgramData"]) / NAME
HOST = DEPLOYMENT / "GufoServe.exe"
CONFIG = DEPLOYMENT / "GufoServe.xml"
RUNTIME = DEPLOYMENT / "runtime"
LOGS = DEPLOYMENT / "logs"
HOST_URL = "https://github.com/winsw/winsw/releases/download/v2.12.0/WinSW-x64.exe"
HOST_SHA256 = "05b82d46ad331cc16bdc00de5c6332c1ef818df8ceefcd49c726553209b3a0da"


def service_info():
    command = ("$ErrorActionPreference='Stop'; "
               "$s=Get-CimInstance Win32_Service -Filter \"Name='GufoServe'\"; "
               "if ($null -ne $s) { $s | Select-Object Name,PathName,StartName,State,StartMode "
               "| ConvertTo-Json -Compress }")
    result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                            capture_output=True, text=True)
    if result.returncode:
        raise gufo.GufoError(f"Cannot query Windows service: {result.stderr.strip()}")
    if not result.stdout.strip():
        return None
    info = json.loads(result.stdout)
    binary = info["PathName"].strip()
    expected = str(HOST).lower()
    if binary.lower() not in (expected, f'"{expected}"'):
        raise gufo.GufoError(f"A different service named {NAME} exists; it was not changed.")
    if info["StartName"].lower() not in ("nt authority\\localservice", "localservice"):
        raise gufo.GufoError(f"{NAME} uses an unexpected service account; inspect its configuration.")
    return info


def service_active():
    info = service_info()
    return info is not None and info["State"] != "Stopped"


def config_xml(model, draft, context):
    root = ET.Element("service")
    args = ["serve", "--host", "127.0.0.1", "--port", "8080", "llm",
            "--model", str(model), "--served-model-name", "qwen4", "--context", str(context),
            "--speculative", "dflash2", "--dflash-model", str(draft)]
    for name, value in (
        ("id", NAME), ("name", "Gufo Serve"),
        ("description", "Manually started local Qwen4 inference server."),
        ("startmode", "Manual"), ("executable", str(RUNTIME / "gufo.exe")),
        ("arguments", subprocess.list2cmdline(args)),
        ("workingdirectory", str(RUNTIME)), ("logpath", str(LOGS)),
    ):
        ET.SubElement(root, name).text = value
    account = ET.SubElement(root, "serviceaccount")
    ET.SubElement(account, "domain").text = "NT AUTHORITY"
    ET.SubElement(account, "user").text = "LocalService"
    ET.SubElement(root, "onfailure", action="restart", delay="30 sec")
    ET.SubElement(root, "onfailure", action="none")
    ET.SubElement(root, "resetfailure").text = "1 hour"
    log = ET.SubElement(root, "log", mode="roll-by-size")
    ET.SubElement(log, "sizeThreshold").text = "10240"
    return ET.tostring(root, encoding="unicode")


def host_command(action):
    if not HOST.is_file() or gufo.file_hash(HOST) != HOST_SHA256:
        raise gufo.GufoError(f"Service host missing or SHA-256 mismatch: {HOST}")
    result = subprocess.run([str(HOST), action], cwd=DEPLOYMENT, check=False)
    if result.returncode:
        raise gufo.GufoError(f"Service {action} failed (exit {result.returncode}); check permissions and service logs.")


def download_host():
    request = urllib.request.Request(HOST_URL, headers={"User-Agent": "gufo-serve"})
    with tempfile.NamedTemporaryFile(dir=DEPLOYMENT, delete=False) as temp:
        path = Path(temp.name)
    try:
        digest = hashlib.sha256()
        with urllib.request.urlopen(request, timeout=120) as response, path.open("wb") as target:
            while chunk := response.read(1024 * 1024):
                digest.update(chunk)
                target.write(chunk)
        if digest.hexdigest() != HOST_SHA256:
            raise gufo.GufoError("WinSW SHA-256 mismatch; refusing to install it.")
        path.replace(HOST)
    finally:
        path.unlink(missing_ok=True)


def install(model_dir, exe_path, context):
    if not ctypes.windll.shell32.IsUserAnAdmin():
        raise gufo.GufoError("Service installation requires an elevated administrator terminal.")
    if context <= 0:
        raise gufo.GufoError("Context must be positive.")
    with gufo.locked():
        if service_info() is not None:
            raise gufo.GufoError(f"Service {NAME} already exists; it was not changed.")
        if DEPLOYMENT.exists():
            raise gufo.GufoError(f"Deployment directory already exists; inspect it first: {DEPLOYMENT}")
        exe = gufo.executable(exe_path)
        if exe.name.lower() != "gufo.exe":
            raise gufo.GufoError("The service runtime executable must be named gufo.exe.")
        source = exe.parent
        model = gufo.resolve_model(gufo.QWEN4_MODEL, model_dir)
        draft = gufo.resolve_model(gufo.QWEN4_DRAFT, model_dir)
        print(f"Creating protected service deployment in {DEPLOYMENT}...", flush=True)
        DEPLOYMENT.mkdir()
        subprocess.run(["icacls.exe", str(DEPLOYMENT), "/inheritance:r", "/grant:r",
                        "*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F",
                        "*S-1-5-32-545:(OI)(CI)RX", "*S-1-5-19:(OI)(CI)RX"],
                       check=True, stdout=subprocess.DEVNULL)
        LOGS.mkdir()
        subprocess.run(["icacls.exe", str(LOGS), "/grant:r", "*S-1-5-19:(OI)(CI)M"],
                       check=True, stdout=subprocess.DEVNULL)
        print("Copying the existing Gufo build; model files remain in the shared cache...", flush=True)
        shutil.copytree(source, RUNTIME)
        download_host()
        CONFIG.write_text(config_xml(model, draft, context), encoding="utf-8")
        host_command("install")
    print("Installed GufoServe: manual startup, NT AUTHORITY\\LocalService.")


def run(action, args):
    if action == "service-install":
        install(args.model_dir, args.exe, args.context)
        return
    info = service_info()
    if info is None:
        if action == "service-status":
            print("Windows service is not installed.")
            return
        raise gufo.GufoError(f"Windows service {NAME} is not installed.")
    if action == "service-status":
        print(f"Windows service: {info['State']}; startup: {info['StartMode']}; account: {info['StartName']}")
        if info["State"] == "Running":
            try:
                gufo.request(8080, "/ready")
                print("Model ready.")
            except (urllib.error.URLError, OSError) as exc:
                print(f"Model not ready: {exc}")
    elif action == "service-test":
        if info["State"] != "Running":
            raise gufo.GufoError("Windows service is not running.")
        print(gufo.request(8080, "/v1/chat/completions",
                           {"model": "qwen4", "messages": [
                               {"role": "user", "content": "Say hello briefly."}], "max_tokens": 64}))
    elif action == "service-logs":
        found = False
        for name in ("GufoServe.err.log", "GufoServe.out.log", "GufoServe.wrapper.log"):
            log = LOGS / name
            if log.exists():
                found = True
                with log.open(encoding="utf-8", errors="replace") as file:
                    lines = "".join(deque(file, maxlen=50))
                if lines:
                    print(f"--- {name} ---")
                    print(lines, end="")
        if not found:
            raise gufo.GufoError(f"No service logs exist yet in {LOGS}.")
    elif action == "service-start":
        with gufo.locked():
            state = gufo.read_state()
            if state:
                with gufo.process(state["pid"]) as handle:
                    if gufo.running(handle, state):
                        raise gufo.GufoError("Stop the managed server before starting the service.")
            host_command("start")
    elif action == "service-stop":
        host_command("stop")
    elif action == "service-uninstall":
        if not ctypes.windll.shell32.IsUserAnAdmin():
            raise gufo.GufoError("Service removal requires an elevated administrator terminal.")
        if info["State"] != "Stopped":
            raise gufo.GufoError("Stop the Windows service before removing it.")
        host_command("uninstall")
        print(f"Service removed. Protected runtime remains at {DEPLOYMENT}; remove it separately if desired.")
