"""Canonical JSON and SHA-256 helpers shared by every evidence type."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def canonical_json(value: Any) -> str:
    """Stable JSON: sorted keys, no whitespace, UTF-8 kept as is."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def file_digest(path: Path) -> str:
    return sha256_hex(path.read_bytes())


def action_digest(tool: str, arguments: dict[str, Any]) -> str:
    """Digest of what an agent is about to do: the tool and its exact arguments.

    An approval is bound to this digest, so approving "refund $18" cannot cover
    an executed "refund $180".
    """
    return sha256_hex(canonical_json({"tool": tool, "arguments": arguments}))
