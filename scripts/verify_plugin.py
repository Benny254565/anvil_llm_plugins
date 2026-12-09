#!/usr/bin/env python3
"""Verify an Anvil-LLM plugin signature.

Usage:
    python scripts/verify_plugin.py ollama_api_free.zip
    python scripts/verify_plugin.py path/to/data/plugins/ollama_api      # an installed folder

Checks plugin.sig against Anvil's trusted public keys: the signature is valid, every
signed file is present with the same hash, there are no extra files (ignoring
__pycache__/ and *.pyc), and id / tier / version match plugin.json.
Exit code 0 = PASS, 1 = FAIL, 2 = could not read the input.
"""

from __future__ import annotations

import argparse
import json
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    import plugin_sig
except ImportError:
    print("ERROR: the 'cryptography' package is required. Run: pip install cryptography", file=sys.stderr)
    sys.exit(2)


def verify_path(target: Path) -> plugin_sig.VerifyResult:
    if target.is_dir():
        return plugin_sig.verify_folder(target)
    with zipfile.ZipFile(target) as zf:
        tops = {n.replace("\\", "/").split("/", 1)[0] for n in zf.namelist() if n.strip("/")}
        tops.discard("__MACOSX")
    if len(tops) != 1:
        return plugin_sig.VerifyResult(False, [f"zip must have exactly one top-level folder, found: {sorted(tops)}"])
    return plugin_sig.verify_zip(target, next(iter(tops)))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify an Anvil-LLM plugin signature.")
    parser.add_argument("target", help="plugin zip or plugin folder")
    args = parser.parse_args(argv)
    target = Path(args.target)
    if not target.exists():
        print(f"ERROR: not found: {target}", file=sys.stderr)
        return 2
    try:
        result = verify_path(target)
    except (zipfile.BadZipFile, OSError) as exc:
        print(f"ERROR: cannot read {target}: {type(exc).__name__}", file=sys.stderr)
        return 2
    if result.ok:
        print(f"PASS: {target.name} is signed by a trusted key ({result.signer_short}...) and unmodified.")
        return 0
    print(f"FAIL: {target.name}")
    for reason in result.reasons:
        print(f"  - {reason}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
