# Image module — models

Four backends are supported. **Qwen-Image-2.1 is the default**; Ming-Image (several distinct subjects), Z-Image
(fast) and FLUX.2 (cinematic, the default relight) are selected by passing a `ming_image*` / `z_image*` / `flux2*` model name or pinning one
in a brand. Relight also runs on Qwen-Image-2.1 with `--model qwen_image_2.1_int8_convrot.safetensors`
(no extra files).

Download the files for your chosen backend from Hugging Face and drop each into
the matching `ComfyUI/models/...` folder. Filenames must match the ones in the
relevant template (or edit the template to match what you downloaded).

---

## Qwen-Image-2.1 (default)

Core-native in **ComfyUI 0.40** (no custom node pack): `UNETLoader` + `QwenImage21Cache`, a
**Qwen3-VL-8B** text encoder via `CLIPLoader(type="qwen_image")` (it also reads the product reference
image), and its own VAE. All three files come from the `Comfy-Org/Qwen-Image-2.1` repo
(https://huggingface.co/Comfy-Org/Qwen-Image-2.1), int8 "convrot" builds.

| File | Destination (`ComfyUI/models/…`) | Size | License |
|------|----------------------------------|------|---------|
| `qwen_image_2.1_int8_convrot.safetensors` | `diffusion_models/` | ~6.8 GB | ⚠️ Qwen research license |
| `qwen3vl_8b_int8_convrot.safetensors` | `text_encoders/` | ~8.7 GB | ⚠️ Qwen research license |
| `qwen_image_2.1_vae_bf16.safetensors` | `vae/` | ~0.6 GB | ⚠️ Qwen research license |

License: [Qwen research license](https://huggingface.co/Qwen/Qwen-Image-2.1/blob/main/LICENSE) (not
Apache-2.0 like Z-Image). Chimera picks the best model regardless of license; a fork that needs other
terms can pin `z_image_turbo_nvfp4.safetensors` instead. The template's optional prompt-enhancer
encoders (`qwen3.5_9b_qwen_image_2.1_pe_*`, ~8.8 GB each) are **not** needed.

---

## Ming-Image 0.2 Design (several distinct subjects, people at work)

Core-native in ComfyUI (validated on 0.50.0), no node pack. From
[`Comfy-Org/Ming-Image`](https://huggingface.co/Comfy-Org/Ming-Image):

| File | Destination (`ComfyUI/models/…`) | Size | License |
|------|----------------------------------|------|---------|
| `ming_image_0.2_design_int8_convrot.safetensors` | `diffusion_models/` | ~6.2 GB | ✅ MIT |
| `ming_image_0.2_ling_mini_2.0_int8_convrot.safetensors` | `text_encoders/` | ~19.5 GB | ✅ MIT |
| `ming_image_vae_bf16.safetensors` | `vae/` | ~0.25 GB | ✅ MIT |

**Memory:** the weights come to ~26 GB, mostly the text encoder, which ComfyUI unloads before sampling. The same
repo has a smaller encoder, `ming_image_0.2_ling_mini_2.0_layer_w4a8.safetensors` (~12.8 GB, not tested here): change
`clip_name` in the two `brand-ming-image-*` templates to use it. On a small card, Z-Image is the lighter choice.

---

## Z-Image (fast alternative)

Tongyi Z-Image — core-native in ComfyUI 0.22.3, no custom node pack required.
Uses a **Qwen-3-4B text encoder** and the AuraFlow sampler schedule.

HuggingFace repos: `Comfy-Org/z_image_turbo` (the turbo nvfp4 weights, with the shared
encoder and VAE) and `Comfy-Org/z_image` (the base bf16 weights).

| File | Repo | Destination (`ComfyUI/models/…`) | Size | License |
|------|------|----------------------------------|------|---------|
| `z_image_turbo_nvfp4.safetensors` | `Comfy-Org/z_image_turbo` | `diffusion_models/` | ~4.5 GB | ✅ Apache-2.0 |
| `z_image_bf16.safetensors` *(base)* | `Comfy-Org/z_image` | `diffusion_models/` | ~12.3 GB | ✅ Apache-2.0 |
| `qwen_3_4b.safetensors` *(shared)* | `Comfy-Org/z_image_turbo` | `text_encoders/` | ~8 GB | ✅ Apache-2.0 |
| `ae.safetensors` *(shared)* | `Comfy-Org/z_image_turbo` | `vae/` | ~0.3 GB | ✅ Apache-2.0 |

> The `Comfy-Org/z_image_turbo` repo hosts the turbo model and the shared
> encoder + VAE. Find them via the ComfyUI **Templates Library** (sidebar),
> **ComfyUI-Manager → Model Manager**, or search Hugging Face for
> `Comfy-Org z_image_turbo`.
>
> **Base checkpoint:** download `split_files/diffusion_models/z_image_bf16.safetensors`
> from `Comfy-Org/z_image`. That is already the name Chimera's `base` / `product` graphs
> load, so no rename is needed (the turbo repo's bf16 file is the turbo model, not the base).

### What each file does

- **`z_image_turbo_nvfp4`** — nvfp4-quantized turbo checkpoint. 8 steps / CFG 1.0.
  Daily-driver path for txt2img and logo modes. Best speed/quality ratio.
- **`z_image_bf16`** — full bf16 base checkpoint. 25 steps / CFG 4.0. Used by
  default for product img2img (always) and for txt2img/logo when `--variant base`
  is passed. Maximum fidelity.
- **`qwen_3_4b`** — the shared Qwen-3-4B text encoder. Load via
  `CLIPLoader(type="lumina2")`. Required for all three Z-Image modes.
- **`ae`** — the Z-Image VAE. Shared between turbo and base. Load via `VAELoader`.

### Variant pairing

The variant flag determines both the model file and the sampler settings.
**Do not mix** — the turbo model at 25 steps or the base model at 8 steps / CFG 1.0
both degrade output:

| `--variant` | Model | Steps | CFG | Default for |
|-------------|-------|-------|-----|-------------|
| `turbo` | `z_image_turbo_nvfp4.safetensors` | 8 | 1.0 | txt2img, logo |
| `base` | `z_image_bf16.safetensors` | 25 | 4.0 | product (always) |

---

## Upscaler (optional — `--upscale`)

The `--upscale` flag adds a 4× pass before `SaveImage`. The default is **SeedVR2 7B**, a one-step
diffusion upscaler (core-native in ComfyUI 0.40) that restores real detail; in the 2026-10 review
ESRGAN/UltraSharp invented textures instead (a crosshatch on fabric, speckles on skin). Files from
`Comfy-Org/SeedVR2` (https://huggingface.co/Comfy-Org/SeedVR2):

| File | Destination (`ComfyUI/models/…`) | Size | License |
|------|----------------------------------|------|---------|
| `seedvr2_7b_int8_convrot.safetensors` | `diffusion_models/` | ~7.8 GB | ✅ Apache-2.0 |
| `seedvr2_ema_vae_fp16.safetensors` | `vae/` | ~0.5 GB | ✅ Apache-2.0 |

**ESRGAN option:** pass an ESRGAN model name, e.g. `--upscale-model 4x-UltraSharp.pth`, for the classic
`ImageUpscaleWithModel` pass (faster, but it sharpens by inventing texture):

| File | Destination (`ComfyUI/models/…`) | Source | License |
|------|----------------------------------|--------|---------|
| `4x-UltraSharp.pth` | `upscale_models/` | `https://huggingface.co/lokCX/4x-Ultrasharp` | ❓ verify (repo lists it; recorded neutrally) |

> Override per-render with `--upscale-model <name>`, or per-brand via
> `defaults.upscale_model` in `brand.yaml`. The filler falls back to
> `seedvr2_7b_int8_convrot.safetensors` when neither is set; any name containing `seedvr2` uses the
> SeedVR2 graph, anything else the ESRGAN pass.

---

## FLUX.2 (secondary)

FLUX.2 [dev] — activates when the model name starts with `flux2`. Uses a
**split loader**: a diffusion transformer + a Mistral-3 text encoder + a VAE
(not an all-in-one checkpoint; `CheckpointLoaderSimple` will not work).

| File | Destination (`ComfyUI/models/…`) | Source | License |
|------|----------------------------------|--------|---------|
| `flux2-dev-nvfp4-mixed.safetensors` *(the default relight)* | `diffusion_models/` | [`black-forest-labs/FLUX.2-dev-NVFP4`](https://huggingface.co/black-forest-labs/FLUX.2-dev-NVFP4) | ❓ FLUX.2 [dev] non-commercial — verify; fine for personal use |
| `flux2_dev_fp8mixed.safetensors` *(cards before the RTX 50 series)* | `diffusion_models/` | `Comfy-Org/flux2-dev` repackage (Hugging Face) | ❓ FLUX.2 [dev] non-commercial — verify; fine for personal use |
| `mistral_3_small_flux2_fp8.safetensors` | `text_encoders/` | `Comfy-Org/flux2-dev` (`split_files/text_encoders/`) | ✅ Mistral / Apache-2.0 |
| `flux2-vae.safetensors` | `vae/` | `Comfy-Org/flux2-dev` repo (Hugging Face) | ❓ FLUX.2 [dev] |

**The fp8 text encoder (since 2026-11-12).** Every FLUX.2 graph loads `mistral_3_small_flux2_fp8` (16.8 GB)
instead of the bf16 encoder (33 GB). In the 2026-11-12 bake-off it gave the bf16 encoder's images at the same
seeds (three relights, compared at 1:1). That brought a FLUX.2 render's system-memory need from ~68 GB to ~52 GB
(the fp8 model) or ~40 GB (nvfp4); see the memory guard in
[`../../docs/BLACKWELL-TUNING.md`](../../docs/BLACKWELL-TUNING.md). If you only have the bf16 encoder, rename
the `clip_name` in the FLUX.2 templates.

> Find them via the ComfyUI **Templates Library** (it links the exact downloads),
> or **ComfyUI-Manager → Model Manager**, or search Hugging Face for
> `Comfy-Org flux2-dev`.

### Faster / lighter FLUX.2 variants (optional)

- **NVFP4 (RTX 50-series / Blackwell only):**
  `flux2-dev-nvfp4-mixed.safetensors` from
  [`black-forest-labs/FLUX.2-dev-NVFP4`](https://huggingface.co/black-forest-labs/FLUX.2-dev-NVFP4)
  → `diffusion_models/`. Measured **~2.7× faster** than fp8 at equal quality on
  an RTX 5090 — **requires the cu130 stack** (see
  [`../../docs/BLACKWELL-TUNING.md`](../../docs/BLACKWELL-TUNING.md)). On CUDA 12.x
  it runs *slower* than fp8; only use it after confirming cu130. It's the default relight model since
  2026-11-12; pass `--model flux2_dev_fp8mixed.safetensors` on an older card.

### FLUX.2 VRAM

The files are bigger than the card: `flux2_dev_fp8mixed` is 35.5 GB, `flux2-dev-nvfp4-mixed` 22.8 GB and the
fp8 Mistral encoder 18 GB (the bf16 one is 35.6 GB; decimal GB, as Hugging Face lists them). The GPU memory
below is the **observed peak** with ComfyUI's offloading, which streams the encoder from disk (comfy-aimdo), not
the weight size:

- fp8 (`flux2_dev_fp8mixed`): ~16–24 GB peak; ~12 GB load footprint observed.
- NVFP4: a smaller peak, faster, **cu130 only**.
- Chimera frees ComfyUI's other models before a FLUX.2 render, since the streamed encoder load fails
  (Windows error 1450) while they are still staged.
- Tight on VRAM? Pick Qwen-Image-2.1 or Z-Image. GGUF quants need the `ComfyUI-GGUF` pack's own loader
  nodes, which Chimera's graphs don't use, so they suit your own workflows.
