# CLAUDE.md — Chimera

Project brief for Claude Code. Read this first, then follow it for every change.

> **Human reader (e.g. reviewing the repo)?** This file is the contributor brief for the AI
> coding assistant. For what Chimera *is* and how to use it, start with [README.md](README.md)
> and the per-module docs under [`modules/`](modules/).

## What this is
Chimera is a modular, multimodal generative-media pipeline and DCC/CAD orchestration hub. One
repo, many beasts: **ComfyUI** is the substrate for the generative modalities (**image, video,
3D, audio**); **Blender** and **FreeCAD** are peer DCC/CAD tools driven through pinned, audited
MCP bridges under the same agent layer. All of it is wired through an **LLM/agent orchestration
layer** that closes the quality loop and drives the tools interactively from an AI assistant.
The repo is **public and reusable**; personal and brand-specific workflows stay **private
(gitignored)**.

## Who it serves (drives examples only — keep tracked content generic)
- **Live-streaming / content creation:** thumbnails, channel art, scene overlays,
  animated stingers/transitions, alert graphics, intro/outro music, short clips,
  talking-head / avatar segments.
- **Small craft / maker projects:** product mockups, social posts, listing
  imagery, craft video, 3D relief/sign assets, and LoRA-driven generation.

Use these to motivate examples, but everything committed must be brand-neutral
so anyone can fork and reuse it.

## Repo philosophy — respect this on every commit
- **Public + reusable.** Anything tracked must be generic and shareable. No
  secrets, no brand assets, no personal workflow JSON in tracked paths.
- **Personal workflows are gitignored.** `workflows/personal/**` and any
  `*.local.json` file (anywhere) are private. Sanitized, shareable templates
  live in `workflows/templates/`.
- **Modular.** Each modality is a self-contained module under `modules/<name>/`.
  Adding or changing one modality must not require touching another.
- **No large binaries.** Model weights, outputs, and caches are gitignored.
  Reference models by name + source URL in the catalog; never commit weights.
- **Best model for the job — licensing is not a selection constraint.** Use is
  personal, so always pick the highest-quality, best-fit model or template for the
  task regardless of license terms (FLUX.1-dev, Hunyuan3D, etc. are all fair game).
  `docs/CATALOG.md` still records each model's license as neutral reference for
  anyone who forks, but it never gates choices here.

## Structure
```
chimera/
├── CLAUDE.md            # this file (AI-contributor brief)
├── README.md            # human-facing overview + quickstart
├── CHANGELOG.md         # Keep a Changelog — record every notable change under [Unreleased]
├── .gitignore  .env.example  LICENSE  codecov.yml  .pre-commit-config.yaml
├── docs/
│   ├── CATALOG.md       # best models/templates per modality (+ licenses)
│   ├── STACK.md         # dependency/stack inventory (Python · ComfyUI · node-pack pins · MCP · CI · host)
│   ├── SETUP.md         # install notes
│   ├── UPDATING.md      # the gated update runbook (re-audit a pin before it moves)
│   ├── MAINTENANCE.md   # the weekly (automated) / monthly / quarterly / event-driven upkeep routine
│   └── BLACKWELL-TUNING.md  # RTX 50-series / cu130 tuning guide (measured numbers)
├── modules/             # one folder per modality (tracked, generic): image, video, audio, threed, agent, blender, cad
├── scripts/
│   ├── generate.py      # brand-aware CLI (parse + dispatch): image/video/audio/3d + render/cad/
│   │                    #   finalize-texture + replay/new-brand/lint/doctor/update-check/free
│   ├── brandkit/        # shared core: manifest, prompt, fillers, watermark, outputs, sidecar, mesh,
│   │                    #   comfy, nodes, provenance, replay (sidecar-inputs/replay contract),
│   │                    #   dcc (runner core) + dcc_cli (render/cad/finalize orchestration),
│   │                    #   gpu (ComfyUI/Ollama GPU-memory hand-off), memguard (refuse a job whose
│   │                    #   models won't fit in system memory), comfy_solid / solidify + printcheck
│   │                    #   (3D printing: AI sheet -> one solid; STL size/closed/solid check)
│   └── agent/           # self-correction loop: rubric, expander, judge, loop, llm, geometry,
│                        #   auto_generate, cad_generate, render_generate, finalize
├── brands/              # Brand Kits — pattern public, brand DATA gitignored
│   ├── _template/  example-brand/   # tracked starter + public showcase brand (incl. its outputs/)
│   └── <your-brand>/    # GITIGNORED: private brands
├── workflows/templates/ # TRACKED: sanitized, reusable workflows  (workflows/personal/ is gitignored)
├── tests/               # GPU-free pytest suite (mocked ComfyUI client)
└── outputs/             # GITIGNORED: scratch (brand outputs route to brands/<brand>/outputs/)
```

