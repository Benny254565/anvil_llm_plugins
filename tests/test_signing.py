"""Tests for plugin signing. All keys are throwaway keys generated in a temp dir at run time."""

import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import build_index  # noqa: E402
import plugin_sig  # noqa: E402
import sign_plugin  # noqa: E402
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


def verify(zip_path, plugin_id="demo_plugin"):
    return plugin_sig.verify_zip(zip_path, plugin_id)


def test_sign_and_verify_ok(tmp_path, key, trusted):
    z = make_zip(tmp_path / "demo_plugin_free.zip")
    summary = sign_plugin.sign_zip(z, key)
    assert summary["files_signed"] == 3 and summary["trusted"] is True
    r = verify(z)
    assert r.ok, r.reasons
    assert r.signer == trusted
    with zipfile.ZipFile(z) as zf:
        assert "demo_plugin/plugin.sig" in zf.namelist()


def test_edited_plugin_json_tier_fails(tmp_path, key, trusted):
    z = make_zip(tmp_path / "demo_plugin_pro.zip", tier="pro")
    sign_plugin.sign_zip(z, key)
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
    sign_plugin.sign_zip(z, key)
    edit_zip(z, "demo_plugin/backend.py", b"import os\n")
    r = verify(z)
    assert not r.ok and any("modified after signing: backend.py" in x for x in r.reasons)


def test_extra_file_fails(tmp_path, key, trusted):
    z = make_zip(tmp_path / "demo_plugin_free.zip")
    sign_plugin.sign_zip(z, key)
    edit_zip(z, "demo_plugin/evil.py", b"print('x')\n")
    r = verify(z)
    assert not r.ok and any("extra file" in x and "evil.py" in x for x in r.reasons)


def test_removed_file_fails(tmp_path, key, trusted):
    z = make_zip(tmp_path / "demo_plugin_free.zip")
    sign_plugin.sign_zip(z, key)
    edit_zip(z, "demo_plugin/ui/panel.js", None)
    r = verify(z)
    assert not r.ok and any("missing" in x for x in r.reasons)


def test_pycache_ignored_when_verifying(tmp_path, key, trusted):
    z = make_zip(tmp_path / "demo_plugin_free.zip")
    sign_plugin.sign_zip(z, key)
    edit_zip(z, "demo_plugin/__pycache__/x.cpython-313.pyc", b"\x01")
    assert verify(z).ok


def test_untrusted_key_fails(tmp_path, key, monkeypatch):
    other = Ed25519PrivateKey.generate()
    monkeypatch.setattr(plugin_sig, "TRUSTED_PUBLIC_KEYS_HEX", (plugin_sig.public_key_hex(other.public_key()),))
    z = make_zip(tmp_path / "demo_plugin_free.zip")
    summary = sign_plugin.sign_zip(z, key)  # allowed, with a warning
    assert summary["trusted"] is False
    r = verify(z)
    assert not r.ok and any("not trusted" in x for x in r.reasons)


def test_strict_refuses_untrusted_key(tmp_path, key, monkeypatch):
    monkeypatch.setattr(plugin_sig, "TRUSTED_PUBLIC_KEYS_HEX", ())
    z = make_zip(tmp_path / "demo_plugin_free.zip")
    before = z.read_bytes()
    with pytest.raises(SystemExit):
        sign_plugin.sign_zip(z, key, strict=True)
    assert z.read_bytes() == before


def test_tampered_signature_fails(tmp_path, key, trusted):
    z = make_zip(tmp_path / "demo_plugin_free.zip")
    sign_plugin.sign_zip(z, key)
    with zipfile.ZipFile(z) as zf:
        doc = json.loads(zf.read("demo_plugin/plugin.sig"))
    doc["files"]["backend.py"] = "0" * 64
    edit_zip(z, "demo_plugin/plugin.sig", json.dumps(doc).encode())
    r = verify(z)
    assert not r.ok and any("signature is invalid" in x for x in r.reasons)


