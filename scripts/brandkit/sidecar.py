"""Build the reproducibility-sidecar metadata for a render (pure, no I/O).

The sidecar must reflect what was ACTUALLY rendered, not the pre-filler intent: fillers
transform prompts inside the built graph (e.g. the video filler appends anti-warp terms to
the negative), so we read the final text back off the graph by stable node title. We also
record the modality-relevant CLI inputs so a future `replay` can reproduce the render.
SCHEMA_VERSION lets replay detect (and refuse/upgrade) older sidecars."""
from __future__ import annotations
import hashlib, json, re
from .nodes import find_node_by_title, NodeNotFound

SCHEMA_VERSION = 2

# Where the final prompt/negative text lives in each built graph: (pos_title, pos_input),
# (neg_title, neg_input), or a tuple of such candidates (the first whose node AND input exist wins).
# None means "no such text node" -> "".
_PROMPT_NODES = {
    # FLUX.2 / Z-Image put each prompt on its own CLIPTextEncode; Qwen-Image's single
    # TextEncodeQwenImage21 (titled brand:positive) carries both, as prompt / negative_prompt.
    ("image", None): ((("brand:positive", "text"), ("brand:positive", "prompt")),
                      (("brand:negative", "text"), ("brand:positive", "negative_prompt"))),
    ("video", None): (("brand:positive", "text"), ("brand:negative", "text")),
    # ACE-Step's encoder carries the tags; Stable Audio 3 and ACE Music Flash record the brief (they rewrite or
    # score it in-graph, deterministically for a given seed)
    ("audio", "music"): ((("brand:tags", "tags"), ("brand:prompt", "value")), None),
    ("audio", "sfx"): ((("brand:prompt", "value"),), None),
    ("audio", "foley"): (("brand:foley", "prompt"), ("brand:foley", "negative_prompt")),
    ("3d", None): (None, None),
}

# CLI inputs meaningful to each modality/mode (everything else, and any None value, is dropped).
_INPUT_KEYS = {
    ("image", None): ("subject", "asset", "variant", "model", "upscale", "upscale_model"),
    ("video", None): ("subject", "from_image", "length", "fps", "width", "height", "audio",
                      "upscale", "upscale_model", "camera", "quality"),
    ("audio", "music"): ("subject", "duration", "bpm", "keyscale", "lyrics"),
    ("audio", "sfx"): ("subject", "duration"),
    ("audio", "foley"): ("subject", "from_video", "duration", "fps", "width", "height"),
    ("3d", None): ("from_image", "octree", "model", "format"),
}


def _key(modality, mode, table):
    """Modality/mode lookup: audio dispatches on mode, others ignore it."""
    if modality == "audio":
        return table[(modality, mode)]
    return table[(modality, None)]


def _locate(wf, spec):
    """(node_id, input) of the first candidate spec whose node AND input exist, else None. `spec` is
    None, one (title, input) pair, or a tuple of candidate pairs."""
    if spec is None:
        return None
    for title, field in (spec if isinstance(spec[0], tuple) else (spec,)):
        try:
            nid, node = find_node_by_title(wf, title)
        except NodeNotFound:
            continue
        if field in node.get("inputs", {}):
            return nid, field
    return None


def _read(wf, spec):
    """Read one node-input by spec (see _locate); '' if the node/input is missing."""
    hit = _locate(wf, spec)
    return (wf[hit[0]]["inputs"][hit[1]] or "") if hit else ""


def _is_link(v):
    return isinstance(v, list) and len(v) == 2 and isinstance(v[0], str) and isinstance(v[1], int)


