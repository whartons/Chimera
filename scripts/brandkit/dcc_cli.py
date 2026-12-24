"""Headless DCC subcommand orchestration for the generate CLI: `render` (Blender),
`cad` (FreeCAD), and `finalize-texture` (multi-view bake, optionally --auto-repaint via
ComfyUI SDXL depth-ControlNet + IPAdapter). Lives beside the runners (blender.py/freecad.py)
and the finalize engine (finalize.py) it drives; generate.py just parses args and dispatches
here. Functions take (args, repo_root, ap) — argparse-shaped on purpose, ap.error() is the
user-facing validation channel."""
from __future__ import annotations
import datetime
import random
import shutil
import sys
import tempfile
from pathlib import Path

from . import blender as blender_runner
from . import finalize as finalize_core
from . import freecad as freecad_runner
from .comfy import DEFAULT_URL as DEFAULT_COMFY_URL
from .comfy import ComfyClient
from .dcc import job_outputs
from .manifest import ManifestError, default_manifest, load_manifest
from .outputs import NoOutputError, brand_stem, job_stem, route_output, write_sidecar
from .provenance import git_provenance
from .sidecar import build_cad_meta, build_render_meta

RENDER_TIMEOUT = 1800
_TEMPLATE_FOR_MODE = {"mesh": "mesh_render.py", "comfy-scene": "comfy_to_scene.py",
                      "finish": "mesh_finish.py"}
_RAW_MM_TEMPLATE = "mesh_raw_mm.py"     # --solid step 1: the mesh as a raw STL in millimetres
SPECK_FRAC = 0.01                       # --solid drops pieces under 1 % of the largest one's faces as specks
_PIECE_KEYS = ("pieces_kept", "pieces_dropped", "faces_dropped")

FINALIZE_TIMEOUT = finalize_core.FINALIZE_TIMEOUT
_FINALIZE_TEMPLATE = finalize_core.FINALIZE_TEMPLATE

CAD_TIMEOUT = 600
_TEMPLATE_FOR_CAD = {"primitive": "primitive.py", "convert": "convert.py", "script": "script_exec.py"}
_CAD_FORMATS = ("step", "stl", "obj")
_SHAPE_DIMS = {
    "box": ("length", "width", "height"),
    "cylinder": ("radius", "height"),
    "cone": ("radius", "radius2", "height"),
    "sphere": ("radius",),
    "tube": ("radius", "inner_radius", "height"),
}
_MESH_EXTS = {".stl", ".obj"}
# source extensions the convert template can actually import (BREP family + mesh family)
_CONVERT_SRC_EXTS = {".step", ".stp", ".iges", ".igs", ".brep", ".stl", ".obj"}


def _resolve_asset(brand_dir, name, subdirs, ap, what):
    """Locate an input asset. With a brand, search its <subdirs>/ (current behavior). Brandless
    (brand_dir is None), treat `name` as a direct file path (absolute or relative to cwd). ap.error()s
    if `name` is empty or the file can't be found — returns a Path otherwise."""
    if not name:
        ap.error(f"{what} is required")
    if brand_dir is not None:
        p = next((brand_dir / d / name for d in subdirs if (brand_dir / d / name).exists()), None)
        if p is None:
            ap.error(f"{what} {name!r} not found under the brand in {'/, '.join(subdirs)}/")
        return p
    p = Path(name)
    if not p.exists():
        ap.error(f"{what} not found: {name} (give a file path; no --brand set)")
    return p


def _render_params(args, asset, tmp, seed):
    p = {"out_dir": str(tmp), "stem": f"{brand_stem(args.brand or 'render')}_{args.mode}_{seed}",
         "samples": args.samples, "res": list(args.res), "engine": "CYCLES", "seed": seed}
    if args.mode == "mesh":
        p.update(mesh=str(asset), turntable=bool(args.turntable), frames=args.frames)
    elif args.mode == "comfy-scene":
        p.update(asset=str(asset), placement=args.as_, frames=args.frames)
    else:  # finish
        p.update(mesh=str(asset), target_tris=args.target_tris, watertight=bool(args.watertight),
                 solid=bool(getattr(args, "solid", False)), scale_mm=args.scale_mm, color=args.color,
                 formats=_finish_formats(args), stl_scale=_stl_scale(asset, args.scale_mm),
                 render_still=bool(args.render_still), speck_frac=SPECK_FRAC)
        if args.color == "project":
            p["asset"] = str(args.project_image)
    return p


