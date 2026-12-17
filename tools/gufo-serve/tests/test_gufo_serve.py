import json
import hashlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import gufo_serve as gufo


class WrapperTests(unittest.TestCase):
    def test_prefers_local_gpu_build_unless_executable_is_explicit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            gpu = root / "gpu" / "gufo.exe"
            gpu.parent.mkdir()
            gpu.touch()
            other = root / "other.exe"
            other.touch()
            with mock.patch.object(gufo, "GFX1150_EXE", gpu):
                self.assertEqual(gufo.executable(), gpu)
                self.assertEqual(gufo.executable(other), other)

    def test_qwen4_download_resumes_and_preserves_existing_files(self):
        data = b"model contents"
        files = (("publisher", "model", "revision", "weights.gguf",
                  len(data), hashlib.sha256(data).hexdigest()),)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "publisher" / "model" / "weights.gguf"
            target.parent.mkdir(parents=True)
            partial = target.with_name(target.name + ".part")
            partial.write_bytes(data[:5])
            response = io.BytesIO(data[5:])
            response.status = 206
            response.headers = {"Content-Range": f"bytes 5-{len(data) - 1}/{len(data)}"}
            with mock.patch.object(gufo, "STATE_DIR", root / "state"), \
                 mock.patch.object(gufo, "QWEN4_FILES", files), \
                 mock.patch("urllib.request.urlopen", return_value=response) as download:
                gufo.install_qwen4(root)
                self.assertEqual(download.call_args.args[0].get_header("Range"), "bytes=5-")
                self.assertEqual(target.read_bytes(), data)
                target.write_bytes(b"other")
                with self.assertRaises(gufo.GufoError):
                    gufo.install_qwen4(root)
                self.assertEqual(target.read_bytes(), b"other")

    def test_resolve_model_relative_to_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            model = Path(directory) / "model.gguf"
            model.write_bytes(b"test")
            self.assertEqual(gufo.resolve_model("model.gguf", directory), model)
            with self.assertRaises(gufo.GufoError):
                gufo.resolve_model("missing.gguf", directory)
            self.assertEqual(gufo.resolve_model(str(model), None), model)
            with self.assertRaisesRegex(gufo.GufoError, "GUFO_MODEL_DIR"):
                gufo.resolve_model("model.gguf", None)
            with self.assertRaisesRegex(gufo.GufoError, "GUFO_MODEL_DIR"):
                gufo.models(None)

    def test_benchmark_forwards_explicit_runtime_and_cache(self):
        argv = ["gufo-serve", "benchmark", "--model-dir", r"D:\cache",
                "--exe", r"D:\runtime\gufo.exe", "--warmup", "0", "--repetitions", "2"]
        with mock.patch.object(sys, "argv", argv), \
             mock.patch("benchmark.run_benchmark") as run:
            self.assertEqual(gufo.main(), 0)
        run.assert_called_once_with(2, 0, r"D:\cache", r"D:\runtime\gufo.exe")

    def test_service_install_forwards_explicit_configuration(self):
        argv = ["gufo-serve", "service-install", "--model-dir", r"D:\cache",
                "--exe", r"D:\runtime\gufo.exe", "--context", "32768"]
        with mock.patch.object(sys, "argv", argv), \
             mock.patch("windows_service.run") as run:
            self.assertEqual(gufo.main(), 0)
        action, args = run.call_args.args
        self.assertEqual(action, "service-install")
        self.assertEqual((args.model_dir, args.exe, args.context),
                         (r"D:\cache", r"D:\runtime\gufo.exe", 32768))

    def test_stop_rejects_reused_pid_and_stops_owned_process(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(child.wait)
        self.addCleanup(lambda: child.poll() is None and child.terminate())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with mock.patch.object(gufo, "STATE_DIR", root), \
                 mock.patch.object(gufo, "STATE_FILE", root / "server.json"):
                with gufo.process(child.pid) as handle:
                    self.assertIsNotNone(handle)
                    created = gufo.identity(handle)
                state = {"pid": child.pid, "created": created + 1, "port": 8080, "model": "test"}
                gufo.STATE_FILE.write_text(json.dumps(state), encoding="utf-8")
                gufo.stop()
                self.assertIsNone(child.poll())
                state["created"] = created
                gufo.STATE_FILE.write_text(json.dumps(state), encoding="utf-8")
                gufo.stop()
                self.assertIsNotNone(child.poll())
                self.assertFalse(gufo.STATE_FILE.exists())

    def test_install_rejects_existing_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            install = root / gufo.VERSION
            install.mkdir()
            with mock.patch.object(gufo, "STATE_DIR", root), \
                 mock.patch.object(gufo, "INSTALL_DIR", install), \
                 mock.patch("urllib.request.urlopen") as download:
                with self.assertRaises(gufo.GufoError):
                    gufo.install()
                download.assert_not_called()


if __name__ == "__main__":
    unittest.main()
