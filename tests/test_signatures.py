"""Tests for plugin signature verification and the index.json signature rules.

All keys are throwaway keys generated in memory at run time. Signed test zips are
built inline with the plugin_sig helpers."""

import json
import zipfile
import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import build_index  # noqa: E402
import plugin_sig  # noqa: E402
import verify_plugin  # noqa: E402


def make_zip(path: Path, plugin_id="demo_plugin", tier="free", version="1.0.0", extra=None, junk=False):
    manifest = {
        "id": plugin_id, "name": "Demo", "version": version, "description": "d", "author": "t",
        "anvil_min": "1.6.0", "tier": tier, "entry": "backend.py", "permissions": [],
    }
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{plugin_id}/plugin.json", json.dumps(manifest))
        zf.writestr(f"{plugin_id}/backend.py", "def setup(ctx):\n    pass\n")
        zf.writestr(f"{plugin_id}/ui/panel.js", "// ui\n")
        for name, data in (extra or {}).items():
            zf.writestr(f"{plugin_id}/{name}", data)
        if junk:
            zf.writestr(f"{plugin_id}/__pycache__/backend.cpython-313.pyc", b"\x00")
    return path


def edit_zip(path: Path, member: str, new_data: bytes | None):
    """Replace/add (or delete if new_data is None) a member in a zip."""
    tmp = path.with_suffix(".edit")
    with zipfile.ZipFile(path) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        found = False
        for info in zin.infolist():
            if info.filename == member:
                found = True
                if new_data is not None:
                    zout.writestr(info.filename, new_data)
            else:
                zout.writestr(info, zin.read(info))
        if not found and new_data is not None:
            zout.writestr(member, new_data)
    tmp.replace(path)


@pytest.fixture()
def key():
    return Ed25519PrivateKey.generate()


@pytest.fixture()
def trusted(monkeypatch, key):
    """Trust only the throwaway key for the duration of the test."""
    hexkey = plugin_sig.public_key_hex(key.public_key())
    monkeypatch.setattr(plugin_sig, "TRUSTED_PUBLIC_KEYS_HEX", (hexkey,))
    return hexkey


def sign_zip(zip_path: Path, key) -> int:
    """Add (or replace) <id>/plugin.sig in a test zip, signed with the given throwaway key.
    Returns the number of files covered by the signature."""
    plugin_id = zip_path.stem.rsplit("_", 1)[0]
    collected = plugin_sig.collect_zip(zip_path, plugin_id)
    assert not collected.problems, collected.problems
    with zipfile.ZipFile(zip_path) as zf:
        manifest = json.loads(zf.read(f"{plugin_id}/plugin.json"))
    sig_manifest = plugin_sig.build_manifest(manifest["id"], manifest["version"], manifest["tier"], collected.files)
    sig_bytes = plugin_sig.dump_sig_doc(plugin_sig.make_sig_doc(sig_manifest, key))
    tmp = zip_path.with_suffix(".sigtmp")
    with zipfile.ZipFile(zip_path) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            if info.filename.replace("\\", "/") == f"{plugin_id}/{plugin_sig.SIG_NAME}":
                continue
            zout.writestr(info, zin.read(info))
        zout.writestr(f"{plugin_id}/{plugin_sig.SIG_NAME}", sig_bytes)
    tmp.replace(zip_path)
    return len(collected.files)


def verify(zip_path, plugin_id="demo_plugin"):
    return plugin_sig.verify_zip(zip_path, plugin_id)


def test_sign_and_verify_ok(tmp_path, key, trusted):
    z = make_zip(tmp_path / "demo_plugin_free.zip")
    assert sign_zip(z, key) == 3
    r = verify(z)
    assert r.ok, r.reasons
    assert r.signer == trusted
    with zipfile.ZipFile(z) as zf:
        assert "demo_plugin/plugin.sig" in zf.namelist()


def test_edited_plugin_json_tier_fails(tmp_path, key, trusted):
    z = make_zip(tmp_path / "demo_plugin_pro.zip", tier="pro")
    sign_zip(z, key)
    with zipfile.ZipFile(z) as zf:
        pj = json.loads(zf.read("demo_plugin/plugin.json"))
    pj["tier"] = "free"
    edit_zip(z, "demo_plugin/plugin.json", json.dumps(pj).encode())
    r = verify(z)
    assert not r.ok
    assert any("plugin.json" in x for x in r.reasons)
    assert any("tier" in x for x in r.reasons)


def test_edited_code_fails(tmp_path, key, trusted):
    z = make_zip(tmp_path / "demo_plugin_free.zip")
    sign_zip(z, key)
    edit_zip(z, "demo_plugin/backend.py", b"import os\n")
    r = verify(z)
    assert not r.ok and any("backend.py" in x and "changed after the signature was made" in x for x in r.reasons)


def test_extra_file_fails(tmp_path, key, trusted):
    z = make_zip(tmp_path / "demo_plugin_free.zip")
    sign_zip(z, key)
    edit_zip(z, "demo_plugin/evil.py", b"print('x')\n")
    r = verify(z)
    assert not r.ok and any("extra file" in x and "evil.py" in x for x in r.reasons)