def _stl_scale(asset, scale_mm):
    """mm per Blender unit for the finish STL. Blender reads an STL/OBJ's unitless numbers as metres, but they're
    mm by convention (a FreeCAD part), so an unscaled one goes back out as-is: x1000 made a 30 mm part 30,000 mm.
    glTF/FBX are in metres, and so is anything --scale-mm sized: x1000 (2026-10)."""
    unitless = Path(str(asset)).suffix.lower() in (".stl", ".obj")
    return 1.0 if unitless and not scale_mm else 1000.0


def _finish_formats(args):
    # lowercase + de-duplicated like _cad_formats: mesh_finish.py tests "stl" in the list, so STL,GLB exported
    # nothing
    return list(dict.fromkeys(f.strip().lower() for f in args.formats.split(",") if f.strip()))


def _sidecar_params(args):
    keys = {"mesh": ("samples", "res", "turntable", "frames"),
            "comfy-scene": ("samples", "res", "as_", "frames"),
            "finish": ("samples", "res", "target_tris", "watertight", "solid", "scale_mm", "color",
                       "formats", "render_still")}[args.mode]
    return {k: getattr(args, k) for k in keys}


def _primary_output(paths):
    """Pick the file the sidecar sits next to: a PNG if present, else a GLB, else the first."""
    for ext in (".png", ".glb"):
        m = next((p for p in paths if p.suffix.lower() == ext), None)
        if m:
            return m
    return paths[0]


def _print_tools():
    """The [print] extra's modules (numpy, scipy, scikit-image), imported only when a finish needs them."""
    from . import printcheck, solidify
    return solidify, printcheck


def _make_solid(args, solidify, raw, dst):
    """--solid step 2: one solid from the raw mm STL, on ComfyUI's GPU remesh or the CPU (--solid-engine; auto tries
    ComfyUI and falls back). Returns the info for the sidecar."""
    engine = getattr(args, "solid_engine", None) or "auto"
    if engine != "cpu":
        from . import comfy_solid
        try:
            info = comfy_solid.solid_file(ComfyClient(getattr(args, "comfy_url", None) or DEFAULT_COMFY_URL), raw, dst,
                                          target_tris=args.target_tris)
            print(f"solid: rebuilt on ComfyUI in {info['seconds']:.0f} s, {info['volume_cm3']} cm3")
            return info
        except comfy_solid.SolidUnavailable as e:
            if engine == "comfy":
                raise ValueError(f"{e}; --solid-engine cpu doesn't need ComfyUI") from e
            print(f"note: using the CPU for --solid ({e})", file=sys.stderr)
    print("solidify: rebuilding the mesh as one solid (CPU, a few minutes for a large print)...")
    info = {"engine": "cpu", **solidify.solidify_file(raw, dst)}
    print(f"solidify: closing radius {info['close_mm']} mm, {info['volume_cm3']} cm3 solid")
    return info


def _check_stls(paths, tools):
    """Print-check every STL output (size in mm, closed, pieces, SOLID vs HOLLOW). Returns {name: report};
    skips with a note when the [print] extra isn't installed. A check that fails is reported, never raised: it runs
    after routing, so an exception left the outputs without a sidecar (2026-10-25)."""
    stls = [p for p in paths if p.suffix.lower() == ".stl"]
    if not stls:
        return {}
    try:
        _, pc = tools or _print_tools()
    except ImportError:
        print("note: print check skipped (pip install -e .[print] adds the size, closed and solid-vs-hollow "
              "check)", file=sys.stderr)
        return {}
    reports = {}
    for p in stls:
        try:
            report = pc.check_file(p)
            print(pc.format_report(report, p.name))
        except Exception as e:   # noqa: BLE001 - a report about the file, not a reason to lose it
            print(f"warning: print check of {p.name} failed ({e})", file=sys.stderr)
            report = {"error": str(e)}
        reports[p.name] = report
    return reports


