import json
from pathlib import Path
import subprocess
import unittest
from unittest import mock
import xml.etree.ElementTree as ET

import gufo_serve as gufo
import windows_service as service


class ServiceTests(unittest.TestCase):
    def test_config_uses_foreground_gufo_and_shared_models(self):
        model = Path(r"C:\Models\model.gguf")
        draft = Path(r"C:\Models\draft.gguf")
        config = ET.fromstring(service.config_xml(model, draft, 32768))
        self.assertEqual(config.findtext("startmode"), "Manual")
        self.assertEqual(config.findtext("serviceaccount/user"), "LocalService")
        self.assertEqual(config.findtext("executable"), str(service.RUNTIME / "gufo.exe"))
        self.assertIn("--host 127.0.0.1 --port 8080", config.findtext("arguments"))
        self.assertIn("--context 32768", config.findtext("arguments"))
        self.assertIn(str(model), config.findtext("arguments"))
        self.assertNotIn("start-qwen4", config.findtext("arguments"))

    @mock.patch("windows_service.subprocess.run")
    def test_rejects_unrelated_service(self, run):
        run.return_value = subprocess.CompletedProcess(
            [], 0, json.dumps({"PathName": r"C:\other.exe", "StartName": "LocalSystem"}), "")
        with self.assertRaises(gufo.GufoError):
            service.service_info()

    @mock.patch("windows_service.subprocess.run")
    def test_service_query_failure_is_not_treated_as_absent(self, run):
        run.return_value = subprocess.CompletedProcess([], 1, "", "access denied")
        with self.assertRaises(gufo.GufoError):
            service.service_info()


if __name__ == "__main__":
    unittest.main()
