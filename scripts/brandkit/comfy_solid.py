"""`render --mode finish --solid` on ComfyUI: core RemeshMesh's "solid" mode (a graph cut between inside and outside)
rebuilds a thin, double-sided AI mesh as one closed solid in seconds on the GPU, where solidify.py takes minutes on
the CPU. No model files. In the 2026-12-24 comparison (four TRELLIS.2 / Pixal3D meshes) it closed every one and kept
finer creases. Everything goes through ComfyUI's temp folder, so nothing piles up in its input or output folder.
Raises SolidUnavailable for anything that should send the caller to solidify.py instead."""
from __future__ import annotations
import json
import struct
import time
import urllib.error
from pathlib import Path

import numpy as np

from .memguard import MemoryGuardError, ensure_room
from .printcheck import check, read_stl, write_stl

RESOLUTION = 768          # voxels along the longest side; solidify.py's grid is 762
BAND = 2.5                # closing radius in voxels
FILL = 20.0               # how readily an opening is lidded: 0 puts a lid on a cup
SMOOTH = 2                # Taubin passes over the voxel steps
MIN_WALL = 3              # voxels: a result whose typical wall is thinner is an unsealed shell, not a solid
MIN_TRIS = 800_000        # reduced to this on the GPU; Blender's finish takes it to --target-tris
_NODES = ("Load3DAdvanced", "Get3DComponents", "RemeshMesh", "DecimateMesh", "MeshToFile3D", "Preview3DAdvanced")


class SolidUnavailable(RuntimeError):
    """ComfyUI can't make this solid (not running, too old, out of memory, a bad result): use the CPU."""


def write_glb(verts, faces, path):
    """A minimal GLB (positions + indices), what Load3DAdvanced reads."""
    v, f = np.asarray(verts, "<f4"), np.asarray(faces, "<u4")
    blob = v.tobytes() + f.tobytes()
    head = json.dumps({
        "asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": len(v), "type": "VEC3",
                       "min": v.min(0).tolist(), "max": v.max(0).tolist()},
                      {"bufferView": 1, "componentType": 5125, "count": f.size, "type": "SCALAR"}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": v.nbytes},
                        {"buffer": 0, "byteOffset": v.nbytes, "byteLength": f.nbytes}],
        "buffers": [{"byteLength": len(blob)}]}).encode()
    head += b" " * (-len(head) % 4)
    Path(path).write_bytes(struct.pack("<4sII", b"glTF", 2, 28 + len(head) + len(blob))
                           + struct.pack("<I4s", len(head), b"JSON") + head
                           + struct.pack("<I4s", len(blob), b"BIN\0") + blob)
    return Path(path)


def read_glb(data: bytes):
    """(V, 3) vertices and (F, 3) faces of ComfyUI's one-part GLB (numpy: mesh.read_glb_mesh builds a Python tuple
    per vertex)."""
    if data[:4] != b"glTF":
        raise ValueError("not a GLB")
    n = struct.unpack_from("<I", data, 12)[0]
    g, start = json.loads(data[20:20 + n]), 28 + n
    prim = g["meshes"][0]["primitives"][0]

    def read(i, dtype, width):
        a = g["accessors"][i]
        at = start + g["bufferViews"][a["bufferView"]].get("byteOffset", 0) + a.get("byteOffset", 0)
        return np.frombuffer(data, dtype, a["count"] * width, at)

    kind = {5121: "u1", 5123: "<u2", 5125: "<u4"}[g["accessors"][prim["indices"]]["componentType"]]
    return read(prim["attributes"]["POSITION"], "<f4", 3).reshape(-1, 3), read(prim["indices"], kind, 1).reshape(-1, 3)


def graph(name, target_tris=0):
    """The ComfyUI graph for the uploaded temp file `name`."""
    def n(kind, **inputs):
        return {"class_type": kind, "inputs": inputs}
    return {
        "1": n("Load3DAdvanced", model_file=f"{name} [temp]", viewport_state="", width=512, height=512),
        "2": n("Get3DComponents", model_3d=["1", 0]),
        "3": n("RemeshMesh", mesh=["2", 0], resolution=RESOLUTION, sign_mode="solid", band=BAND, project_back=0.0,
               fix_poles=False, smooth_iters=SMOOTH, drop_small_components=0.01, precluster_max_verts=20_000_000,
               **{"sign_mode.fill": FILL, "sign_mode.qef": False}),
        "4": n("DecimateMesh", mesh=["3", 0], target_face_count=max(MIN_TRIS, int(target_tris)),
               placement_mode="midpoint"),
        "5": n("MeshToFile3D", mesh=["4", 0]),
        "6": n("Preview3DAdvanced", model_3d=["5", 0], viewport_state="", width=512, height=512)}


def supported(info) -> bool:
    """Whether this ComfyUI has every node, with RemeshMesh's solid mode (`info` is /object_info)."""
    return all(k in info for k in _NODES) and '"solid"' in json.dumps(info["RemeshMesh"].get("input", {}))


def solid_file(client, src, dst, *, target_tris=0, timeout=300) -> dict:
    """STL (mm) -> one solid as STL (mm), like solidify.solidify_file."""
    start = time.time()
    try:
        if not supported(client.object_info()):
            raise SolidUnavailable("this ComfyUI has no solid remesh (it is core since 0.42)")
        tris = read_stl(src)
        if not len(tris):
            raise ValueError("no triangles to solidify: the mesh is empty")
        pts, faces = np.unique(tris.reshape(-1, 3).astype("<f4"), axis=0, return_inverse=True)
        glb = write_glb(pts, faces.reshape(-1, 3), Path(dst).with_suffix(".in.glb"))
        wf = graph(client.upload_temp(glb), target_tris)
        ensure_room(client, wf)
        pid = client.queue_prompt(wf)
        files = client.output_filenames(pid, client.wait(pid, poll=0.5, max_wait=timeout))
        if not files:
            raise SolidUnavailable("ComfyUI returned no mesh")
        v, f = read_glb(client.download(*files[0]))
    except (OSError, RuntimeError, MemoryGuardError) as e:
        if isinstance(e, SolidUnavailable):
            raise
        if isinstance(e, urllib.error.URLError) and not isinstance(e, urllib.error.HTTPError):
            raise SolidUnavailable("ComfyUI isn't answering; is it running?") from e
        raise SolidUnavailable(" ".join(str(e).split())[:200]) from e
    if not len(f):
        raise SolidUnavailable("ComfyUI found no closed volume")
    out = v[f]
    report = check(out)
    # a surface with a large opening has no inside for the cut to keep: it comes back as a closed skin a voxel or so
    # thick, which reads SOLID (rays only meet material). solidify.py seals such leaks
    wall = report["median_inside_run"]
    if report["verdict"] == "HOLLOW" or wall is None or wall < MIN_WALL * max(report["size"]) / RESOLUTION:
        raise SolidUnavailable("the mesh has openings too large for it, so its result is a thin shell")
    write_stl(dst, out, header=b"chimera comfy solid (mm)")
    return {"engine": "comfyui", "resolution": RESOLUTION, "input_faces": int(len(tris)), "faces": int(len(f)),
            "volume_cm3": report["volume_cm3"], "seconds": round(time.time() - start, 1)}