def run_render(args, repo_root, ap):
    brand_dir = (repo_root / "brands" / args.brand) if args.brand else None
    if args.mode == "finish" and args.color == "project" and not args.project_image:
        ap.error("--color project needs --project-image <file>")
    if args.mode == "finish" and args.color == "project":
        # Blender runs in its own working directory, so a relative path couldn't be read there (2026-10-25)
        image = Path(args.project_image).expanduser()
        if not image.is_file():
            ap.error(f"--project-image not found: {args.project_image}")
        args.project_image = str(image.resolve())
    if args.mode == "finish" and args.color == "keep" and args.watertight:
        ap.error("--color keep can't be combined with --watertight: the voxel remesh drops the UVs the textures need")
    solid = args.mode == "finish" and bool(getattr(args, "solid", False))
    tools = None
    if solid:
        if not args.scale_mm:
            ap.error("--solid needs --scale-mm <longest side in mm>: the print's real size sets the voxel and gap "
                     "sizes")
        if args.watertight:
            ap.error("--solid replaces --watertight (it already makes one closed solid); drop --watertight")
        if args.color == "keep":
            ap.error("--color keep can't be combined with --solid: rebuilding the surface drops the UVs the "
                     "textures need")
        try:
            tools = _print_tools()
        except ImportError as e:
            ap.error(f"--solid needs the print extra: pip install -e .[print] ({e})")
    if args.mode == "finish":
        # host-side validation like the cad path: mesh_finish.py only exports these — anything
        # else would silently exit 0 with no export
        bad = [f for f in _finish_formats(args) if f not in ("stl", "glb")]
        if bad:
            ap.error(f"render --mode finish supports --formats stl,glb (got {','.join(bad)}); "
                     "for step/obj use `generate.py cad --mode convert`")
        if not _finish_formats(args):
            ap.error("render --mode finish needs --formats stl, glb or both")
    seed = args.seed if args.seed is not None else random.randint(1, 2_000_000_000)
    if args.mode in ("mesh", "finish"):
        subdirs = ("outputs/3d", "outputs", "products", "references")
    else:
        subdirs = ("outputs/images", "outputs/video", "outputs", "references", "products")
    # absolute path: the headless Blender process runs with a different cwd, so a relative
    # --from would not resolve inside the template.
    asset = _resolve_asset(brand_dir, args.from_, subdirs, ap, f"render --from ({args.mode})").resolve()
    tmp = Path(tempfile.mkdtemp(prefix="chimera_render_"))
    tdir = repo_root / "workflows" / "templates" / "blender"
    template = tdir / _TEMPLATE_FOR_MODE[args.mode]
    solid_info = None
    try:
        mesh_in = asset
        if solid:
            # 1. Blender: the mesh as a raw STL in mm at the print size; 2. host: one solid from the sheet;
            # 3. Blender: the usual finish on that solid (no voxel remesh)
            raw = tmp / "raw_mm.stl"
            blender_runner.run_template(tdir / _RAW_MM_TEMPLATE,
                                        {"mesh": str(asset), "out": str(raw), "size_mm": args.scale_mm},
                                        blender_bin=args.blender_bin, timeout=args.timeout or RENDER_TIMEOUT)
            mesh_in = tmp / "solid_mm.stl"
            # its ValueError (an open or empty mesh) and MemoryError reached the user as tracebacks (2026-10-25)
            try:
                solid_info = _make_solid(args, tools[0], raw, mesh_in)
            except MemoryError:
                print("render failed: solidify ran out of memory (it needs about 2.5 GB free); close other "
                      "programs and retry", file=sys.stderr); sys.exit(1)
            except ValueError as e:
                print(f"render failed: solidify: {e}", file=sys.stderr); sys.exit(1)
        manifest = blender_runner.run_template(
            template, _render_params(args, mesh_in, tmp, seed),
            blender_bin=args.blender_bin, timeout=args.timeout or RENDER_TIMEOUT)
        outs = manifest.get("outputs", [])
        if not outs:
            print("render produced no outputs", file=sys.stderr); sys.exit(1)
        # one name for the job's files (still, GLB, STL), free in every folder: a same-seed job keeps both
        stem = job_stem(repo_root, args.brand, outs, args.mode, seed)
        routed = [route_output(repo_root, args.brand, Path(o), args.mode, seed, stem=stem, producer="Blender")
                  for o in outs]
    except (blender_runner.BlenderJobError, NoOutputError) as e:
        print(f"render failed: {e}", file=sys.stderr); sys.exit(1)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    primary = _primary_output(routed)
    meta = build_render_meta(mode=args.mode, brand=args.brand, seed=seed, template=template.name,
                             params=_sidecar_params(args), outputs=[p.name for p in routed],
                             source=Path(asset).name, blender_version=manifest.get("blender_version"),
                             timestamp=datetime.datetime.now().isoformat(timespec="seconds"),
                             pipeline_git_sha=git_provenance(repo_root))
    if solid_info:
        # what the finish kept: dropping every piece but the largest without a word lost a separate plaque
        pieces = {k: manifest[k] for k in _PIECE_KEYS if k in manifest}
        if pieces:
            print(f"finish: kept {pieces.get('pieces_kept', '?')} piece(s), dropped "
                  f"{pieces.get('pieces_dropped', 0)} speck(s) of {pieces.get('faces_dropped', 0)} faces")
        meta["solidify"] = {**solid_info, **pieces}
    checks = _check_stls(routed, tools)
    if checks:
        meta["print_check"] = checks
    write_sidecar(primary, meta)
    for p in routed:
        print(f"output -> {p}")


