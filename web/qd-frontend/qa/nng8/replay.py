"""Offline exercise of the archived reader, DTO projection and actual local writer."""

import hashlib
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

# -I -S excludes the checkout's other Python packages and the user's site.
sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "ops/opt/quant-nng8-sync-writer"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.services.nng8_context import project_dto
from app.services.workbench_context import WorkbenchContextError
from dashboard import nng8_readonly as reader
from nng8_fixtures import canonical, make_all_pass_bundle, make_bundle, rehash
from sync.common import MAX_BUNDLE, MAX_STDERR, Deadline, SyncError, atomic_write
from sync.writer import receive, run_once


def synthetic_source():
    """A reproducible legacy input with distinct paragraphs and no v2 metadata."""
    bundle = make_bundle(datetime(2024, 1, 9, 8, tzinfo=UTC))
    docs = {name: item["payload"] for name, item in bundle["documents"].items()}
    report = docs["today"]["report"]
    blocks = report["blocks"]
    for index in range(2, 108):
        blocks.append({"heading": f"合成样本 {index}", "text": f"第 {index} 段\n只读回放 🧪 #{index:03d}"})
    report["sha256"] = hashlib.sha256(canonical(blocks).encode()).hexdigest()
    docs["progress"]["coreMarket"]["quality"].update(
        scope="sealed_core_qlib_summary", eligible=5575, valid=5562, invalid=13
    )
    docs["ledger"]["status"] = "INSUFFICIENT_PROSPECTIVE_SAMPLES"
    docs["phase2"]["status"] = "unknown"
    for name in ("today", "progress", "ledger", "phase2"):
        rehash(bundle, name)
    return canonical(bundle).encode()


def project(raw, directory):
    source = directory / "source.json"
    source.write_bytes(raw)
    _, bundle, checksum = reader.read_bundle_snapshot(source)
    dto, status = reader.normalize_bundle(bundle, datetime.fromisoformat(bundle["captured_at"]))
    blocks = bundle["documents"]["today"]["payload"]["report"]["blocks"]
    return {
        "dto": project_dto(dto),
        "status": status,
        "source_text_sha256s": [hashlib.sha256(block["text"].encode()).hexdigest() for block in blocks],
        "source_block_count": len(blocks),
        "bundle_sha256": checksum,
    }


def admission():
    now = datetime(2024, 1, 9, 8, tzinfo=UTC)
    rows = {}
    for mode in ("all-pass", "unknown", "stale", "missing", "verified", "tampered"):
        bundle = make_all_pass_bundle(now)
        today = bundle["documents"]["today"]["payload"]
        report = today["report"]
        if mode == "unknown":
            report["dataStatus"] = "unknown"
        elif mode == "stale":
            today["stale"] = True
        elif mode == "missing":
            del bundle["documents"]["progress"]
        elif mode in ("verified", "tampered"):
            report.update(
                contentContract="nng8.report-text.v2",
                sourceReportSha256=report["sha256"],
                contentSha256=reader.digest(report["blocks"]),
                bodyComplete=True,
                truncationReasons=[],
                bodyBlockCount=len(report["blocks"]),
            )
            if mode == "tampered":
                report["blocks"][0]["text"] += "内容变更"
        # Keep the document valid even when the report fingerprint is stale.
        rehash(bundle, "today")
        dto, code = reader.normalize_bundle(bundle, now)
        rows[mode] = [project_dto(dto) if mode in ("verified", "tampered") else dto, code]
        if mode == "verified":
            # The backend must independently verify the reader's result.
            dto["reports"][0]["blocks"][0]["text"] += "读取后变更"
            try:
                project_dto(dto)
            except WorkbenchContextError as exc:
                rows["changed_after_read"] = [exc.code, exc.http_status]
            else:
                raise AssertionError("projector accepted changed report content")
    return rows


def transport():
    """Use a local child to exercise the real bounded pipes without SSH."""
    cases = {
        "limit": (MAX_BUNDLE, MAX_STDERR, 0),
        "stdout_over": (MAX_BUNDLE + 1, 0, 0),
        "stderr_over": (0, MAX_STDERR + 1, 0),
        "failed": (32, 32, 1),
    }
    rows = {}
    for name, (stdout, stderr, exit_code) in cases.items():
        program = (
            f"import sys; sys.stderr.buffer.write(b'e' * {stderr}); "
            f"sys.stdout.buffer.write(b'x' * {stdout}); sys.exit({exit_code})"
        )
        try:
            raw = receive([sys.executable, "-IBS", "-c", program], Deadline(5))
        except SyncError as exc:
            rows[name] = exc.code
        else:
            rows[name] = "exact" if raw == b"x" * stdout else "corrupt"
    return rows


def sync_chain(raw, directory):
    staging, control = directory / "staging", directory / "control"
    staging.mkdir(mode=0o700)
    control.mkdir(mode=0o700)
    current, health = staging / "current.json", staging / "sync_health.json"
    rows = {}

    def read():
        return project_dto(reader.load_configured_bundle()[0])

    def during_running(deadline):
        rows["running"] = read()
        return raw

    def fail_transport(deadline):
        raise SyncError("transport_failed")

    def fail_receipt(directory, name, content, deadline, **kwargs):
        if name == "receipt.json":
            raise OSError("synthetic receipt interruption")
        return atomic_write(directory, name, content, deadline, **kwargs)

    with patch.dict(os.environ, NNG8_BUNDLE_FILE=str(current), NNG8_SYNC_HEALTH_FILE=str(health)):
        run_once(staging, control, lambda deadline: raw)
        rows["success"] = read()
        run_once(staging, control, during_running)
        run_once(staging, control, fail_transport)
        rows["failed"] = read()
        with patch("sync.writer.atomic_write", side_effect=fail_receipt):
            run_once(staging, control, lambda deadline: raw)
        rows["receipt_failed"] = read()
        inconsistent = json.loads(health.read_bytes())
        inconsistent["bundle_sha256"] = "0" * 64
        health.write_text(canonical(inconsistent), encoding="utf-8")
        rows["mismatched"] = read()
        if current.read_bytes() != raw:
            raise ValueError("writer changed the source bytes")
    return {"rows": rows, "source_sha256": hashlib.sha256(raw).hexdigest()}


def main(mode):
    if mode == "synthetic":
        sys.stdout.buffer.write(synthetic_source())
        return
    if mode == "capture":
        # The same bounded, symlink-rejecting reader as the integration.
        raw, _, _ = reader.read_bundle_snapshot(sys.stdin.buffer.read().decode())
        sys.stdout.buffer.write(raw)
        return
    if mode == "admission":
        result = admission()
    elif mode == "transport":
        result = transport()
    else:
        with TemporaryDirectory(prefix="nng8-replay-") as tmp:
            raw = sys.stdin.buffer.read(reader.MAX_BYTES + 1)
            result = {"project": project, "sync": sync_chain}[mode](raw, Path(tmp).resolve())
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False, allow_nan=False).encode())


if __name__ == "__main__":
    main(sys.argv[1])
