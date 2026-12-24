"""Ming-Image 0.2 family (an option by --model or a brand pin): txt2img and logo overlay. Product and relight resolve
to a model that can edit a picture."""
from pathlib import Path

import pytest

from scripts.brandkit.manifest import load_manifest
from scripts.brandkit.nodes import find_node_by_title
from scripts.brandkit.sidecar import graph_prompts
from scripts.brandkit.workflow import (DEFAULT_RELIGHT_MODEL, PRODUCT_EDIT_MODEL, build, family, image_model,
                                       needs_free_before, resolve_image_model)

ROOT = Path(__file__).resolve().parents[1]
MING = "ming_image_0.2_design_int8_convrot.safetensors"
QWEN = "qwen_image_2.1_int8_convrot.safetensors"


def _m(tmp, model=MING, extra=""):
    p = tmp / "b.yaml"
    p.write_text(f"name: B\ndefaults: {{ model: {model}, width: 1216, height: 832, steps: 99, guidance: 7 }}\n"
                 + extra)
    return load_manifest(p)


def _inputs(wf, title):
    return find_node_by_title(wf, title)[1]["inputs"]


def test_ming_txt2img_fills_prompt_seed_and_size_and_keeps_its_own_steps(tmp_path):
    wf = build(ROOT, _m(tmp_path), positive="three race cars", negative="blurry", seed=11)
    assert _inputs(wf, "brand:unet")["unet_name"] == MING
    assert _inputs(wf, "brand:noise")["noise_seed"] == 11
    assert _inputs(wf, "brand:scheduler")["steps"] == 12     # a brand's FLUX.2 steps don't apply
    for title in ("brand:latent", "brand:model_sampling"):   # the sampling shift follows the size
        assert (_inputs(wf, title)["width"], _inputs(wf, title)["height"]) == (1216, 832)
    assert graph_prompts(wf, "image", "txt2img") == ("three race cars", "")   # no negative in the graph


def test_ming_logo_overlay_composites_the_logo(tmp_path):
    wf = build(ROOT, _m(tmp_path), positive="bg", negative="", seed=1, mode="logo", asset="primary.png",
               logo_px=(120, 120))
    assert _inputs(wf, "brand:unet")["unet_name"] == MING
    assert _inputs(wf, "brand:logo_load")["image"] == "primary.png"
    assert _inputs(wf, "brand:save")["images"][0] == find_node_by_title(wf, "brand:logo_composite")[0]


def test_ming_lora_feeds_the_sampling_node(tmp_path):
    wf = build(ROOT, _m(tmp_path, extra="lora: { file: loras/x.safetensors, strength: 0.8 }\n"), positive="p",
               negative="", seed=1)
    assert _inputs(wf, "brand:model_sampling")["model"] == [find_node_by_title(wf, "brand:lora")[0], 0]


@pytest.mark.parametrize("mode, model", [("product", PRODUCT_EDIT_MODEL), ("relight", DEFAULT_RELIGHT_MODEL)])
def test_ming_edits_run_on_a_model_that_edits(tmp_path, mode, model):
    assert resolve_image_model(mode, None, MING) == model      # what the sidecar records
    wf = build(ROOT, _m(tmp_path, QWEN), positive="p", negative="", seed=1, mode=mode, asset="a.png", model=MING)
    assert _inputs(wf, "brand:unet")["unet_name"] == model     # what the graph loads


def test_ming_brand_product_uses_the_edit_and_relight_the_default(tmp_path):
    wf = build(ROOT, _m(tmp_path), positive="p", negative="", seed=1, mode="product", asset="a.png")
    assert _inputs(wf, "brand:unet")["unet_name"] == PRODUCT_EDIT_MODEL
    assert image_model("relight", None, MING) == DEFAULT_RELIGHT_MODEL


def test_ming_watermark_and_upscale_take_over_the_save_edge(tmp_path):
    wf = build(ROOT, _m(tmp_path), positive="p", negative="", seed=1, watermark=True, watermark_logo="l.png",
               logo_px=(100, 100), upscale=True)
    assert _inputs(wf, "brand:save")["images"] == [find_node_by_title(wf, "brand:upscale")[0], 0]


def test_ming_family_is_read_off_the_file_name():
    assert family(MING) == family("ming/Ming_Image_x.safetensors") == "ming"
    assert not needs_free_before("txt2img", None, MING)