def _cad_formats(args):
    # de-dup while preserving order: `--formats step,step` would otherwise produce the same output
    # path twice, and route_output would move it on the first pass then FileNotFoundError on the second.
    return list(dict.fromkeys(f.strip().lower() for f in args.formats.split(",") if f.strip()))


def _cad_params(args, source, tmp, seed):
    """The params blob handed to the FreeCAD template (pure). Primitive carries shape + its dims;
    convert carries the absolute source path. `formats` is the normalized export list."""
    p = {"out_dir": str(tmp), "stem": f"{brand_stem(args.brand or 'cad')}_{args.mode}_{seed}",
         "formats": _cad_formats(args)}
    if args.mode == "primitive":
        p["shape"] = args.shape
        for d in _SHAPE_DIMS[args.shape]:
            p[d] = float(getattr(args, d))
    elif args.mode == "script":
        p["script"] = str(source)   # `source` carries the resolved script path in script mode
    else:  # convert
        p["source"] = str(source)
    return p


def _cad_sidecar_params(args):
    """The CAD params recorded in the sidecar: primitive dims, or (script) the script name + a content
    hash so the params_signature actually varies across in-place script revisions (the whole point of the
    self-correction loop), or just formats (convert)."""
    if args.mode == "primitive":
        d = {k: float(getattr(args, k)) for k in _SHAPE_DIMS[args.shape]}
        d["formats"] = _cad_formats(args)
        return d
    if args.mode == "script":
        d = {"script": Path(args.script).name, "formats": _cad_formats(args)}
        try:
            import hashlib
            d["script_sha"] = hashlib.sha256(Path(args.script).read_bytes()).hexdigest()[:16]
        except OSError:
            pass
        return d
    return {"formats": _cad_formats(args)}


def _primary_cad_output(paths):
    """Pick the file the sidecar sits next to: a STEP (BREP) if present, else STL, else OBJ, else first."""
    for ext in (".step", ".stl", ".obj"):
        m = next((p for p in paths if p.suffix.lower() == ext), None)
        if m:
            return m
    return paths[0]


