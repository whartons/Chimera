"""Scaffold a new brand from brands/_template/ and lint a brand.yaml + its referenced assets.

new_brand / lint_brand are reusable library functions (no printing); print_lint renders the
lint checklist to stdout in ASCII (Windows cp1252) and returns the fail count for the exit code.
"""
from __future__ import annotations
import re, shutil
from pathlib import Path
import yaml

from .manifest import load_manifest, ManifestError
from .nodes import model_file
from .outputs import brand_name_ok

_LEVEL_MARK = {"ok": "[ok]  ", "warn": "[warn]", "fail": "[FAIL]", "info": "[info]"}


def new_brand(repo_root, name) -> Path:
    """Copy brands/_template/ to brands/<name>/ (a sub-brand `family/name` to brands/family/name/, making the
    family folder if it's new), refuse if it exists, seed the name: field."""
    if not brand_name_ok(name):
        raise ValueError(f"invalid brand name {name!r}: use a simple folder-safe name, or family/name for a "
                         "sub-brand (none of <>:\"\\|?*)")
    src = Path(repo_root) / "brands" / "_template"
    if not src.is_dir():
        raise FileNotFoundError(f"template not found: {src}")
    dest = Path(repo_root) / "brands" / name
    if dest.exists():
        raise FileExistsError(f"brand already exists: {dest}")
    shutil.copytree(src, dest)
    try:
        yaml_path = dest / "brand.yaml"
        text = yaml_path.read_text(encoding="utf-8")
        # YAML's own double-quoted form (escapes and all), so any name the check lets through reads back as
        # itself; a function replacement, so re.sub doesn't read a backslash in it as a group reference
        quoted = yaml.safe_dump(str(name), default_style='"', allow_unicode=True, width=10**9).strip()
        text = re.sub(r'(?m)^name:.*$', lambda _m: f"name: {quoted}", text, count=1)
        yaml_path.write_text(text, encoding="utf-8")
    except Exception:
        shutil.rmtree(dest, ignore_errors=True)
        raise
    return dest


def lint_brand(repo_root, brand, manifest=None) -> list[tuple[str, str]]:
    """Validate brands/<brand>/brand.yaml and check referenced assets. Returns a checklist of
    (level, message) where level in {ok, warn, fail, info}. Reads files; never prints.
    Pass an already-loaded `manifest` to skip re-parsing brand.yaml (doctor shares its load)."""
    brand_dir = Path(repo_root) / "brands" / brand
    yaml_path = brand_dir / "brand.yaml"
    if manifest is not None:
        m = manifest
    else:
        try:
            m = load_manifest(yaml_path)
        except ManifestError as e:
            return [("fail", f"brand.yaml did not load: {e}")]

    out: list[tuple[str, str]] = [("ok", f"brand.yaml loaded (name: {m.name!r})")]

    if m.name.strip().lower() == "your brand":
        out.append(("warn", "name is still the template placeholder 'Your Brand'"))

    if model_file(m.defaults.model).startswith(("qwen_image", "ming_image", "z_image", "flux2")):
        out.append(("ok", f"defaults.model family recognized ({m.defaults.model})"))
    else:
        out.append(("warn", f"defaults.model {m.defaults.model!r} doesn't match a known image "
                            "family (qwen_image*/ming_image*/z_image*/flux2*); it will be treated as FLUX.2 - typo?"))

    if m.logo.default:
        logo = brand_dir / "logos" / m.logo.default.split("/")[-1]
        if logo.exists():
            out.append(("ok", f"logo.default present: logos/{logo.name}"))
        else:
            out.append(("fail", f"logo.default set but missing: {logo}"))
    else:
        out.append(("info", "no logo.default - logo-overlay mode & --watermark unavailable"))

    if m.watermark.enabled_default and not m.logo.default:
        out.append(("warn", "watermark.enabled_default is true but no logo.default is set"))

    if m.lora.file:
        out.append(("info", f"brand LoRA configured: {m.lora.file.split('/')[-1]} "
                            "(must be installed in ComfyUI models/loras/)"))

    return out


def print_lint(brand, results) -> int:
    """Print the lint checklist (ASCII only) and return the number of 'fail' entries."""
    fails = sum(1 for lvl, _ in results if lvl == "fail")
    warns = sum(1 for lvl, _ in results if lvl == "warn")
    print(f"lint: brands/{brand}")
    for lvl, msg in results:
        print(f"  {_LEVEL_MARK.get(lvl, '[?]   ')} {msg}")
    print(f"  -> {fails} fail, {warns} warn")
    return fails
