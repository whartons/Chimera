"""`--solid` on ComfyUI's core RemeshMesh solid mode: the graph, the GLB round trip, the results it refuses, and the
fall-back to the CPU (solidify.py)."""
import argparse
import io
import json
import urllib.error
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("scipy")

import scripts.brandkit.dcc_cli as G   # noqa: E402
from scripts.brandkit import comfy, comfy_solid as cs   # noqa: E402
from scripts.brandkit.printcheck import read_stl, write_stl   # noqa: E402


def _box(size, inward=False):
    v = np.array([[x, y, z] for x in (0, 1) for y in (0, 1) for z in (0, 1)], float) * size
    quads = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    t = np.array([v[list(c)] for a, b, d, e in quads for c in ((a, b, d), (a, d, e))])
    return t[:, ::-1] if inward else t


INFO = {k: {} for k in cs._NODES} | {"RemeshMesh": {"input": {"required": {"sign_mode": ["COMFY_DYNAMICCOMBO_V3", {
    "options": [{"key": "udf"}, {"key": "solid"}]}]}}}}


class _Client:
    base = "http://127.0.0.1:1"

    def __init__(self, result=None, info=INFO, fail=None):
        self.result, self.info, self.fail, self.wf = result, info, fail, None

    def object_info(self):
        return self.info

    def upload_temp(self, path):
        self.sent = cs.read_glb(Path(path).read_bytes())
        return "raw (1).glb"

    def queue_prompt(self, wf):
        self.wf = wf
        if self.fail:
            raise self.fail
        return "id"

    def wait(self, pid, **kw):
        return {}

    def output_filenames(self, pid, history=None):
        return [("preview.glb", "", "temp")] if self.result is not None else []

    def download(self, name, subfolder, type):
        assert (name, type) == ("preview.glb", "temp")
        return self.result


def _glb(tmp_path, tris):
    return cs.write_glb(tris.reshape(-1, 3), np.arange(len(tris) * 3).reshape(-1, 3), tmp_path / "r.glb").read_bytes()


def _run(tmp_path, client, **kw):
    write_stl(tmp_path / "raw.stl", _box(40.0))
    return cs.solid_file(client, tmp_path / "raw.stl", tmp_path / "solid.stl", **kw)


def test_a_solid_comes_back_in_mm_through_the_temp_folder(tmp_path):
    c = _Client(_glb(tmp_path, _box(40.0)))
    info = _run(tmp_path, c, target_tris=2_000_000)
    assert info["engine"] == "comfyui" and info["volume_cm3"] == pytest.approx(64.0)
    assert np.ptp(read_stl(tmp_path / "solid.stl").reshape(-1, 3), axis=0) == pytest.approx([40, 40, 40])
    verts, faces = c.sent                                       # welded: 8 corners, not 36
    assert verts.shape == (8, 3) and faces.shape == (12, 3)
    assert c.wf["1"]["inputs"]["model_file"] == "raw (1).glb [temp]"
    assert c.wf["3"]["inputs"]["sign_mode"] == "solid"
    assert c.wf["4"]["inputs"]["target_face_count"] == 2_000_000    # never fewer than --target-tris
    assert not {"SaveGLB", "Save3DAdvanced"} & {n["class_type"] for n in c.wf.values()}


@pytest.mark.parametrize("client, why", [
    (dict(info={}), "no solid remesh"),
    (dict(info=INFO | {"RemeshMesh": {"input": {"sign_mode": ["udf", "sdf"]}}}), "no solid remesh"),
    (dict(fail=RuntimeError("out of memory")), "out of memory"),
    (dict(fail=urllib.error.URLError("refused")), "isn't answering"),
    (dict(fail=TimeoutError("did not finish")), "did not finish"),
    (dict(result=None), "no mesh"),
])
def test_anything_comfyui_cant_do_is_solid_unavailable(tmp_path, client, why):
    with pytest.raises(cs.SolidUnavailable, match=why):
        _run(tmp_path, _Client(**client))
    assert not (tmp_path / "solid.stl").exists()


def test_a_thin_or_hollow_shell_is_refused(tmp_path):
    # a box without a lid came back as a closed skin 0.1 mm thick, and the print check calls that SOLID (2026-12-24)
    skin = _box(np.array([40.0, 40.0, 0.1]))
    hollow = np.concatenate([_box(40.0), _box(39.0, inward=True) + 0.5])
    for bad in (np.concatenate([skin, skin + [0, 0, 39.9]]), hollow):
        with pytest.raises(cs.SolidUnavailable, match="thin shell"):
            _run(tmp_path, _Client(_glb(tmp_path, bad)))


def test_client_temp_upload_and_download(monkeypatch, tmp_path):
    seen = []

    def urlopen(req, timeout=None):
        seen.append(req)
        return io.BytesIO(b"glb" if isinstance(req, str) else b'{"name": "a (1).glb", "subfolder": ""}')
    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    (tmp_path / "a.glb").write_bytes(b"x")
    c = comfy.ComfyClient("http://h:1")
    assert c.upload_temp(tmp_path / "a.glb") == "a (1).glb" and b'name="type"\r\n\r\ntemp\r\n' in seen[0].data
    assert c.download("a b.glb", "", "temp") == b"glb"
    assert seen[1] == "http://h:1/api/view?filename=a+b.glb&subfolder=&type=temp"


class _Cpu:
    @staticmethod
    def solidify_file(src, dst):
        return {"close_mm": 1.6, "volume_cm3": 64.0}


@pytest.mark.parametrize("engine, works, used", [("auto", True, "comfyui"), ("auto", False, "cpu"),
                                                 ("comfy", True, "comfyui"), ("cpu", True, "cpu")])
def test_the_engine_choice_and_its_fall_back(monkeypatch, capsys, engine, works, used):
    def solid_file(client, src, dst, *, target_tris):
        if engine == "cpu":
            pytest.fail("--solid-engine cpu must not call ComfyUI")
        if not works:
            raise cs.SolidUnavailable("not running")
        return {"engine": "comfyui", "seconds": 12.0, "volume_cm3": 64.0}
    monkeypatch.setattr(cs, "solid_file", solid_file)
    args = argparse.Namespace(solid_engine=engine, comfy_url="http://h:1", target_tris=200000)
    assert G._make_solid(args, _Cpu, "a", "b")["engine"] == used
    assert ("not running" in capsys.readouterr().err) is (not works)


def test_comfy_only_reports_instead_of_falling_back(monkeypatch):
    def solid_file(*a, **k):
        raise cs.SolidUnavailable("not running")
    monkeypatch.setattr(cs, "solid_file", solid_file)
    args = argparse.Namespace(solid_engine="comfy", comfy_url=None, target_tris=200000)
    with pytest.raises(ValueError, match="not running.*--solid-engine cpu"):
        G._make_solid(args, _Cpu, "a", "b")


def test_the_info_is_json(tmp_path):
    json.dumps(_run(tmp_path, _Client(_glb(tmp_path, _box(40.0)))))
