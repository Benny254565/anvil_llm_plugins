#!/usr/bin/env python3
"""Sign an Anvil-LLM plugin zip with the Anvil Ed25519 licence key.

Usage (Windows or Linux):
    python scripts/sign_plugin.py ollama_api_free.zip --key PATH_TO/anvil_licence_private.pem
    python scripts/sign_plugin.py ollama_api_free.zip            # asks for the key path

The key is a PKCS8 PEM Ed25519 private key without a password. It is only read from
the path you give; it is never copied, printed or stored. Run this on your own PC,
not on a shared or AI-controlled machine.

Writes <id>/plugin.sig into the zip (replacing an old one) and prints a summary.
Requires: pip install cryptography
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    import plugin_sig
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
except ImportError:
    print("ERROR: the 'cryptography' package is required. Run: pip install cryptography", file=sys.stderr)
    sys.exit(2)

import build_index  # reuse its zip/manifest validation


def load_private_key(path: Path) -> Ed25519PrivateKey:
    """Load an unencrypted PKCS8 PEM Ed25519 key. Never echoes key material or library messages."""
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise SystemExit(f"ERROR: cannot read key file: {path} ({type(exc).__name__})")
    try:
        key = serialization.load_pem_private_key(data, password=None)
    except TypeError:
        raise SystemExit("ERROR: this key file is password-protected; an unencrypted PKCS8 PEM key is expected.")
    except Exception as exc:  # noqa: BLE001 - deliberately generic, never include key text
        raise SystemExit(f"ERROR: could not parse the key file as a PEM private key ({type(exc).__name__}).")
    finally:
        del data
    if not isinstance(key, Ed25519PrivateKey):
        raise SystemExit("ERROR: the key is not an Ed25519 private key.")
    return key


def rewrite_zip_with_sig(zip_path: Path, plugin_id: str, sig_bytes: bytes) -> None:
    """Replace <id>/plugin.sig in the zip. Writes a temp file next to it, then swaps it in."""
    sig_name = f"{plugin_id}/{plugin_sig.SIG_NAME}"
    fd, tmp_name = tempfile.mkstemp(prefix=zip_path.name + ".", suffix=".tmp", dir=str(zip_path.parent))
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        with zipfile.ZipFile(zip_path) as zin, zipfile.ZipFile(tmp, "w") as zout:
            newest = (1980, 1, 1, 0, 0, 0)
            for info in zin.infolist():
                if info.filename.replace("\\", "/") == sig_name:
                    continue
                newest = max(newest, info.date_time)
                zout.writestr(info, zin.read(info), compress_type=info.compress_type)
            sig_info = zipfile.ZipInfo(sig_name, date_time=newest)
            sig_info.compress_type = zipfile.ZIP_DEFLATED
            sig_info.external_attr = 0o644 << 16
            zout.writestr(sig_info, sig_bytes)
        os.replace(tmp, zip_path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def sign_zip(zip_path: Path, private_key: Ed25519PrivateKey, strict: bool = False) -> dict:
    """Validate, sign and rewrite the zip. Returns a summary dict. Raises SystemExit on problems."""
    try:
        folder, manifest, names = build_index.read_manifest(zip_path)
        entry = build_index.validate(zip_path, folder, manifest, names)
    except build_index.PluginError as exc:
        raise SystemExit(f"ERROR: {zip_path.name} is not a valid plugin zip:\n  - " + "\n  - ".join(str(exc).split("; ")))

    collected = plugin_sig.collect_zip(zip_path, entry["id"])
    if collected.problems:
        raise SystemExit("ERROR: problems in the zip:\n  - " + "\n  - ".join(collected.problems))
    if collected.junk:
        raise SystemExit(
            "ERROR: the zip contains junk files that must not be shipped:\n  - "
            + "\n  - ".join(sorted(collected.junk))
            + "\nRebuild the zip without __pycache__/, *.pyc and .pytest_cache/, then sign again."
        )

    pub_hex = plugin_sig.public_key_hex(private_key.public_key())
    trusted = pub_hex in [k.lower() for k in plugin_sig.TRUSTED_PUBLIC_KEYS_HEX]
    if not trusted:
        print("!" * 70, file=sys.stderr)
        print(f"WARNING: this key ({pub_hex[:16]}...) isn't trusted by Anvil.", file=sys.stderr)
        print("Anvil will reject this plugin. Use the Anvil licence signing key.", file=sys.stderr)
        print("!" * 70, file=sys.stderr)
        if strict:
            raise SystemExit("ERROR: --strict: refusing to sign with an untrusted key. Nothing was changed.")

    sig_manifest = plugin_sig.build_manifest(entry["id"], entry["version"], entry["tier"], collected.files)
    doc = plugin_sig.make_sig_doc(sig_manifest, private_key)
    rewrite_zip_with_sig(zip_path, entry["id"], plugin_sig.dump_sig_doc(doc))

    # Sanity check what was written (trust only the signer's own key so this tests the zip, not the trust list).
    check = plugin_sig.verify_zip(zip_path, entry["id"], trusted_keys=[pub_hex])
    if not check.ok:
        raise SystemExit("ERROR: the signed zip failed its own verification:\n  - " + "\n  - ".join(check.reasons))

    return {
        "id": entry["id"],
        "version": entry["version"],
        "tier": entry["tier"],
        "files_signed": len(collected.files),
        "sha256": plugin_sig.sha256_bytes(zip_path.read_bytes()),
        "signer": pub_hex[:16],
        "trusted": trusted,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sign an Anvil-LLM plugin zip.")
    parser.add_argument("zip", help="plugin zip, named <id>_<tier>.zip")
    parser.add_argument("--key", help="path to anvil_licence_private.pem (PKCS8 PEM, Ed25519, no password)")
    parser.add_argument("--strict", action="store_true", help="refuse to sign if the key isn't trusted by Anvil")
    args = parser.parse_args(argv)

    zip_path = Path(args.zip)
    if not zip_path.is_file():
        print(f"ERROR: zip not found: {zip_path}", file=sys.stderr)
        return 2

    key_arg = args.key
    if not key_arg:
        if not sys.stdin.isatty():
            print("ERROR: --key PATH is required when not running interactively.", file=sys.stderr)
            return 2
        key_arg = input("Path to anvil_licence_private.pem: ").strip().strip('"').strip("'")
    if not key_arg:
        print("ERROR: no key path given.", file=sys.stderr)
        return 2

    try:
        key = load_private_key(Path(key_arg).expanduser())
        s = sign_zip(zip_path, key, strict=args.strict)
    except SystemExit as exc:
        print(exc.code if isinstance(exc.code, str) else f"exit {exc.code}", file=sys.stderr)
        return 2 if isinstance(exc.code, str) or exc.code is None else int(exc.code)
    finally:
        key = None  # drop the reference as soon as possible

    print(f"Signed {zip_path.name}")
    print(f"  id:            {s['id']}")
    print(f"  version:       {s['version']}")
    print(f"  tier:          {s['tier']}")
    print(f"  files signed:  {s['files_signed']}")
    print(f"  signer:        {s['signer']}... ({'trusted by Anvil' if s['trusted'] else 'NOT trusted by Anvil'})")
    print(f"  new zip sha256: {s['sha256']}")
    print("Next: python scripts/build_index.py  (then commit the zip and index.json, and push)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
