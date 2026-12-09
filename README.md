# Anvil-LLM Plugins

Official plugin catalogue for [Anvil-LLM](https://github.com/Benny254565). Each plugin is a `.zip` in the repo root, and [`index.json`](index.json) lists them all so Anvil's plugin browser can show and install them.

## What's in here

| Path | What it is |
|---|---|
| `<plugin_id>_<tier>.zip` | A plugin package (`<tier>` is `free` or `pro`, e.g. `ollama_api_free.zip`). The top level of the zip is the plugin folder, e.g. `ollama_api/plugin.json`. |
| `index.json` | The catalogue: one entry per plugin with its details, download URL, `sha256` and size. |
| `scripts/build_index.py` | Rebuilds `index.json` from the zips (Python 3.10+, standard library only). |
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
      "size_bytes": 15296
    }
  ]
}
```

`generated` only changes when the plugin data changes.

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

Never commit secrets (tokens, API keys, passwords) in a plugin zip or anywhere else in this repo.
