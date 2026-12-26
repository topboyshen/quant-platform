"""Post-commit dispatch of new Telegram incidents. No queue sweep or replay."""

from __future__ import annotations

import logging
import os

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from qp.models.notify import Outbox
from qp.models.ops import Alert, HealthCheck
from qp.notify.egress_backup import send_backup

_LOG = logging.getLogger(__name__)
_HEALTH = {
    "telegram.egress": {
        "warning": "Telegram 代理入口连续两轮探测失败。",
        "critical": "Telegram 代理入口持续不可用，已达 5 分钟。",
        "recovered": "Telegram 代理入口已连续两轮探测成功。",
    },
    "telegram.egress.watchdog": {
        "critical": "Telegram 探针最近 5 分钟缺少有效采样。",
        "recovered": "Telegram 探针已恢复采样，请查看运维页确认出口状态。",
    },
}


def _deliver(
    engine: Engine, model: type[HealthCheck] | type[Alert], row_id: int, event: str, ref: str, text: str
) -> None:
    # The claim is already committed. A crash, lost acknowledgement or failed
    # result write leaves "unknown"; future invocations claim only "pending".
    try:
        result = send_backup(event, ref, text)
        if result not in {"sent", "local_only", "failed"}:
            return
        with Session(engine) as s, s.begin():
            row = s.get(model, row_id, with_for_update=True)
            if isinstance(row, (HealthCheck, Alert)) and row.detail.get("backup_delivery") == "unknown":
                row.detail = {**row.detail, "backup_delivery": result}
    except Exception:
        _LOG.error("telegram_egress_backup delivery_unknown ref=%s", ref)


def dispatch_health(engine: Engine, run_id: int) -> None:
    """Claim only incident transitions from the just-committed job run."""
    if os.getenv("QP_TELEGRAM_EGRESS_ENABLED") != "1":
        return
    claims = []
    try:
        with Session(engine) as s, s.begin():
            rows = s.scalars(
                select(HealthCheck)
                .where(
                    HealthCheck.job_run_id == run_id,
                    HealthCheck.check.in_(tuple(_HEALTH)),
                    HealthCheck.detail["backup_delivery"].astext == "pending",
                )
                .with_for_update(skip_locked=True)
            )
            for row in rows:
                event = row.detail.get("event")
                if not isinstance(event, str) or event not in _HEALTH[row.check]:
                    continue
                row.detail = {**row.detail, "backup_delivery": "unknown"}
                claims.append((row.id, event, _HEALTH[row.check][event]))
    except Exception:
        _LOG.error("telegram_egress_backup health_claim_failed")
        return
    for row_id, event, text in claims:
        _deliver(engine, HealthCheck, row_id, event, f"health:{row_id}", text)


def dispatch_failure(engine: Engine, outbox_id: int) -> None:
    """Claim only the alert marked by this new terminal live Telegram failure."""
    if os.getenv("QP_TELEGRAM_EGRESS_ENABLED") != "1":
        return
    try:
        with Session(engine) as s, s.begin():
            failed_id = s.scalar(
                select(Outbox.id)
                .where(
                    Outbox.id == outbox_id,
                    Outbox.channel == "telegram",
                    Outbox.mode == "live",
                    Outbox.status == "failed",
                )
                .with_for_update(skip_locked=True)
            )
            if failed_id is None:
                return
            alert = s.scalar(
                select(Alert)
                .where(Alert.key == f"notify:outbox:{failed_id}", Alert.state == "firing")
                .order_by(Alert.id.desc())
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if alert is None or alert.detail.get("backup_delivery") != "pending":
                return
            alert_id = alert.id
            text = (
                "Telegram 通知回执不明，请核实投递状态，请勿自动重发。"
                if alert.detail.get("error") == "delivery_unknown"
                else "Telegram 通知投递失败，请查看运维页核查。"
            )
            alert.detail = {**alert.detail, "backup_delivery": "unknown"}
    except Exception:
        _LOG.error("telegram_egress_backup failure_claim_failed")
        return
    _deliver(engine, Alert, alert_id, "critical", f"outbox:{failed_id}", text)