def graph_signature(wf):
    """A short, stable hash of the built graph's STRUCTURE — each node's id, class_type, title, and
    its connection edges (list-valued [node_id, output_index] inputs) — EXCLUDING scalar input values
    (seed, prompt, steps, sizes). Two renders from the same template version share a signature; a
    structural template edit changes it. Replay compares it to flag a changed template. '' for an
    empty graph."""
    parts = []
    for nid, node in sorted(wf.items()):
        if not isinstance(node, dict):
            continue
        title = node.get("_meta", {}).get("title", "")
        edges = sorted([k, v[0], v[1]] for k, v in node.get("inputs", {}).items() if _is_link(v))
        parts.append([nid, node.get("class_type", ""), title, edges])
    if not parts:
        return ""
    blob = json.dumps(parts, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


# Scalar inputs that legitimately differ between a render and its replay: the seed (`replay --seed`)
# and the output filename prefix. Everything else is a render setting.
_VOLATILE_INPUTS = {"seed", "noise_seed", "sampling_mode.seed", "filename_prefix"}
# ComfyUI's name for an upload whose name was taken by different content ("phone (1).jpg"). Uploads don't
# overwrite, so a replay's input could come back under such a name and read as "render settings changed"; the
# file's content is input_hashes' job, so the name counts without the suffix (2026-10-25)
_UPLOAD_COPY = re.compile(r" \(\d+\)(\.[A-Za-z0-9]+)$")


def graph_values(wf, modality=None, mode=None):
    """A short, stable hash of the built graph's scalar SETTINGS (sizes, steps, guidance, LoRA, model
    and asset names, watermark geometry...) — every non-link input except seeds, output filename
    prefixes and the prompt/negative text (replay compares those separately, readably). With
    graph_signature it lets replay notice that a brand edit would change the render. '' for an empty
    graph."""
    skip = set()
    if modality:
        for spec in _key(modality, mode, _PROMPT_NODES):
            hit = _locate(wf, spec)
            if hit:
                skip.add(hit)
    parts = []
    for nid, node in sorted(wf.items()):
        if not isinstance(node, dict):
            continue
        vals = sorted([k, _UPLOAD_COPY.sub(r"\1", v) if isinstance(v, str) else v]
                      for k, v in node.get("inputs", {}).items()
                      if not _is_link(v) and k not in _VOLATILE_INPUTS and (nid, k) not in skip)
        parts.append([nid, vals])
    if not parts:
        return ""
    blob = json.dumps(parts, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def graph_prompts(wf, modality, mode):
    """(positive, negative) read back from the built graph, so the sidecar records the text
    the filler actually rendered (including any appended negatives). Missing nodes/inputs -> ''."""
    pos_spec, neg_spec = _key(modality, mode, _PROMPT_NODES)
    return _read(wf, pos_spec), _read(wf, neg_spec)


def relevant_inputs(modality, mode, inputs):
    """The subset of a flat `inputs` dict meaningful to this modality/mode, dropping keys whose
    value is None. Falsy-but-meaningful values (audio=False, length=0) are kept."""
    keys = _key(modality, mode, _INPUT_KEYS)
    return {k: inputs[k] for k in keys if inputs.get(k) is not None}


def build_meta(*, modality, mode, brand, seed, model, watermark, comfy_url, wf, inputs,
               timestamp, fmt=None, comfyui_version=None, pipeline_git_sha=None, input_hashes=None):
    """Assemble the schema-2 sidecar dict. `model` is the already-resolved model filename
    (the caller resolves Z-Image variants etc.); we do not re-resolve. Top-level prompt/negative
    are kept for backward-compat with schema-1 sidecars; `format` is set only when fmt is given.

    A `provenance` block records what produced the render so it traces back exactly: a structural
    `graph_signature` and a settings `graph_values` hash (always; replay compares both to detect
    drift), plus the ComfyUI engine version and the pipeline's git commit (`-dirty` if a tracked file
    had uncommitted changes) when the caller can supply them (both best-effort, omitted when None), and
    `input_hashes`, a short content hash of each input file ({"asset" | "from_image" | "from_video" |
    "watermark_logo": hash}), which replay compares too (omitted when the render read no file)."""
    pos, neg = graph_prompts(wf, modality, mode)
    meta = {
        "schema": SCHEMA_VERSION,
        "modality": modality, "mode": mode, "brand": brand,
        "seed": seed, "model": model, "watermark": watermark,
        "prompt": pos, "negative": neg,
        "inputs": relevant_inputs(modality, mode, inputs),
        "comfy_url": comfy_url, "timestamp": timestamp,
    }
    if fmt is not None:
        meta["format"] = fmt
    prov = {"graph_signature": graph_signature(wf), "graph_values": graph_values(wf, modality, mode)}
    if comfyui_version:
        prov["comfyui_version"] = comfyui_version
    if pipeline_git_sha:
        prov["pipeline_git_sha"] = pipeline_git_sha
    if input_hashes:
        prov["input_hashes"] = dict(input_hashes)
    meta["provenance"] = prov
    return meta


def render_identity(meta):
    """What makes two ComfyUI renders the same render, read off a build_meta sidecar: the graph's structure
    and settings, the prompt text (graph_values leaves it out, so 'a red cat' and 'a blue dog' with one seed
    share it) and what each input file held. route_output replaces a same-named render only when this matches.
    None for a sidecar with no graph record (a Blender or FreeCAD job, an agent-run summary, an old schema-1
    file): that is never the same render."""
    prov = meta.get("provenance") if isinstance(meta, dict) else None
    if not isinstance(prov, dict) or not prov.get("graph_values"):
        return None
    return {"modality": meta.get("modality"), "graph_signature": prov.get("graph_signature"),
            "graph_values": prov["graph_values"], "prompt": meta.get("prompt"), "negative": meta.get("negative"),
            "input_hashes": prov.get("input_hashes") or {}}


def _params_sig(params: dict, template: str) -> str:
    blob = json.dumps({"t": template, "p": params}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def build_render_meta(*, mode, brand, seed, template, params, outputs, source, timestamp,
                      blender_version=None, pipeline_git_sha=None):
    """Schema-2 sidecar for a headless Blender render (kind='render'). Records the template, the
    resolved params, the source asset + produced output basenames, and a params signature. Distinct
    from build_meta (no ComfyUI graph). Not replayable yet — replay refuses kind='render'."""
    meta = {
        "schema": SCHEMA_VERSION, "kind": "render", "modality": "render",
        "mode": mode, "brand": brand, "seed": seed,
        "template": template, "params": params, "source": source, "outputs": outputs,
        "timestamp": timestamp,
    }
    prov = {"params_signature": _params_sig(params, template)}
    if blender_version:
        prov["blender_version"] = blender_version
    if pipeline_git_sha:
        prov["pipeline_git_sha"] = pipeline_git_sha
    meta["provenance"] = prov
    return meta


def build_cad_meta(*, mode, shape, brand, seed, template, params, outputs, source, timestamp,
                   freecad_version=None, pipeline_git_sha=None):
    """Schema-2 sidecar for a headless FreeCAD job (kind='cad'). Records the template, resolved
    params (dims/formats), the produced output basenames, the shape (primitive) or source (convert),
    and a params signature. Distinct from build_render_meta (no Blender). Not replayable — replay
    refuses kind='cad'."""
    meta = {
        "schema": SCHEMA_VERSION, "kind": "cad", "modality": "cad",
        "mode": mode, "shape": shape, "brand": brand, "seed": seed,
        "template": template, "params": params, "source": source, "outputs": outputs,
        "timestamp": timestamp,
    }
    prov = {"params_signature": _params_sig(params, template)}
    if freecad_version:
        prov["freecad_version"] = freecad_version
    if pipeline_git_sha:
        prov["pipeline_git_sha"] = pipeline_git_sha
    meta["provenance"] = prov
    return meta