def _validate_cad(args, ap):
    """Friendly host-side validation before shelling out: formats subset, positive dims, tube bore
    < radius, cone top radius >= 0, and the one impossible convert (mesh source -> BREP STEP)."""
    fmts = _cad_formats(args)
    bad = [f for f in fmts if f not in _CAD_FORMATS]
    if bad:
        ap.error(f"--formats: unsupported {bad} (choose from {', '.join(_CAD_FORMATS)})")
    if not fmts:
        ap.error("--formats must list at least one of step/stl/obj")
    if args.mode == "primitive":
        for d in _SHAPE_DIMS[args.shape]:
            if d == "radius2":          # a cone may taper to a sharp tip (radius2 == 0)
                if float(args.radius2) < 0:
                    ap.error("cone --radius2 must be >= 0")
                continue
            if float(getattr(args, d)) <= 0:
                ap.error(f"--{d.replace('_', '-')} must be > 0 for shape {args.shape}")
        if args.shape == "tube" and float(args.inner_radius) >= float(args.radius):
            ap.error("tube --inner-radius must be < --radius")
    elif args.mode == "script":
        if not args.script:
            ap.error("cad --mode script needs --script <file.py>")
        if not Path(args.script).is_file():
            ap.error(f"cad --mode script: script not found (or not a file): {args.script}")
    else:  # convert
        ext = Path(args.from_).suffix.lower() if args.from_ else ""
        if ext not in _CONVERT_SRC_EXTS:
            ap.error(f"convert --from: unsupported source {ext or '(none)'} "
                     "(use step/stp/iges/igs/brep or stl/obj)")
        # a mesh source can't become a BREP STEP solid headlessly
        if ext in _MESH_EXTS and "step" in fmts:
            ap.error("convert: a mesh source (.stl/.obj) cannot be exported to STEP "
                     "(mesh -> BREP solid is not a headless operation); export stl/obj only")


def run_cad(args, repo_root, ap):
    _validate_cad(args, ap)
    brand_dir = (repo_root / "brands" / args.brand) if args.brand else None
    seed = args.seed if args.seed is not None else random.randint(1, 2_000_000_000)
    source = None
    if args.mode == "convert":
        # absolute path: the headless FreeCAD process runs with a different cwd.
        source = _resolve_asset(brand_dir, args.from_,
                                ("outputs/3d", "outputs", "products", "references"),
                                ap, "cad convert --from").resolve()
    elif args.mode == "script":
        source = Path(args.script).resolve()   # the agent-authored FreeCAD script (abs for headless cwd)
    tmp = Path(tempfile.mkdtemp(prefix="chimera_cad_"))
    template = repo_root / "workflows" / "templates" / "freecad" / _TEMPLATE_FOR_CAD[args.mode]
    try:
        manifest = freecad_runner.run_template(
            template, _cad_params(args, source, tmp, seed),
            freecad_bin=args.freecad_bin, timeout=args.timeout or CAD_TIMEOUT)
        outs = job_outputs(manifest, tmp, freecad_runner.FreeCADJobError)   # a script prints its own manifest
        if not outs:
            print("cad produced no outputs", file=sys.stderr); sys.exit(1)
        # one name for the job's STEP/STL/OBJ, free in every folder: a same-seed job keeps both (2026-10-25)
        stem = job_stem(repo_root, args.brand, outs, args.mode, seed)
        routed = [route_output(repo_root, args.brand, Path(o), args.mode, seed, stem=stem, producer="FreeCAD")
                  for o in outs]
    except (freecad_runner.FreeCADJobError, NoOutputError) as e:
        print(f"cad failed: {e}", file=sys.stderr); sys.exit(1)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    primary = _primary_cad_output(routed)
    meta = build_cad_meta(mode=args.mode, shape=(args.shape if args.mode == "primitive" else None),
                          brand=args.brand, seed=seed, template=template.name,
                          params=_cad_sidecar_params(args), outputs=[p.name for p in routed],
                          source=(Path(source).name if source else None),
                          freecad_version=manifest.get("freecad_version"),
                          timestamp=datetime.datetime.now().isoformat(timespec="seconds"),
                          pipeline_git_sha=git_provenance(repo_root))
    write_sidecar(primary, meta)
    for p in routed:
        print(f"output -> {p}")


