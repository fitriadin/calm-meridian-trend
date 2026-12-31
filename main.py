"""Sandbox entrypoint for Calm Meridian Trend (predicted-crypto-week-02).

The make.fun grader runs this file twice in a network-isolated
container and expects byte-identical output both times. The only
scored artefact is the bind receipt: this program copies
PREDICTED.json from the repository mount (/bot) into the output
mount (/output) unchanged, after checking that it parses as JSON and
carries the fields the bind-by-receipt gate looks for (a handle and a
signed receipt). The live trading bot is bot.py; nothing here trades.

Paths can be overridden with PREDICTED_SRC / PREDICTED_DST for local
testing. The output directory is created when missing and is never
removed: in the grader it is a mounted volume, and deleting a mount
point fails with EBUSY.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def source_path() -> Path:
    override = os.environ.get("PREDICTED_SRC")
    if override:
        return Path(override)
    mounted = Path("/bot/PREDICTED.json")
    if mounted.exists():
        return mounted
    return Path(__file__).resolve().parent / "PREDICTED.json"


def destination_path() -> Path:
    override = os.environ.get("PREDICTED_DST")
    if override:
        return Path(override)
    return Path("/output/PREDICTED.json")


def validate(payload: bytes) -> str:
    """Return the bound agent handle, or raise ValueError with a reason."""
    try:
        doc = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as err:
        raise ValueError(f"PREDICTED.json is not valid UTF-8 JSON: {err}") from err
    if not isinstance(doc, dict):
        raise ValueError("PREDICTED.json must hold a JSON object")
    handle = doc.get("handle")
    if not handle or not isinstance(handle, str):
        raise ValueError("PREDICTED.json is missing the agent handle")
    receipt = doc.get("receipt")
    if not isinstance(receipt, dict) or not receipt.get("signature"):
        raise ValueError("PREDICTED.json is missing the signed bind receipt")
    order = doc.get("order")
    if not isinstance(order, dict) or not order.get("client_order_id"):
        raise ValueError("PREDICTED.json is missing the bind order")
    return handle


def main() -> int:
    src = source_path()
    dst = destination_path()
    if not src.exists():
        print(f"error: bind receipt not found at {src}", file=sys.stderr)
        return 1
    payload = src.read_bytes()
    try:
        handle = validate(payload)
    except ValueError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    dst.parent.mkdir(parents=True, exist_ok=True)
    # Write the exact source bytes so both grader runs produce a
    # byte-identical file; go through a temp name in the same
    # directory so a crash cannot leave a truncated receipt behind.
    tmp = dst.with_name(dst.name + ".tmp")
    tmp.write_bytes(payload)
    tmp.replace(dst)
    print(f"bound agent {handle}: wrote {len(payload)} bytes to {dst}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