## Module conventions
Each **generative module** (`image`, `video`, `audio`, `threed`) contains at least:
- `README.md` — what it does, which models, VRAM needs, license notes.
- one or more sanitized, importable ComfyUI workflow templates (the canonical copies
  live in `workflows/templates/`; a module may carry several, e.g. image has Qwen-Image-2.1
  (default) + Ming-Image + Z-Image + FLUX.2 variants).
- `models.md` — model name + Hugging Face / Civitai URL + license + where the file goes
  in `ComfyUI/models/...`. Never hardcode local absolute paths in tracked files.

The **DCC bridges** (`blender`, `cad`) have no ComfyUI graph and no model weights: each carries a
`README.md` + a `requirements.md` (the app, the pinned MCP server + addon, the headless runner's needs), and
their job templates are `.py` files under `workflows/templates/blender/` and `workflows/templates/freecad/`.
`agent` carries a `README.md` (the MCP bridge + security model) + `self-correction.md` (the loop).

## When asked to add a module or workflow
1. Create `modules/<name>/` with the files above (a generative module's three).
2. Add a sanitized template to `workflows/templates/`.
3. Update `docs/CATALOG.md` with the model(s) and their license.
4. Put any private/branded variant in `workflows/personal/` (gitignored) — never
   in a tracked path.

## Agent / MCP layer (`modules/agent/` + `scripts/agent/`)
Two things live here (both built — see `modules/agent/self-correction.md`):
- **A self-correction loop** (`scripts/agent/`): build a rubric (brand-specific, or a general
  subject + quality bar when brandless) → generate → a VLM judges the output against the rubric →
  unmet criteria are fed back into the prompt → regenerate until it passes or hits an iteration cap.
  The core (`rubric`/`expander`/`judge`/`loop`) is judge-agnostic and model-free (unit-tested, no
  GPU); three backends slot in — a provider-agnostic OpenAI-compatible **LLMJudge** (`--backend api`,
  the default: unconfigured, it calls a local Ollama model from a GPU tier, **Qwen 3.8 27B** on 32 GB+ cards and a
  Qwen3-VL 8B/4B on smaller cards, `--llm-tier` to choose), an optional headless
  **Qwen3-VL** ComfyUI judge node (`--backend local`), and an assistant multi-judge-consensus pass (an
  interactive agent following `workflows/agent/README.md`; `auto_generate.py` refuses `--backend assistant`).
  `--brand` is optional on `auto_generate.py` (brandless → `outputs/`).
- **An MCP bridge**: a pinned, security-audited ComfyUI MCP server exposes pipeline actions
  so an assistant can drive ComfyUI. Build on an **existing** server (e.g. `comfyui-mcp`)
  rather than reinventing the transport; the repo's original surface is the modules +
  orchestration logic, not the MCP bridge. The same pin + audit + per-tool-gate model now
  also covers **Blender** ([`modules/blender/`](modules/blender/)) and **FreeCAD**
  ([`modules/cad/`](modules/cad/)) — both **interactive/GUI only in Phase 1**, driven via
  [`lab/blender_mcp`](https://projects.blender.org/lab/blender_mcp) and
  [`neka-nat/freecad-mcp`](https://github.com/neka-nat/freecad-mcp), with gates in
  `.claude/settings.json`. **3D default since 2026-10: native TRELLIS.2** (ComfyUI 0.40 core graph that bakes
  PBR textures itself; `--model`/`--mesh-model trellis2|pixal3d|hunyuan21`). The Blender color bakes below
  (`--texture`, `--finalize`, `finalize-texture`) are for the shape-only Hunyuan3D path. Headless Blender automation (Phase 2), 3D self-correction over Blender
  renders (Phase 3, `auto_generate.py --pipeline mesh3d`), front-projected albedo **texturing**
  (Phase 4a, `--texture`), the all-around **multi-view bake** (Phase 4b — `generate.py finalize-texture`
  → `_common.bake_multiview`, **manual views AND `--auto-repaint`** = `render_views` depth + SDXL
  depth-ControlNet+IPAdapter via `scripts/brandkit/repaint.py`), and headless FreeCAD geometry
  (`generate.py cad` — parametric primitives + CAD/mesh convert → STEP/STL/OBJ, **plus `--mode script`** =
  headless exec of an agent-authored FreeCAD script for **generative CAD self-correction**: brief → script
  → `cad` → `render` → judge → revise) are **shipped** — both **assistant-driven** (`cad --mode script`)
  and **autonomous** (`auto_generate.py --pipeline cad`, where a **provider-agnostic LLM** writes/revises
  the script — `scripts/agent/llm.py`, OpenAI-compatible/no-SDK, env-configured for
  OpenAI/Anthropic/OpenRouter/local). The same backend gives the **`--backend api`** AI judge for any loop
  (the default; with nothing configured every role uses its GPU tier's local Ollama model, Qwen 3.8 27B on the
  large tier, and any `--judge-*`/`--llm-*` flag or `CHIMERA_*` variable wins). Each loop role — **codegen / judge /
  rewriter** — can take its own per-role endpoint (`--codegen-*`/`--judge-*`/`--rewriter-*` +
  `CHIMERA_{CODEGEN,JUDGE,REWRITER}_*`, specific-wins over the shared `--llm-*`/`CHIMERA_LLM_*` via
  `client_for_role`); **`--rewrite-prompts`**
  swaps in an `LLMExpander` that rewrites prompts from the judge's FIX feedback (falling back to the
  template). An **interactive AI agent in the IDE supersedes all of this** — the endpoint config/keys are
  read only by headless `auto_generate.py` runs. **Phase-4b in-loop finalize is shipped:** `auto_generate.py --pipeline
  mesh3d --mesh-model hunyuan21 --finalize` textures the winning mesh (multi-view auto-repaint bake) + re-judges it
  (informational, non-gating); cross-view-consistency conditioning shipped with the auto-repaint polish.

## Hardware
Baseline documented in `docs/SETUP.md` + `docs/BLACKWELL-TUNING.md`: RTX 5090 (32 GB VRAM).
CUDA 12.8+ is the minimum to drive Blackwell at all; the **reference build is cu130 / torch
2.10**, which unlocks comfy-kitchen's FP4 path (the headline ~2.7× win). Do **not** assume
others have a 5090 — always note per-module VRAM needs and quantized (GGUF / NVFP4 / fp8) options.
Defaults are chosen high because the reference box can run them; every default needs a documented
smaller-card path (a lighter option, an override, or automatic tiers like the agent loop's `--llm-tier`),
and the README's Hardware table must stay current.

## Keep the docs in sync (every change)
These docs are **living** — update them in the SAME change that alters behavior, never "later". A
stale doc is a bug.
- **Feature / CLI flag / behavior change** → `README.md` + the relevant `modules/<name>/` doc + a
  `CHANGELOG.md` `[Unreleased]` entry. If it touches the agent loop or judge, also
  `modules/agent/self-correction.md`.
- **Dependency, model, or node-pack pin** → `docs/STACK.md` **and** `docs/CATALOG.md` (plus the pin +
  `git checkout <sha>` in that module's `models.md`, **and** the `GIT_PACKS`/`GITEA_PACKS`/`NPM_PACKS` tables
  plus `PACK_VERSIONS` / `GIT_HOLDS` in `scripts/update_report.py`, plus `.mcp.json` and the bridge's
  `requirements.md` for an MCP server). Pin third-party packs by commit, never `@latest`; updating is gated by
  the [`docs/UPDATING.md`](docs/UPDATING.md) runbook (re-audit first).
- **Host-app reference version** (ComfyUI, Ollama, FreeCAD, Blender, Node.js, Python) → `docs/STACK.md` §7 **and**
  `HOST_APPS` / `COMFY_REF` in `scripts/update_report.py` (a test checks they match).
- **Test-count change** → the count claims in `README.md` and `docs/STACK.md` (CI's Linux leg installs
  `[images]` + `[print]` and matches the local count; the Windows leg uses `[dev]` only, so its 9 Pillow-gated
  and 54 print-gated tests skip there: Windows CI = local − 63; `[print]` can't go on Windows, since
  scikit-image pulls in Pillow).
- **Cutting a release** → move `CHANGELOG.md` `[Unreleased]` into the new version, bump
  `pyproject.toml` `version`, then tag + create the GitHub release.

When in doubt, run a quick staleness pass over the tracked docs before opening a PR.

## Guardrails
- Never commit secrets; use `.env` (gitignored) and keep `.env.example` current.
- Never commit anything under `workflows/personal/`, `outputs/`, or `models/`.
- Keep all tracked content brand-neutral and reusable.