def test_removed_file_fails(tmp_path, key, trusted):
    z = make_zip(tmp_path / "demo_plugin_free.zip")
    sign_zip(z, key)
    edit_zip(z, "demo_plugin/ui/panel.js", None)
    r = verify(z)
    assert not r.ok and any("missing" in x for x in r.reasons)


def test_pycache_ignored_when_verifying(tmp_path, key, trusted):
    z = make_zip(tmp_path / "demo_plugin_free.zip")
    sign_zip(z, key)
    edit_zip(z, "demo_plugin/__pycache__/x.cpython-313.pyc", b"\x01")
    assert verify(z).ok


def test_untrusted_key_fails(tmp_path, key, monkeypatch):
    other = Ed25519PrivateKey.generate()
    monkeypatch.setattr(plugin_sig, "TRUSTED_PUBLIC_KEYS_HEX", (plugin_sig.public_key_hex(other.public_key()),))
    z = make_zip(tmp_path / "demo_plugin_free.zip")
    sign_zip(z, key)
    r = verify(z)
    assert not r.ok and any("not trusted" in x for x in r.reasons)


def test_tampered_signature_fails(tmp_path, key, trusted):
    z = make_zip(tmp_path / "demo_plugin_free.zip")
    sign_zip(z, key)
    with zipfile.ZipFile(z) as zf:
        doc = json.loads(zf.read("demo_plugin/plugin.sig"))
    doc["files"]["backend.py"] = "0" * 64
    edit_zip(z, "demo_plugin/plugin.sig", json.dumps(doc).encode())
    r = verify(z)
    assert not r.ok and any("signature is invalid" in x for x in r.reasons)


def test_resign_replaces_sig(tmp_path, key, trusted):
    z = make_zip(tmp_path / "demo_plugin_free.zip")
    sign_zip(z, key)
    edit_zip(z, "demo_plugin/backend.py", b"# changed\n")
    assert not verify(z).ok
    sign_zip(z, key)
    assert verify(z).ok
    with zipfile.ZipFile(z) as zf:
        assert zf.namelist().count("demo_plugin/plugin.sig") == 1


def test_verify_folder(tmp_path, key, trusted):
    z = make_zip(tmp_path / "demo_plugin_free.zip")
    sign_zip(z, key)
    dest = tmp_path / "data" / "plugins"
    dest.mkdir(parents=True)
    with zipfile.ZipFile(z) as zf:
        zf.extractall(dest)
    folder = dest / "demo_plugin"
    assert plugin_sig.verify_folder(folder).ok
    (folder / "__pycache__").mkdir()
    (folder / "__pycache__" / "a.pyc").write_bytes(b"1")
    assert plugin_sig.verify_folder(folder).ok
    (folder / "backend.py").write_text("tampered")
    assert not plugin_sig.verify_folder(folder).ok


def test_verify_cli_pass_and_fail(tmp_path, key, trusted, capsys):
    z = make_zip(tmp_path / "demo_plugin_free.zip")
    sign_zip(z, key)
    assert verify_plugin.main([str(z)]) == 0
    assert "PASS" in capsys.readouterr().out
    edit_zip(z, "demo_plugin/backend.py", b"x")
    assert verify_plugin.main([str(z)]) == 1
    assert "FAIL" in capsys.readouterr().out


# ---- build_index policy ----------------------------------------------------
@pytest.fixture()
def repo(tmp_path, monkeypatch):
    monkeypatch.setattr(build_index, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(build_index, "INDEX_PATH", tmp_path / "index.json")
    return tmp_path


def test_pro_unsigned_rejected_by_build_index(repo, trusted):
    make_zip(repo / "demo_plugin_pro.zip", tier="pro")
    with pytest.raises(build_index.PluginError) as e:
        build_index.collect_plugins()
    assert "pro plugins must be signed" in str(e.value)


def test_free_unsigned_allowed(repo, trusted):
    make_zip(repo / "demo_plugin_free.zip")
    (entry,) = build_index.collect_plugins()
    assert entry["signed"] is False and entry["signer"] is None


def test_pro_signed_accepted_and_listed(repo, key, trusted):
    z = make_zip(repo / "demo_plugin_pro.zip", tier="pro")
    sign_zip(z, key)
    (entry,) = build_index.collect_plugins()
    assert entry["signed"] is True and entry["signer"] == trusted[:16]
    assert entry["tier"] == "pro"


def test_free_with_invalid_sig_rejected(repo, key, trusted):
    z = make_zip(repo / "demo_plugin_free.zip")
    sign_zip(z, key)
    edit_zip(z, "demo_plugin/backend.py", b"tampered")
    with pytest.raises(build_index.PluginError) as e:
        build_index.collect_plugins()
    assert "plugin.sig is invalid" in str(e.value)


def test_tier_flip_on_signed_pro_rejected(repo, key, trusted):
    """Someone flips tier pro->free and renames the zip: the signature no longer matches."""
    z = make_zip(repo / "demo_plugin_pro.zip", tier="pro")
    sign_zip(z, key)
    with zipfile.ZipFile(z) as zf:
        pj = json.loads(zf.read("demo_plugin/plugin.json"))
    pj["tier"] = "free"
    edit_zip(z, "demo_plugin/plugin.json", json.dumps(pj).encode())
    z.rename(repo / "demo_plugin_free.zip")
    with pytest.raises(build_index.PluginError):
        build_index.collect_plugins()
