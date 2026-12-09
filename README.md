# Anvil-LLM Plugins

Official plugin catalogue for [Anvil-LLM](https://github.com/Benny254565). Each plugin is a `.zip` in the repo root, and [`index.json`](index.json) lists them all so Anvil's plugin browser can show and install them.

## What's in here

| Path | What it is |
|---|---|
| `<plugin_id>_<tier>.zip` | A plugin package (`<tier>` is `free` or `pro`, e.g. `ollama_api_free.zip`). The top level of the zip is the plugin folder, e.g. `ollama_api/plugin.json`. |
| `index.json` | The catalogue: one entry per plugin with its details, download URL, `sha256` and size. |
| `scripts/build_index.py` | Rebuilds `index.json` from the zips (checks every zip and its signature). |
| `scripts/sign_plugin.py` | Signs a plugin zip with the Anvil licence key (run on Ben's PC). |
| `scripts/verify_plugin.py` | Checks a zip or an installed plugin folder against its signature. |
| `scripts/plugin_sig.py` | The shared signing/verifying code (Anvil's loader uses a copy of it). |
| `scripts/requirements.txt` | Python packages for the scripts (`cryptography`). |
| `tests/test_signing.py` | Tests for signing (throwaway keys only). |
| `.github/workflows/build-index.yml` | GitHub Action that rebuilds `index.json` automatically when a zip changes. |

## How Anvil uses `index.json`

1. The plugin browser downloads `index.json` from this repo:
   `https://raw.githubusercontent.com/Benny254565/anvil_llm_plugins/main/index.json`
2. It shows each plugin as a card (name, version, description, Free/Pro, permissions) with **Install**, or **Update** if a newer version is available.
3. When you install, Anvil downloads the zip from `download_url` and checks it against `sha256` and `size_bytes` from `index.json`. If they don't match, the install is refused.
4. The zip is unpacked into `data/plugins/<plugin_id>/`.

The catalogue address is a setting in Anvil, with this repo as the default, so you can point it at another plugin repo that has the same layout.

### `index.json` format

```json
{
  "schema": 1,
  "generated": "2026-12-09T18:39:52Z",
  "repo": "Benny254565/anvil_llm_plugins",
  "plugins": [
    {
      "id": "ollama_api",
      "name": "Ollama-compatible API",
      "version": "1.0.0",
      "description": "...",
      "author": "...",
      "tier": "free",
      "anvil_min": "1.6.0",
      "permissions": ["chat", "embeddings", "models", "listen"],
      "requires": [],
      "settings_count": 6,
      "has_ui": true,
      "file": "ollama_api_free.zip",
      "download_url": "https://raw.githubusercontent.com/Benny254565/anvil_llm_plugins/main/ollama_api_free.zip",
      "sha256": "<sha256 of the zip>",
      "size_bytes": 15296,
      "signed": false,
      "signer": null
    }
  ]
}
```

`signed` is `true` when the zip carries a valid `plugin.sig`; `signer` is the first 16 hex characters of the signer's public key (or `null` when unsigned). `generated` only changes when the plugin data changes.

## Publishing a plugin

1. **Package it.** Zip the plugin folder so the top level of the zip is that folder:
   ```
   ollama_api_free.zip
   └── ollama_api/
       ├── plugin.json
       ├── backend.py
       ├── README.md
       ├── ui/
       └── tests/
   ```
   Not `data/plugins/ollama_api/...`, and not loose files at the top.
2. **Name the zip `<id>_<tier>.zip`**, e.g. `ollama_api_free.zip` or `image_diffusion_pro.zip`. `<id>` and `<tier>` (`free` or `pro`) come from `plugin.json`. The folder inside the zip stays `<id>/`.
3. **Bump `version`** in `plugin.json` (semver `MAJOR.MINOR.PATCH`) on every change, so Anvil knows an update is available.
4. **Leave out junk:** `__pycache__/`, `.pytest_cache/`, spec files and secrets.
5. **Commit the zip** to the repo root (replacing the old zip for updates) and push to `main`. If a plugin changes tier, rename the zip to match (e.g. `git mv foo_free.zip foo_pro.zip`).
6. **Update `index.json`.** The GitHub Action rebuilds it and commits it as `github-actions[bot]`. You can also do it yourself before pushing:
   ```
   python scripts/build_index.py          # write index.json
   python scripts/build_index.py --check  # exit 1 if index.json is out of date
   ```

The build script checks every zip and fails with a clear message if the zip layout, file name, or `plugin.json` is wrong (missing required fields, `id` not matching the folder, zip name not `<id>_<tier>.zip`, bad semver, tier not `free`/`pro`, the same `id` published twice).

## Signing a plugin

Plugins are signed so nobody can change `tier` (or any code) in `plugin.json` after release. The signature covers **every file** in the plugin folder, so changing anything, including `plugin.json`, breaks it. Anvil verifies `plugin.sig` when a plugin is installed and again every time it starts.

- **Pro** zips **must** be validly signed. `build_index.py` fails without a valid signature.
- **Free** zips may be unsigned (`"signed": false`), but if a `plugin.sig` is present it must be valid.
- Any change to a signed zip needs signing again. Never edit `plugin.sig` by hand.
- Sign on your own PC with the Anvil licence **private** key (`anvil_licence_private.pem`, PKCS8 PEM, no password). The key must never be put in this repo, on a shared or AI-controlled machine, or in chat. Only the public key is used to verify.

**Windows steps** (PowerShell or Command Prompt):

```
pip install cryptography
cd path\to\anvil_llm_plugins
git pull
python scripts\sign_plugin.py ollama_api_free.zip --key "X:\Anvil-LLM\Licensing\keys\anvil_licence_private.pem"
python scripts\verify_plugin.py ollama_api_free.zip
python scripts\build_index.py
git add ollama_api_free.zip index.json
git commit -m "Sign ollama_api_free.zip"
git push
```

`X:\Anvil-LLM\Licensing\keys\...` is a placeholder: use wherever your NAS share is mapped (a UNC path such as `"\\NAS\General\Anvil-LLM\Licensing\keys\anvil_licence_private.pem"` also works). If you leave out `--key`, the script asks for the path. The script prints only a summary (id, version, tier, files signed, new sha256), never key material. If the key isn't one Anvil trusts it warns loudly; add `--strict` to refuse instead.

Linux/macOS is the same with `/` paths: `python scripts/sign_plugin.py ollama_api_free.zip --key /path/to/anvil_licence_private.pem`.

Run the tests with `pip install pytest cryptography` then `python -m pytest tests`.

Never commit secrets (tokens, API keys, passwords, private keys) in a plugin zip or anywhere else in this repo.
