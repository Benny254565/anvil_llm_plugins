#!/usr/bin/env python3
"""Build index.json, the plugin catalogue for Anvil-LLM's plugin browser.

Scans *.zip in the repo root (and in plugins/, if that folder exists), reads
<id>/plugin.json from each zip, checks the manifest, and writes index.json.

Zip naming: each zip must be named <id>_<tier>.zip (e.g. ollama_api_free.zip),
where tier is "free" or "pro" from plugin.json. The top-level folder inside
the zip is still <id>/.

Standard library only, Python 3.10+.

Usage:
    python scripts/build_index.py          # write/refresh index.json
    python scripts/build_index.py --check  # exit 1 if index.json is out of date
    python scripts/build_index.py --branch beta
                                           # download_url points at the beta branch
                                           # (default: main)

The "generated" timestamp is only bumped when the plugin data changes, so
repeated runs (for example in GitHub Actions) do not create empty commits.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import plugin_sig  # signature checks; needs the "cryptography" package
except ImportError as _exc:  # reported clearly in main()
    plugin_sig = None
    _PLUGIN_SIG_ERROR = _exc

REPO = "Benny254565/anvil_llm_plugins"
DEFAULT_BRANCH = "main"
BRANCH = DEFAULT_BRANCH  # branch used in download_url; changed by --branch
SCHEMA = 1
BRANCH_RE = re.compile(r"^[A-Za-z0-9._/-]+$")


def raw_base() -> str:
    return f"https://raw.githubusercontent.com/{REPO}/{BRANCH}"

REPO_ROOT = Path(__file__).resolve().parent.parent
INDEX_PATH = REPO_ROOT / "index.json"
SCAN_DIRS = ("", "plugins")  # "" = repo root

ID_RE = re.compile(r"^[a-z0-9_]{3,32}$")
SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-((?:0|[1-9]\d*|\d*[a-zA-Z-][0-9A-Za-z-]*)"
    r"(?:\.(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9A-Za-z-]*))*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)
ANVIL_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")
IGNORED_TOP_LEVEL = {"__MACOSX"}


class PluginError(Exception):
    """A zip or manifest is invalid."""


def find_zips() -> list[Path]:
    zips: list[Path] = []
    for sub in SCAN_DIRS:
        folder = REPO_ROOT / sub if sub else REPO_ROOT
        if folder.is_dir():
            zips.extend(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".zip")
    return sorted(zips, key=lambda p: p.relative_to(REPO_ROOT).as_posix())


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def top_level_names(names: list[str]) -> set[str]:
    tops = set()
    for name in names:
        first = PurePosixPath(name.replace("\\", "/")).parts
        if first and first[0] not in IGNORED_TOP_LEVEL:
            tops.add(first[0])
    return tops


def read_manifest(zip_path: Path) -> tuple[str, dict, set[str]]:
    """Return (top-level folder name, manifest dict, set of all member names)."""
    try:
        with zipfile.ZipFile(zip_path) as zf:
            bad = zf.testzip()
            if bad is not None:
                raise PluginError(f"corrupt zip member: {bad}")
            names = {n.replace("\\", "/") for n in zf.namelist()}
            tops = top_level_names(sorted(names))
            if len(tops) != 1:
                raise PluginError(
                    "zip must contain exactly one top-level folder (the plugin folder); "
                    f"found: {', '.join(sorted(tops)) or 'nothing'}"
                )
            folder = next(iter(tops))
            manifest_name = f"{folder}/plugin.json"
            if manifest_name not in names:
                raise PluginError(
                    f"no {manifest_name} in zip (the top level must be the plugin folder, "
                    "not data/plugins/ or loose files)"
                )
            try:
                manifest = json.loads(zf.read(manifest_name).decode("utf-8-sig"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise PluginError(f"{manifest_name} is not valid JSON: {exc}") from exc
    except zipfile.BadZipFile as exc:
        raise PluginError(f"not a valid zip file: {exc}") from exc
    if not isinstance(manifest, dict):
        raise PluginError("plugin.json must be a JSON object")
    return folder, manifest, names


def _require_str(manifest: dict, key: str, errors: list[str]) -> str | None:
    value = manifest.get(key)
    if not isinstance(value, str) or not value.strip():
        errors.append(f'"{key}" is required and must be a non-empty string')
        return None
    return value


def _str_list(manifest: dict, key: str, errors: list[str], required: bool) -> list[str]:
    if key not in manifest:
        if required:
            errors.append(f'"{key}" is required and must be a list')
        return []
    value = manifest[key]
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        errors.append(f'"{key}" must be a list of strings')
        return []
    return list(value)


def validate(zip_path: Path, folder: str, manifest: dict, names: set[str]) -> dict:
    errors: list[str] = []
    try:
        rel = zip_path.resolve().relative_to(REPO_ROOT).as_posix()
    except ValueError:  # zip outside the repo (e.g. checking a copy)
        rel = zip_path.name
    stem = zip_path.stem

    plugin_id = _require_str(manifest, "id", errors)
    if plugin_id is not None:
        if not ID_RE.match(plugin_id):
            errors.append(f'"id" "{plugin_id}" must be 3-32 chars of a-z, 0-9, _')
        if plugin_id != folder:
            errors.append(f'"id" "{plugin_id}" does not match the top-level folder "{folder}/"')

    name = _require_str(manifest, "name", errors)
    description = _require_str(manifest, "description", errors)

    version = _require_str(manifest, "version", errors)
    if version is not None and not SEMVER_RE.match(version):
        errors.append(f'"version" "{version}" is not semver (MAJOR.MINOR.PATCH)')

    tier = _require_str(manifest, "tier", errors)
    if tier is not None and tier not in ("free", "pro"):
        errors.append(f'"tier" "{tier}" must be "free" or "pro"')

    # Zip file name must be <id>_<tier>.zip; the folder inside stays <id>/.
    if plugin_id is not None and tier in ("free", "pro"):
        expected = f"{plugin_id}_{tier}"
        if stem != expected:
            errors.append(f'expected name {expected}.zip (id={plugin_id}, tier={tier}), found "{zip_path.name}"')

    anvil_min = _require_str(manifest, "anvil_min", errors)
    if anvil_min is not None and not ANVIL_VERSION_RE.match(anvil_min):
        errors.append(f'"anvil_min" "{anvil_min}" is not a version like 1.6.0')

    anvil_max = manifest.get("anvil_max")
    if anvil_max is not None and (not isinstance(anvil_max, str) or not ANVIL_VERSION_RE.match(anvil_max)):
        errors.append(f'"anvil_max" "{anvil_max}" is not a version like 1.6.0')

    entry = _require_str(manifest, "entry", errors)
    if entry is not None and f"{folder}/{entry}" not in names:
        errors.append(f'"entry" file "{entry}" is not in the zip ({folder}/{entry})')

    permissions = _str_list(manifest, "permissions", errors, required=True)
    requires = _str_list(manifest, "requires", errors, required=False)

    settings = manifest.get("settings", [])
    if not isinstance(settings, list):
        errors.append('"settings" must be a list')
        settings = []

    author = manifest.get("author", "")
    if author is None:
        author = ""
    if not isinstance(author, str):
        errors.append('"author" must be a string')
        author = ""

    ui = manifest.get("ui") or {}
    has_ui = False
    if isinstance(ui, dict):
        has_ui = any(isinstance(ui.get(k), str) and ui.get(k).strip() for k in ("settings_tab", "page"))
    if any(n.startswith(f"{folder}/ui/") and not n.endswith("/") for n in names):
        has_ui = True

    if errors:
        raise PluginError("; ".join(errors))

    entry_out: dict = {
        "id": plugin_id,
        "name": name,
        "version": version,
        "description": description,
        "author": author,
        "tier": tier,
        "anvil_min": anvil_min,
    }
    if anvil_max is not None:
        entry_out["anvil_max"] = anvil_max
    entry_out.update(
        {
            "permissions": permissions,
            "requires": requires,
            "settings_count": len(settings),
            "has_ui": has_ui,
            "file": rel,
            "download_url": f"{raw_base()}/{rel}",
            "sha256": sha256_of(zip_path),
            "size_bytes": zip_path.stat().st_size,
        }
    )
    return entry_out


def check_signature(zip_path: Path, entry: dict) -> tuple[bool, str | None]:
    """Policy: pro zips must be validly signed; free zips may be unsigned, but a present
    plugin.sig must be valid. Returns (signed, signer-first-16-hex)."""
    result = plugin_sig.verify_zip(zip_path, entry["id"])
    if not result.has_sig:
        if entry["tier"] == "pro":
            raise PluginError(f"{zip_path.name}: pro plugins must be signed (no plugin.sig found).")
        return False, None
    if not result.ok:
        raise PluginError(f"{zip_path.name}: plugin.sig is invalid: " + "; ".join(result.reasons))
    return True, result.signer_short


def collect_plugins() -> list[dict]:
    plugins: list[dict] = []
    problems: list[str] = []
    seen: dict[str, str] = {}
    for zip_path in find_zips():
        rel = zip_path.relative_to(REPO_ROOT).as_posix()
        try:
            folder, manifest, names = read_manifest(zip_path)
            entry = validate(zip_path, folder, manifest, names)
            entry["signed"], entry["signer"] = check_signature(zip_path, entry)
        except PluginError as exc:
            problems.append(f"{rel}: {exc}")
            continue
        if entry["id"] in seen:
            problems.append(f"{rel}: duplicate plugin id \"{entry['id']}\" (also in {seen[entry['id']]})")
            continue
        seen[entry["id"]] = rel
        plugins.append(entry)
    if problems:
        raise PluginError("\n".join(problems))
    plugins.sort(key=lambda p: p["id"])
    return plugins


def load_existing() -> dict | None:
    if not INDEX_PATH.is_file():
        return None
    try:
        data = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def now_utc() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def render(index: dict) -> str:
    return json.dumps(index, indent=2, ensure_ascii=False) + "\n"


def build() -> tuple[str, bool]:
    """Return (rendered index.json, whether plugin data differs from the existing file)."""
    plugins = collect_plugins()
    existing = load_existing()
    unchanged = (
        existing is not None
        and existing.get("schema") == SCHEMA
        and existing.get("repo") == REPO
        and existing.get("plugins") == plugins
        and isinstance(existing.get("generated"), str)
    )
    generated = existing["generated"] if unchanged else now_utc()
    index = {"schema": SCHEMA, "generated": generated, "repo": REPO, "plugins": plugins}
    text = render(index)
    current = INDEX_PATH.read_text(encoding="utf-8") if INDEX_PATH.is_file() else None
    return text, current != text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build index.json for the Anvil-LLM plugin repo.")
    parser.add_argument("--check", action="store_true", help="do not write; exit 1 if index.json is out of date")
    parser.add_argument(
        "--branch",
        default=None,
        help="branch the download_url values point at (default: main)",
    )
    args = parser.parse_args(argv)

    global BRANCH
    branch = args.branch or DEFAULT_BRANCH
    if not BRANCH_RE.match(branch):
        print(f"ERROR: invalid branch name: {branch!r}", file=sys.stderr)
        return 2
    BRANCH = branch

    if plugin_sig is None:
        print(f"ERROR: {_PLUGIN_SIG_ERROR}. Run: pip install -r scripts/requirements.txt", file=sys.stderr)
        return 2

    try:
        text, changed = build()
    except PluginError as exc:
        print("ERROR: invalid plugin zip(s):", file=sys.stderr)
        for line in str(exc).splitlines():
            print(f"  - {line}", file=sys.stderr)
        return 2

    count = len(json.loads(text)["plugins"])
    if args.check:
        if changed:
            print("index.json is out of date. Run: python scripts/build_index.py", file=sys.stderr)
            return 1
        print(f"index.json is up to date ({count} plugin(s)).")
        return 0

    if changed:
        INDEX_PATH.write_text(text, encoding="utf-8", newline="\n")
        print(f"Wrote index.json ({count} plugin(s)).")
    else:
        print(f"index.json already up to date ({count} plugin(s)); nothing written.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
