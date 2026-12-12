"""Exercise the candidate generator and the existing route validator on synthetic YAML."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

BIN = Path(__file__).resolve().parents[1] / "bin"
TOOL = BIN / "qp-telegram-provider"
ROUTES = BIN / "qp-telegram-routes"
DEDICATED = "qp-telegram-home04"
BASE = """# fixture-private-marker
listeners:
  - {name: original, port: 7891}
proxy-providers:
  subscription-1x:
    type: file
    path: ./home04-relay.yaml
    health-check: {enable: true, url: https://www.gstatic.com/generate_204, interval: 300}
proxy-groups:
- name: Other
  type: select
  use: [subscription-1x]
- name: 📲 Telegram
  type: fallback
  url: https://api.telegram.org
  interval: 60
  timeout: 10000
  lazy: false
  expected-status: 200-399
  use:
    - 'subscription-1x'  # preserve this comment
  filter: "^fixture$"
rules:
    - MATCH,DIRECT
"""


class TelegramProviderTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = self.root / "config.yaml"
        self.config.write_text(BASE)
        self.out = self.root / "candidate.yaml"

    def invoke(self, config, *extra, tool=TOOL, success=True):
        proc = subprocess.run(
            [str(tool), "--config", config, *extra], capture_output=True, text=True, check=False
        )
        self.assertNotIn("fixture-private", proc.stdout + proc.stderr)
        self.assertEqual(proc.returncode == 0, success, proc.stderr)

    def test_only_two_changes_and_private_replay(self):
        self.invoke(self.config, success=False)
        self.invoke(self.config, "--out", self.out)
        self.assertEqual(self.config.read_text(), BASE)
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o600)
        text = self.out.read_text()
        self.assertIn("# preserve this comment", text)
        doc = yaml.safe_load(text)
        dedicated = doc["proxy-providers"].pop(DEDICATED)
        self.assertEqual(dedicated, {
            "type": "file", "path": "./home04-relay.yaml",
            "health-check": {"enable": True, "url": "https://api.telegram.org", "interval": 60,
                             "timeout": 10000, "lazy": False, "expected-status": "200-399"},
        })
        self.assertEqual(doc["proxy-groups"][1]["use"], [DEDICATED])
        doc["proxy-groups"][1]["use"] = ["subscription-1x"]
        self.assertEqual(doc, yaml.safe_load(BASE))
        self.invoke(self.out)
        replay = self.root / "replay.yaml"
        self.invoke(self.out, "--out", replay)
        self.assertEqual(replay.read_bytes(), self.out.read_bytes())
        self.invoke(self.config, "--out", self.config, success=False)
        self.assertEqual(self.config.read_text(), BASE)

    def test_invalid_source_and_conflicting_provider_fail_closed(self):
        for original in (
            BASE.replace("home04-relay", "other"),
            BASE.replace("timeout: 10000", "timeout: 500"),
            BASE.replace("type: fallback", "type: fallback\n  type: fallback"),
            BASE.replace("use: [subscription-1x]", f"use: [{DEDICATED}]"),
            BASE.replace("proxy-providers:", f"proxy-providers:\n  {DEDICATED}: {{}}"),
            "secret: [fixture-private",
        ):
            with self.subTest():
                self.config.write_text(original)
                self.invoke(self.config, "--out", self.out, success=False)
                self.assertFalse(self.out.exists())

    def test_routes_overlay_still_valid(self):
        data = {"proxies": [
            {"name": f"{label} 01丨1x {alias}", "type": "ss", "password": "fixture-private"}
            for label, alias in [("🇯🇵 日本", "JP"), ("🇸🇬 新加坡", "SG")]
        ]}
        subscription = self.root / "subscription.yaml"
        subscription.write_text(json.dumps(data, ensure_ascii=False))
        overlay = self.root / "overlay.yaml"
        self.invoke(self.config, "--provider", subscription, "--out", overlay, tool=ROUTES)
        self.invoke(overlay, "--out", self.out)
        self.invoke(self.out, "--provider", subscription, tool=ROUTES)


if __name__ == "__main__":
    unittest.main()