def test_resign_replaces_sig(tmp_path, key, trusted):
    z = make_zip(tmp_path / "demo_plugin_free.zip")
    sign_plugin.sign_zip(z, key)
    edit_zip(z, "demo_plugin/backend.py", b"# changed\n")
    assert not verify(z).ok
    sign_plugin.sign_zip(z, key)
    assert verify(z).ok
    with zipfile.ZipFile(z) as zf:
        assert zf.namelist().count("demo_plugin/plugin.sig") == 1


def test_junk_in_zip_refused(tmp_path, key, trusted):
    z = make_zip(tmp_path / "demo_plugin_free.zip", junk=True)
    with pytest.raises(SystemExit) as e:
        sign_plugin.sign_zip(z, key)
    assert "__pycache__" in str(e.value) and "Rebuild" in str(e.value)


def test_invalid_zip_name_refused_by_signer(tmp_path, key, trusted):
    z = make_zip(tmp_path / "demo_plugin.zip")
    with pytest.raises(SystemExit) as e:
        sign_plugin.sign_zip(z, key)
    assert "expected name demo_plugin_free.zip" in str(e.value)


def test_verify_folder(tmp_path, key, trusted):
    z = make_zip(tmp_path / "demo_plugin_free.zip")
    sign_plugin.sign_zip(z, key)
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
    sign_plugin.sign_zip(z, key)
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
    sign_plugin.sign_zip(z, key)
    (entry,) = build_index.collect_plugins()
    assert entry["signed"] is True and entry["signer"] == trusted[:16]
    assert entry["tier"] == "pro"


def test_free_with_invalid_sig_rejected(repo, key, trusted):
    z = make_zip(repo / "demo_plugin_free.zip")
    sign_plugin.sign_zip(z, key)
    edit_zip(z, "demo_plugin/backend.py", b"tampered")
    with pytest.raises(build_index.PluginError) as e:
        build_index.collect_plugins()
    assert "plugin.sig is invalid" in str(e.value)


def test_tier_flip_on_signed_pro_rejected(repo, key, trusted):
    """Someone flips tier pro->free and renames the zip: the signature no longer matches."""
    z = make_zip(repo / "demo_plugin_pro.zip", tier="pro")
    sign_plugin.sign_zip(z, key)
    with zipfile.ZipFile(z) as zf:
        pj = json.loads(zf.read("demo_plugin/plugin.json"))
    pj["tier"] = "free"
    edit_zip(z, "demo_plugin/plugin.json", json.dumps(pj).encode())
    z.rename(repo / "demo_plugin_free.zip")
    with pytest.raises(build_index.PluginError):
        build_index.collect_plugins()


# ---- CLI end to end, key from a temp PEM file -------------------------------
def test_cli_signs_with_key_file_and_never_prints_key(tmp_path, key, trusted):
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    key_path = tmp_path / "throwaway_key.pem"
    key_path.write_bytes(pem)
    z = make_zip(tmp_path / "demo_plugin_free.zip")
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "sign_plugin.py"), str(z), "--key", str(key_path)],
        capture_output=True, text=True, stdin=subprocess.DEVNULL,
    )
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    assert "PRIVATE KEY" not in out
    body = b"".join(pem.splitlines()[1:-1]).decode()
    assert body not in out.replace("\n", "")
    assert "files signed:  3" in out
    # trusted list in the subprocess is the real one, so the throwaway key is untrusted there
    assert "isn't trusted by Anvil" in out


def test_cli_wrong_key_type_and_garbage(tmp_path):
    bad = tmp_path / "bad.pem"
    bad.write_text("not a key")
    z = make_zip(tmp_path / "demo_plugin_free.zip")
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "sign_plugin.py"), str(z), "--key", str(bad)],
        capture_output=True, text=True, stdin=subprocess.DEVNULL,
    )
    assert proc.returncode == 2 and "could not parse" in proc.stderr
