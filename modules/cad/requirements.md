# `cad` module — requirements

> **DCC/CAD bridge, not a ComfyUI modality.** This module bridges FreeCAD over
> MCP — it has no `ComfyUI/models/` destination, no ML weights to download, and
> no ComfyUI graph. Nothing here goes into your ComfyUI install.

---

## Application

| | |
|---|---|
| **App** | FreeCAD **26.3 or newer** recommended (reference build). 1.1.4 works, but has a HIGH advisory on Windows; anything older has more |
| **Python** | 3.13 (bundled with FreeCAD 26.3; 1.1 has 3.11) |
| **Download** | <https://www.freecad.org/downloads.php> |

FreeCAD must be running with its GUI active for MCP-assisted work (see [README.md](README.md)).

---

## MCP server

| | |
|---|---|
| **Package** | `neka-nat/freecad-mcp` |
| **Pinned commit** | `987dfb4` (v0.1.34; v0.1.25+ is required for the GHSA-v4pw-r6h3-v75q fix) |
| **Source** | <https://github.com/neka-nat/freecad-mcp> |
| **License** | MIT |
| **Console script** | `freecad-mcp` → `freecad_mcp.server:main` |
| **Runtime deps** | `mcp[cli]>=1.28.1,<3`, `pydantic>=2.11,<3`, `validators`, plus security floors `anyio>=4.14.2`, `certifi>=2026.10.19`, `pyjwt>=2.15.0` (all already pulled in by `mcp[cli]`) |
| **Launcher** | `uvx --from git+https://github.com/neka-nat/freecad-mcp@987dfb4b929535db18e69bd5b714b905e94e9af4 freecad-mcp --host 127.0.0.1` |

The server is launched via [`../../.mcp.json`](../../.mcp.json) using Astral's `uv`
(`uvx`) so no manual install step is needed — `uv` resolves the pinned git ref on
first use. The commit pin fixes the server's own code; its runtime deps resolve within the ranges above
when `uv` installs it.

### FreeCAD addon

The repo ships a companion addon at `addon/FreeCADMCP/` (same commit `987dfb4`). Copy the whole
directory: its `package.xml` is read at import. Keep backups of an older copy outside `Mod/`.

| | |
|---|---|
| **Addon directory** | `addon/FreeCADMCP/` (in the server repo at the pinned commit) |
| **Destination (Windows)** | `%APPDATA%\FreeCAD\v26-3\Mod\FreeCADMCP\` (FreeCAD **26.3**; `v1-1` for 1.1) |
| **Destination (macOS)** | `~/Library/Preferences/FreeCAD/v26-3/Mod/FreeCADMCP/` |
| **Destination (Linux)** | `~/.local/share/FreeCAD/v26-3/Mod/FreeCADMCP/` |
| **Transport** | loopback XML-RPC on `127.0.0.1:9875` |
| **Start** | Select **"MCP Addon" workbench** → click **"Start RPC Server"** toolbar button |
| **Auto-start** | opt-in, **default OFF** — server is only exposed on explicit user action |

The user data dir is named after the FreeCAD version (`v26-3`, `v1-1`), so copy the addon again after an upgrade. If unsure where it is, open
FreeCAD → **Tools → Open user data directory** (or run `App.getUserAppDataDir()` in the
Python console) and copy into the `Mod/` under it. After copying, **fully restart FreeCAD**
before selecting the workbench.

---

## Headless automation (`generate.py cad` — shipped)

The interactive MCP bridge requires a live FreeCAD GUI window. For unattended geometry
authoring, **`generate.py cad`** shells out to `FreeCADCmd` — for example:

```
CHIMERA_CAD_PARAMS=<params.json>  "C:\Program Files\FreeCAD 26.3\bin\FreeCADCmd.exe"  <template.py>
```

(The params-JSON path rides the `$CHIMERA_CAD_PARAMS` env var, never argv — FreeCAD 1.1.x
opens a trailing file argument as a document and a `.json` crashes its FEM importer.)

`FreeCADCmd` emits **geometry only** (STEP / STL / OBJ — **no headless renderer, and
glTF is GUI-only**). The `cad` subcommand authors parametric primitives and converts
CAD/mesh files (`--mode script` runs an agent- or LLM-authored script); render-for-judge
goes through the Blender Cycles step (export STL → `render --mode mesh`). See the module
[README](README.md#--mode-script--generative-cad-self-correction) for usage. The FreeCAD-driven
**self-correction loop** is shipped — assistant-authored and fully autonomous (`auto_generate.py
--pipeline cad`, a provider-agnostic LLM writes the script).

---

## No models to download

This module has no ML weights, no diffusion checkpoints, and no Hugging Face
dependencies. The only artifacts to acquire are:

1. FreeCAD **26.3 or newer** (from <https://www.freecad.org/downloads.php>; earlier releases have HIGH
   advisories, see
   <https://github.com/FreeCAD/FreeCAD/security/advisories>).
2. The `addon/FreeCADMCP/` directory from the pinned commit `987dfb4` (copy to
   your FreeCAD `Mod/` directory as described above).

`uv` / `uvx` handles the Python server package automatically at launch time from
the pinned git ref — no manual `pip install` required.