def _finalize_views(args):
    return [v.strip() for v in (args.views or "").split(",") if v.strip()]


def _finalize_azimuths(args, n):
    """Camera azimuths (deg) for the N views: explicit --azimuths CSV, else the shared even ring."""
    if args.azimuths:
        return [float(a) for a in args.azimuths.split(",") if a.strip()]
    return finalize_core.even_azimuths(n)


def _finalize_params(args, mesh, view_paths, azimuths, tmp, seed, palette):
    return finalize_core.finalize_params(
        mesh=mesh, view_paths=view_paths, azimuths=azimuths, brand=args.brand, seed=seed,
        elevation=args.elevation, back_fill=args.back_fill, palette=palette,
        texture_res=args.texture_res, samples=args.samples, res=list(args.res), out_dir=str(tmp))


def _validate_finalize(args, ap):
    if getattr(args, "auto_repaint", False):
        # auto-repaint generates the views (ComfyUI SDXL depth-CN + IPAdapter), so --views isn't needed
        if not args.concept:
            ap.error("finalize-texture --auto-repaint needs --concept <image> (the identity source)")
        if not args.subject:
            ap.error("finalize-texture --auto-repaint needs --subject (the repaint prompt)")
        if not args.comfy_output_dir:
            ap.error("finalize-texture --auto-repaint needs --comfy-output-dir (where ComfyUI writes)")
        if not 1 <= args.views_count <= 7:
            ap.error("finalize-texture --views-count must be 1..7 (Blender's 8-UV-layer cap minus atlas)")
        if args.azimuths:
            az = [a for a in args.azimuths.split(",") if a.strip()]
            if len(az) != args.views_count:
                ap.error(f"--azimuths count ({len(az)}) must match --views-count ({args.views_count})")
            try:
                [float(a) for a in az]
            except ValueError:
                ap.error("--azimuths must be comma-separated numbers (degrees)")
        return
    views = _finalize_views(args)
    if not views:
        ap.error("--views needs at least one image (azimuth order, front first), or use --auto-repaint")
    if len(views) > 7:
        ap.error("--views: at most 7 (Blender caps a mesh at 8 UV layers; one is the bake atlas)")
    if args.azimuths:
        az = [a for a in args.azimuths.split(",") if a.strip()]
        if len(az) != len(views):
            ap.error(f"--azimuths count ({len(az)}) must match --views count ({len(views)})")
        try:
            [float(a) for a in az]
        except ValueError:
            ap.error("--azimuths must be comma-separated numbers (degrees)")


def _auto_repaint_views(args, mesh, seed, brand_dir, repo_root, ap):
    """Resolve the concept + azimuths, then delegate to brandkit.finalize.repaint_views (shared with
    the in-loop finalize). Returns (view_paths, azimuths)."""
    concept = _resolve_asset(brand_dir, args.concept,
                             ("outputs/images", "outputs", "references", "products"),
                             ap, "finalize-texture --concept").resolve()
    azimuths = _finalize_azimuths(args, args.views_count)   # honors --azimuths, else even spacing
    client = ComfyClient(args.comfy_url)
    try:
        client.free()
        return finalize_core.repaint_views(
            client, mesh=mesh, concept=concept, subject=args.subject, azimuths=azimuths,
            comfy_output_dir=args.comfy_output_dir, repo_root=repo_root,
            blender_runner=blender_runner.run_template, seed=seed, res=finalize_core.REPAINT_RES,
            elevation=args.elevation, cn_strength=args.cn_strength, ip_weight=args.ip_weight,
            blender_bin=args.blender_bin)
    except finalize_core.FinalizeError as e:
        print(str(e), file=sys.stderr)
        sys.exit(1)
    except blender_runner.BlenderJobError as e:   # the depth renders: not ComfyUI's fault (a missing Blender)
        print(f"finalize-texture failed: {e}", file=sys.stderr)
        sys.exit(1)
    except (RuntimeError, OSError) as e:   # ComfyUI down or timing out (OSError), or rejecting the graph
        print(f"finalize-texture: ComfyUI at {args.comfy_url}: {e}", file=sys.stderr)   # (HTTP 400, no output)
        sys.exit(1)


