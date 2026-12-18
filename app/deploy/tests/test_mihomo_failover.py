"""Exercise both renderers together using synthetic providers only."""

import runpy
import unittest
from pathlib import Path

import yaml

BIN = Path(__file__).resolve().parents[1] / "bin"
failover = runpy.run_path(str(BIN / "qp-mihomo-failover"))
render = failover["render"]
telegram = runpy.run_path(str(BIN / "qp-telegram-routes"))
PROVIDER = {"proxies": [
    {"name": name, "type": "ss", "password": "fixture-only"} for name in telegram["NODES"].values()
]}
JD = {"name": "QP-TG-Independent", "type": "http", "server": "127.0.0.1", "port": 38188, "udp": False}
DMIT = [
    {"name": "DMIT-LAX-REALITY", "type": "vless", "server": "192.0.2.10", "port": 443, "uuid": "fixture-uuid"},
    {"name": "DMIT-LAX-Hy2", "type": "hysteria2", "server": "192.0.2.10", "port": 443, "password": "fixture-secret"},
]
DMIT_NAMES = [node["name"] for node in DMIT]
DMIT_BASE = """mode: rule
listeners:
  - {name: docker, type: http, port: 7890}
proxy-providers:
  subscription-1x: {type: file, path: ./home04-relay.yaml}
  qp-global-jd: {type: file, path: ./telegram-independent.yaml}
  qp-telegram-home04: {type: file, path: ./home04-relay.yaml}
proxy-groups:
- {name: 📲 Telegram, type: fallback, use: [qp-telegram-home04]}
- {name: 🦄 独角兽, type: fallback, use: [subscription-1x, qp-global-jd], proxies: [DMIT-LAX-REALITY, DMIT-LAX-Hy2]}
- {name: 订阅更新出口, type: fallback, use: [subscription-1x, qp-global-jd], filter: HK, hidden: true}
- {name: ads, type: select, proxies: [REJECT, DIRECT], use: [subscription-1x]}
- {name: default, type: select, proxies: [DMIT-LAX-REALITY, DMIT-LAX-Hy2, DIRECT, 🦄 独角兽], use: [subscription-1x]}
rules:
    - DOMAIN-SUFFIX,t.me,📲 Telegram
    - IP-CIDR,192.0.2.0/24,📲 Telegram,no-resolve
    - DOMAIN,blocked.invalid,REJECT
    - DOMAIN,local.invalid,DIRECT
    - DOMAIN,ads.invalid,ads
    - MATCH,default
"""
BASE = """mode: rule
listeners:
  - {name: docker, type: http, port: 7890}
proxy-providers:
  subscription-1x: {type: file, path: ./home04-relay.yaml}
  qp-telegram-home04: {type: file, path: ./home04-relay.yaml}
proxy-groups:
- {name: 📲 Telegram, type: fallback, use: [qp-telegram-home04]}
- {name: 🦄 独角兽, type: select, use: [subscription-1x]}
- {name: 订阅更新出口, type: fallback, use: [subscription-1x], filter: HK, hidden: true}
- {name: ads, type: select, proxies: [REJECT, DIRECT], use: [subscription-1x]}
- {name: default, type: select, proxies: [🦄 独角兽, DIRECT], use: [subscription-1x]}
rules:
    - DOMAIN-SUFFIX,t.me,📲 Telegram
    - IP-CIDR,192.0.2.0/24,📲 Telegram,no-resolve
    - DOMAIN,blocked.invalid,REJECT
    - DOMAIN,local.invalid,DIRECT
    - DOMAIN,ads.invalid,ads
    - MATCH,default
"""


