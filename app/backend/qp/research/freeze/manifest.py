"""Manifest hashing and canonical JSON helpers."""

from __future__ import annotations

import hashlib
import json
from typing import Any


def canonical_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def content_hash(manifest: dict[str, Any]) -> str:
    """Hash the scientific content of a freeze manifest.

    Creation timestamps, source paths and source file byte hashes are recorded
    in the manifest but excluded from the content hash so identical frozen
    tables and policies receive the same content version.
    """

    payload = {
        "format": manifest["format"],
        "schema_version": manifest["schema_version"],
        "parameters": manifest["parameters"],
        "price_basis": manifest["price_basis"],
        "visibility_policy": manifest["visibility_policy"],
        "field_definitions": manifest["field_definitions"],
        "tables": {
            name: {
                "sha256": info["sha256"],
                "bytes": info["bytes"],
                "rows": info["rows"],
                "primary_key": info["primary_key"],
            }
            for name, info in sorted(manifest["tables"].items())
        },
        "checks": {"warnings": manifest["checks"]["warnings"]},
    }
    return sha256_bytes(canonical_json(payload).encode("utf-8"))