def run_finalize_texture(args, repo_root, ap):
    _validate_finalize(args, ap)
    if args.brand:
        brand_dir = repo_root / "brands" / args.brand
        try:
            m = load_manifest(brand_dir / "brand.yaml")
        except ManifestError as e:
            ap.error(f"brand {args.brand!r}: {e}")
    else:
        brand_dir, m = None, default_manifest()
    seed = args.seed if args.seed is not None else random.randint(1, 2_000_000_000)
    # absolute paths: the headless Blender process runs with a different cwd.
    mesh = _resolve_asset(brand_dir, args.from_, ("outputs/3d", "outputs", "products", "references"),
                          ap, "finalize-texture --from").resolve()
    if getattr(args, "auto_repaint", False):
        view_paths, azimuths = _auto_repaint_views(args, mesh, seed, brand_dir, repo_root, ap)
    else:
        view_paths = [_resolve_asset(brand_dir, v, ("outputs/images", "outputs", "references", "products"),
                                     ap, "finalize-texture --views").resolve() for v in _finalize_views(args)]
        azimuths = _finalize_azimuths(args, len(view_paths))
    palette = list(getattr(m, "palette", []) or [])
    tmp = Path(tempfile.mkdtemp(prefix="chimera_finalize_"))
    template = repo_root / "workflows" / "templates" / "blender" / _FINALIZE_TEMPLATE
    sheet = None
    try:
        manifest = blender_runner.run_template(
            template, _finalize_params(args, mesh, view_paths, azimuths, tmp, seed, palette),
            blender_bin=args.blender_bin, timeout=args.timeout or FINALIZE_TIMEOUT)
        glb = manifest.get("textured_glb")
        if not glb:
            print("finalize-texture produced no textured GLB", file=sys.stderr); sys.exit(1)
        routed_glb = route_output(repo_root, args.brand, Path(glb), "finalize", seed, producer="Blender")
        stills = manifest.get("outputs", [])
        if stills:
            # the verification sheet is a nicety — its failure (e.g. Pillow absent) must NOT sink the
            # finalize after the GLB is already routed, or we'd leave a GLB with no sidecar.
            try:
                from . import montage
                sheet_tmp = tmp / "sheet.png"
                montage.contact_sheet([Path(s) for s in stills], sheet_tmp, cols=2)
                sheet = route_output(repo_root, args.brand, sheet_tmp, "finalize", seed)
            except Exception as e:   # noqa: BLE001 - best-effort verification render
                print(f"warning: verification contact sheet skipped ({e})", file=sys.stderr)
    except (blender_runner.BlenderJobError, NoOutputError) as e:
        print(f"finalize-texture failed: {e}", file=sys.stderr); sys.exit(1)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    outs = [routed_glb] + ([sheet] if sheet else [])
    params = {"views": [Path(v).name for v in view_paths], "azimuths": azimuths,
              "elevation": args.elevation, "back_fill": args.back_fill, "texture_res": args.texture_res}
    if getattr(args, "auto_repaint", False):   # record the auto-repaint provenance
        params.update(auto_repaint=True, concept=Path(args.concept).name, subject=args.subject,
                      cn_strength=args.cn_strength, ip_weight=args.ip_weight)
    meta = build_render_meta(mode="finalize-texture", brand=args.brand, seed=seed, template=template.name,
                             params=params,
                             outputs=[p.name for p in outs], source=Path(mesh).name,
                             blender_version=manifest.get("blender_version"),
                             timestamp=datetime.datetime.now().isoformat(timespec="seconds"),
                             pipeline_git_sha=git_provenance(repo_root))
    write_sidecar(routed_glb, meta)
    for p in outs:
        print(f"output -> {p}")