class MihomoFailoverTest(unittest.TestCase):
    def setUp(self):
        self.original = telegram["render"](BASE, PROVIDER, JD)

    def test_runtime_rejects_persisted_overrides_even_when_hk_is_healthy(self):
        providers = {
            "subscription-1x": {"proxies": [{"name": "hk04", "alive": True}]},
            "qp-global-jd": {"proxies": [{"name": "jd", "alive": True}]},
        }
        groups = {
            name: {"type": "Fallback", "all": ["hk04", "jd"], "now": "hk04", "fixed": ""}
            for name in ("🦄 独角兽", "订阅更新出口")
        }
        verify = failover["verify_runtime"]
        verify(groups, providers)
        for group in groups.values():
            for pin in ("hk02-retired", "hk04", "jd"):
                group["fixed"] = pin
                with self.assertRaisesRegex(RuntimeError, "Manual override"):
                    verify(groups, providers)
            group["fixed"] = ""
        providers["subscription-1x"]["proxies"][0]["alive"] = False
        with self.assertRaisesRegex(RuntimeError, "disagrees"):
            verify(groups, providers)
        for group in groups.values():
            group["now"] = "jd"
        verify(groups, providers)
        providers["qp-global-jd"]["proxies"][0]["alive"] = False
        with self.assertRaisesRegex(RuntimeError, "No usable"):
            verify(groups, providers)

    def test_both_fallbacks_and_business_selectors(self):
        doc = yaml.safe_load(render(self.original))
        order = ["subscription-1x", "qp-global-jd"]
        for key, path in zip(order, ["./home04-relay.yaml", "./telegram-independent.yaml"]):
            provider = doc["proxy-providers"][key]
            self.assertEqual(provider["path"], path)
            check = provider["health-check"]
            self.assertTrue(check["enable"])
            self.assertFalse(check["lazy"])
            self.assertEqual((check["interval"], check["timeout"]), (30, 6000))
        groups = {g["name"]: g for g in doc["proxy-groups"]}
        for name in ("🦄 独角兽", "订阅更新出口"):
            self.assertEqual(groups[name]["type"], "fallback")
            self.assertEqual(groups[name]["use"], order)
            self.assertEqual(groups[name]["empty-fallback"], "REJECT")
            self.assertNotIn("filter", groups[name])
        self.assertTrue(groups["订阅更新出口"]["hidden"])
        self.assertEqual(groups["ads"]["proxies"], ["REJECT", "DIRECT", "🦄 独角兽"])
        self.assertEqual(groups["default"]["proxies"], ["🦄 独角兽", "DIRECT"])
        for name in ("ads", "default"):
            self.assertNotIn("use", groups[name])

    def test_preserves_bot_overlay_and_only_retargets_other_telegram_rules(self):
        candidate = render(self.original)
        before, after = yaml.safe_load(self.original), yaml.safe_load(candidate)
        self.assertEqual(after["rules"][:9], before["rules"][:9])
        self.assertEqual(after["rules"][9:11], [
            "DOMAIN-SUFFIX,t.me,🦄 独角兽", "IP-CIDR,192.0.2.0/24,🦄 独角兽,no-resolve"
        ])
        self.assertEqual(after["rules"][11:], before["rules"][11:])
        self.assertEqual(after["proxy-groups"][:2], before["proxy-groups"][:2])
        shared = telegram["render"](candidate, PROVIDER, JD)
        updated = yaml.safe_load(shared)
        after["proxy-groups"][0]["proxies"].insert(0, "🦄 独角兽")
        self.assertEqual(updated, after)
        self.assertEqual(telegram["render"](shared, PROVIDER, JD), shared)
        self.assertEqual(render(shared), shared)
        self.assertEqual(render(candidate), candidate)

    def test_rejects_unmanaged_routes_and_providers(self):
        for old, new in [
            ("mode: rule", "mode: global"),
            ("MATCH,default", "MATCH,unknown"),
            ("DOMAIN,api.telegram.org,QP-Telegram", "DOMAIN,api.telegram.org,DIRECT"),
            ("rules:\n# BEGIN", "rules:\n    - MATCH,DIRECT\n# BEGIN"),
            ("REJECT, DIRECT", "REJECT, raw-node"),
            ("./home04-relay.yaml", "./unexpected.yaml"),
            ("mode: rule", "mode: rule\nmode: rule"),
        ]:
            with self.subTest(new=new), self.assertRaises(ValueError):
                render(self.original.replace(old, new, 1))

    def test_extra_primary_relays_render_and_validate(self):
        original = telegram["render"](DMIT_BASE, PROVIDER, JD, DMIT)
        candidate = render(original)
        self.assertEqual(render(candidate), candidate)
        self.assertEqual(telegram["render"](candidate, PROVIDER, JD, DMIT), candidate)
        doc = yaml.safe_load(candidate)
        proxies = [node["name"] for node in doc["proxies"]]
        self.assertEqual(proxies, ["QP-TG-JP", "QP-TG-SG", "QP-TG-Independent", *DMIT_NAMES])
        groups = {g["name"]: g for g in doc["proxy-groups"]}
        self.assertEqual(groups["🦄 独角兽"]["proxies"], DMIT_NAMES)
        self.assertEqual(groups["🦄 独角兽"]["use"], ["subscription-1x", "qp-global-jd"])
        self.assertNotIn("proxies", groups["订阅更新出口"])
        self.assertEqual(groups["default"]["proxies"], [*DMIT_NAMES, "DIRECT", "🦄 独角兽"])
        self.assertNotIn("use", groups["default"])
        self.assertEqual(failover["extra_relays"](doc), DMIT_NAMES)

    def test_rejects_mismatched_or_unmanaged_extra_relays(self):
        original = telegram["render"](DMIT_BASE, PROVIDER, JD, DMIT)
        for old, new in [
            ("proxies: [DMIT-LAX-REALITY, DMIT-LAX-Hy2]", "proxies: [DMIT-LAX-Hy2, DMIT-LAX-REALITY]"),
            ("proxies: [DMIT-LAX-REALITY, DMIT-LAX-Hy2]", "proxies: [DMIT-LAX-REALITY]"),
            ("proxies: [DMIT-LAX-REALITY, DMIT-LAX-Hy2]", "proxies: []"),
            ("hidden: true}", "hidden: true, proxies: [DMIT-LAX-REALITY]}"),
            ("[DMIT-LAX-REALITY, DMIT-LAX-Hy2, DIRECT, 🦄 独角兽]", "[raw-node, DIRECT, 🦄 独角兽]"),
        ]:
            with self.subTest(new=new), self.assertRaises(ValueError):
                render(original.replace(old, new, 1))

    def test_runtime_checks_extra_primary_relay_health(self):
        providers = {
            "subscription-1x": {"proxies": [{"name": "hk04", "alive": True}]},
            "qp-global-jd": {"proxies": [{"name": "jd", "alive": True}]},
        }
        groups = {
            DMIT[0]["name"]: {"type": "Vless", "alive": True},
            DMIT[1]["name"]: {"type": "Hysteria2", "alive": True},
            "🦄 独角兽": {
                "type": "Fallback", "all": [*DMIT_NAMES, "hk04", "jd"], "now": DMIT[0]["name"], "fixed": "",
            },
            "订阅更新出口": {"type": "Fallback", "all": ["hk04", "jd"], "now": "hk04", "fixed": ""},
        }
        verify = failover["verify_runtime"]
        verify(groups, providers, DMIT_NAMES)
        groups[DMIT[0]["name"]]["alive"] = False
        groups["🦄 独角兽"]["now"] = DMIT[1]["name"]
        verify(groups, providers, DMIT_NAMES)
        groups[DMIT[1]["name"]]["alive"] = False
        groups["🦄 独角兽"]["now"] = "hk04"
        verify(groups, providers, DMIT_NAMES)
        groups[DMIT[0]["name"]]["alive"] = True
        with self.assertRaisesRegex(RuntimeError, "disagrees"):
            verify(groups, providers, DMIT_NAMES)
        groups[DMIT[0]["name"]]["alive"] = False
        groups["🦄 独角兽"]["now"] = "hk04"
        providers["subscription-1x"]["proxies"][0]["alive"] = False
        groups["订阅更新出口"]["now"] = "jd"
        with self.assertRaisesRegex(RuntimeError, "disagrees"):
            verify(groups, providers, DMIT_NAMES)
        groups[DMIT[0]["name"]]["alive"] = True
        groups["🦄 独角兽"]["now"] = DMIT[0]["name"]
        verify(groups, providers, DMIT_NAMES)
        del groups[DMIT[0]["name"]]["alive"]
        with self.assertRaisesRegex(RuntimeError, "Missing static relay health"):
            verify(groups, providers, DMIT_NAMES)
