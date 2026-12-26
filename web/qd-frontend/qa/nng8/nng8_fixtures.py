"""Synthetic, non-production evidence for candidate tests and local UI review."""

import hashlib
import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def entry(payload):
    return {"payload": deepcopy(payload), "sha256": hashlib.sha256(canonical(payload).encode("utf-8")).hexdigest()}


def rehash(bundle, name):
    bundle["documents"][name] = entry(bundle["documents"][name]["payload"])
    return bundle


def make_bundle(now=None):
    now = now or datetime.now(UTC)
    if now.tzinfo is None:
        raise ValueError("aware synthetic clock required")
    now = now.astimezone(UTC)
    stamp = now.isoformat()
    business = (now - timedelta(hours=2)).isoformat()
    day = now.date().isoformat()
    policy = {"deadlineAt": (now + timedelta(hours=10)).isoformat()}
    report_sha = hashlib.sha256("合成测试报告，非真实 nnG8 研究".encode()).hexdigest()
    docs = {
        "today": {
            "schemaVersion": 1,
            "page": "today",
            "exportedAt": stamp,
            "sourceTime": business,
            "stale": False,
            "freshnessPolicy": policy,
            "report": {
                "targetDate": day,
                "cutoffLocal": "合成证据观察截止（非行情日期）",
                "dataStatus": "partial",
                "publicationGate": "passed",
                "reviewStatus": "not_reviewed",
                "sha256": report_sha,
                "conclusion": [
                    {"kind": "bullet", "text": "合成夹具：当前标的质量部分可用，非投资结论", "refs": [], "urls": []}
                ],
                "risks": ["合成夹具：存在历史缺口；不代表真实生产状态"],
                "blocks": [{"heading": "合成报告正文", "text": "只读示例。<script>不执行，只作纯文本</script>"}],
            },
        },
        "progress": {
            "exportedAt": stamp,
            "sourceTime": business,
            "stale": False,
            "activeContract": "synthetic-contract-v1",
            "coreMarket": {
                "latestValidDate": day,
                "status": "pass",
                "fullSnapshot": False,
                "quality": {
                    "scope": "csi_members",
                    "targetDate": day,
                    "contract": "synthetic-contract-v1",
                    "eligible": 30,
                    "valid": 28,
                    "invalid": 2,
                    "priceStatus": "partial",
                },
            },
            "activeRunDecision": {"verification": {"status": "pass"}},
            "health": {
                "status": "critical",
                "issues": [
                    {
                        "code": "synthetic_historical_gap",
                        "dates": [(now.date() - timedelta(days=1)).isoformat()],
                        "severity": "critical",
                    }
                ],
            },
        },
        "delivery": {
            "exportedAt": stamp,
            "sourceTime": business,
            "stale": False,
            "freshnessPolicy": policy,
            "layers": {
                "seal": {"status": "pass", "sourceTime": business, "evidence": {}, "limitations": ["合成封存证据"]},
                "relay": {"status": "pass", "sourceTime": business, "evidence": {}, "limitations": ["合成中继证据"]},
                "telegram": {"status": "unknown", "evidence": {}, "limitations": ["合成夹具无独立投递时间"]},
            },
        },
        "projects": {
            "exportedAt": stamp,
            "sourceTime": stamp,
            "stale": False,
            "services": [
                {
                    "unit": "synthetic-nng8-readonly.service",
                    "health": "pass",
                    "activeState": "active",
                    "subState": "exited",
                    "lastStart": business,
                    "lastExit": 0,
                    "nextElapse": (now + timedelta(hours=4)).isoformat(),
                }
            ],
        },
        "ledger": {
            "status": "insufficientProspective",
            "matured_forecast_count": 210,
            "observed_forecast_count": 180,
            "pending_review_count": 180,
            "eligible_forecast_count": 0,
        },
        "phase2": {
            "runtime_mode": "FROZEN",
            "status": "insufficient",
            "stats": {"nominal_forecast_count": 40, "pending_review_n": 35, "formal_n": 0},
        },
    }
    return {
        "schema": "nng8.readonly-bundle.v1",
        "captured_at": stamp,
        "documents": {name: entry(payload) for name, payload in docs.items()},
        "runtime_modes": {name: entry({"mode": "FROZEN", "observed_at": stamp}) for name in ("ledger", "phase2")},
    }


def make_all_pass_bundle(now=None):
    """Counterfactual synthetic all-pass source for fail-closed regression probes."""
    bundle = make_bundle(now)
    docs = {name: value["payload"] for name, value in bundle["documents"].items()}
    docs["today"]["report"]["dataStatus"] = "pass"
    docs["progress"]["coreMarket"]["fullSnapshot"] = True
    docs["progress"]["coreMarket"]["quality"]["priceStatus"] = "pass"
    docs["progress"]["health"] = {"status": "pass", "issues": []}
    docs["delivery"]["layers"]["telegram"].update(status="pass", sourceTime=docs["delivery"]["sourceTime"])
    docs["ledger"].update(status="pass", pending_review_count=0, eligible_forecast_count=180)
    docs["phase2"]["status"] = "pass"
    for name in docs:
        rehash(bundle, name)
    return bundle
