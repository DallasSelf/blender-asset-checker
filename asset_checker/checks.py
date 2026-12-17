"""Core checks for AI-generated (or any) mesh assets.

Every check works on one mesh object and returns plain data, so the same
code runs from the UI panel, the batch-folder operator, or a command line.
"""

import math

import bmesh
import numpy as np

PASS, WARN, FAIL = "PASS", "WARN", "FAIL"
_RANK = {PASS: 0, WARN: 1, FAIL: 2}


def worst(statuses):
    """Return the most severe status in a list."""
    return max(statuses, key=lambda s: _RANK[s]) if statuses else PASS


def _result(name, status, detail, count=0):
    return {"check": name, "status": status, "detail": detail, "count": count}


# ---------------------------------------------------------------- geometry

def check_geometry(bm):
    """Holes, non-manifold edges, loose parts, degenerate faces, winding."""
    out = []

    boundary = [e for e in bm.edges if e.is_boundary]
    out.append(_result(
        "Open edges (holes)",
        WARN if boundary else PASS,
        f"{len(boundary)} edges on an open border" if boundary else "Mesh is closed",
        len(boundary)))

    # Edges shared by 3+ faces: the classic "this can't exist in real life" case.
    nonmanifold = [e for e in bm.edges if len(e.link_faces) > 2]
    out.append(_result(
        "Non-manifold edges",
        FAIL if nonmanifold else PASS,
        f"{len(nonmanifold)} edges shared by more than two faces" if nonmanifold else "None",
        len(nonmanifold)))

    loose_v = [v for v in bm.verts if not v.link_edges]
    loose_e = [e for e in bm.edges if not e.link_faces]
    n_loose = len(loose_v) + len(loose_e)
    out.append(_result(
        "Loose geometry",
        WARN if n_loose else PASS,
        f"{len(loose_v)} loose verts, {len(loose_e)} loose edges" if n_loose else "None",
        n_loose))

    tiny = [f for f in bm.faces if f.calc_area() < 1e-10]
    out.append(_result(
        "Zero-area faces",
        WARN if tiny else PASS,
        f"{len(tiny)} faces with no area" if tiny else "None",
        len(tiny)))

    # Inconsistent normals: two faces sharing an edge should walk it in
    # opposite directions. If they walk it the same way, one face is flipped.
    flipped_edges = 0
    for e in bm.edges:
        if len(e.link_loops) == 2:
            a, b = e.link_loops
            if a.vert == b.vert:
                flipped_edges += 1
    out.append(_result(
        "Inconsistent normals",
        FAIL if flipped_edges else PASS,
        f"{flipped_edges} edges between faces facing opposite ways" if flipped_edges
        else "Normals are consistent",
        flipped_edges))

    return out


def check_topology(bm):
    """Tri / quad / n-gon mix. Informational, with a warning for n-gons."""
    tris = quads = ngons = 0
    for f in bm.faces:
        n = len(f.verts)
        if n == 3:
            tris += 1
        elif n == 4:
            quads += 1
        else:
            ngons += 1
    total = max(len(bm.faces), 1)
    detail = (f"{len(bm.faces):,} faces: {quads / total:.0%} quads, "
              f"{tris / total:.0%} tris, {ngons} n-gons")
    status = WARN if ngons else PASS
    res = _result("Face types", status, detail, ngons)
    res["stats"] = {"faces": len(bm.faces), "tris": tris, "quads": quads, "ngons": ngons}
    return [res]


# ---------------------------------------------------------------------- UVs

def _uv_triangles(bm, uv_layer):
    """Return (uv_tris [N,3,2], xyz_tris [N,3,3]) for every loop triangle."""
    looptris = bm.calc_loop_triangles()
    uv = np.array([[l[uv_layer].uv[:] for l in tri] for tri in looptris], dtype=np.float64)
    xyz = np.array([[l.vert.co[:] for l in tri] for tri in looptris], dtype=np.float64)
    return uv.reshape(-1, 3, 2), xyz.reshape(-1, 3, 3)


def _tri_area_2d(t):
    return 0.5 * ((t[:, 1, 0] - t[:, 0, 0]) * (t[:, 2, 1] - t[:, 0, 1])
                  - (t[:, 2, 0] - t[:, 0, 0]) * (t[:, 1, 1] - t[:, 0, 1]))


def _tri_area_3d(t):
    return 0.5 * np.linalg.norm(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), axis=1)


def _uv_overlap_fraction(uv, res):
    """Rasterize UV triangles onto a res x res grid (sampling cell centers)
    and return the share of covered cells hit by more than one triangle.
    In a clean layout every cell center lies in at most one triangle."""
    uv = np.clip(uv, 0.0, 1.0) * res
    lo = np.floor(uv.min(axis=1) - 0.5).astype(int).clip(0, res - 1)
    hi = np.ceil(uv.max(axis=1) - 0.5).astype(int).clip(0, res - 1)
    w = hi[:, 0] - lo[:, 0] + 1
    h = hi[:, 1] - lo[:, 1] + 1
    n_cells = w * h
    keep = n_cells < res * res // 4          # skip absurdly large tris
    tri_idx = np.repeat(np.nonzero(keep)[0], n_cells[keep])
    if tri_idx.size == 0:
        return 0.0
    start = np.repeat(np.cumsum(n_cells[keep]) - n_cells[keep], n_cells[keep])
    local = np.arange(tri_idx.size) - start
    cx = lo[tri_idx, 0] + local % w[tri_idx]
    cy = lo[tri_idx, 1] + local // w[tri_idx]
    # Sample slightly off-center so cell centers never sit exactly on a
    # shared triangle edge (which would count as a false overlap).
    px, py = cx + 0.5137, cy + 0.4729

    a, b, c = uv[tri_idx, 0], uv[tri_idx, 1], uv[tri_idx, 2]
    d1 = (px - b[:, 0]) * (a[:, 1] - b[:, 1]) - (a[:, 0] - b[:, 0]) * (py - b[:, 1])
    d2 = (px - c[:, 0]) * (b[:, 1] - c[:, 1]) - (b[:, 0] - c[:, 0]) * (py - c[:, 1])
    d3 = (px - a[:, 0]) * (c[:, 1] - a[:, 1]) - (c[:, 0] - a[:, 0]) * (py - a[:, 1])
    neg = (d1 < 0) | (d2 < 0) | (d3 < 0)
    pos = (d1 > 0) | (d2 > 0) | (d3 > 0)
    inside = ~(neg & pos)

    grid = np.zeros(res * res, dtype=np.int32)
    np.add.at(grid, (cy[inside] * res + cx[inside]), 1)
    covered = np.count_nonzero(grid)
    return float(np.count_nonzero(grid > 1)) / covered if covered else 0.0


def check_uvs(bm, mesh, stretch_limit=2.0, overlap_res=512):
    """Missing UVs, overlaps, stretching, and UVs outside 0-1."""
    if not mesh.uv_layers:
        return [_result("UV map", FAIL, "No UV map", 1)]
    uv_layer = bm.loops.layers.uv.active or bm.loops.layers.uv[0]
    out = [_result("UV map", PASS, f"Using '{mesh.uv_layers.active.name}'")]

    uv, xyz = _uv_triangles(bm, uv_layer)
    if len(uv) == 0:
        return out

    uv_area = np.abs(_tri_area_2d(uv))
    xyz_area = _tri_area_3d(xyz)

    # Zero-size UV faces: geometry that got no texture space at all.
    collapsed = int(np.count_nonzero((uv_area < 1e-12) & (xyz_area > 1e-10)))
    if collapsed:
        out.append(_result("Collapsed UVs", WARN,
                           f"{collapsed} triangles have no UV area", collapsed))

    # Overlap
    frac = _uv_overlap_fraction(uv, overlap_res)
    status = FAIL if frac > 0.05 else WARN if frac > 0.005 else PASS
    out.append(_result("UV overlap", status,
                       f"{frac:.1%} of used UV space is shared by more than one face", round(frac, 4)))

    # Stretch: compare each triangle's texture density (UV area / 3D area)
    # with the mesh's overall density. Far off in either direction = stretched
    # or squashed texture.
    valid = (xyz_area > 1e-10) & (uv_area > 1e-12)
    if valid.any():
        density = uv_area[valid] / xyz_area[valid]
        overall = uv_area[valid].sum() / xyz_area[valid].sum()
        ratio = density / overall
        bad = (ratio > stretch_limit ** 2) | (ratio < 1.0 / stretch_limit ** 2)
        bad_share = float(xyz_area[valid][bad].sum() / xyz_area[valid].sum())
        status = FAIL if bad_share > 0.10 else WARN if bad_share > 0.02 else PASS
        out.append(_result(
            "UV stretch", status,
            f"{bad_share:.1%} of the surface has texel density off by more than {stretch_limit:g}x",
            round(bad_share, 4)))

    outside = int(np.count_nonzero((uv < -1e-4) | (uv > 1 + 1e-4)))
    if outside:
        out.append(_result("UVs outside 0-1", WARN,
                           "Some UVs fall outside 0-1 (fine for tiling or UDIMs, a problem otherwise)",
                           outside))
    return out


# ------------------------------------------------------- transform & scale

def check_transform(obj, size_min=0.01, size_max=500.0):
    out = []
    s = obj.scale
    if any(abs(v - 1.0) > 1e-4 for v in s):
        out.append(_result("Unapplied scale", WARN,
                           f"Scale is ({s.x:.3g}, {s.y:.3g}, {s.z:.3g}). Apply it before export", 1))
    else:
        out.append(_result("Unapplied scale", PASS, "Scale is 1"))

    r = obj.rotation_euler
    if any(abs(v) > 1e-4 for v in r):
        out.append(_result("Unapplied rotation", WARN,
                           "Object has rotation that isn't applied", 1))

    if any(v < 0 for v in s):
        out.append(_result("Negative scale", FAIL,
                           "Negative scale flips normals on export", 1))

    d = obj.dimensions
    biggest = max(d)
    status = WARN if (biggest < size_min or biggest > size_max) else PASS
    out.append(_result(
        "Real-world size", status,
        f"{d.x:.3g} x {d.y:.3g} x {d.z:.3g} m"
        + ("  (check units: this is unusually small or large)" if status == WARN else ""),
        round(biggest, 4)))
    return out


def check_materials(obj):
    mats = [s.material for s in obj.material_slots if s.material]
    if not mats:
        return [_result("Materials", WARN, "No material assigned", 1)]
    import os
    import bpy
    missing = []
    for m in mats:
        if m.node_tree:
            for n in m.node_tree.nodes:
                if n.type != "TEX_IMAGE":
                    continue
                img = n.image
                if img is None:
                    missing.append(f"{m.name}/{n.name} (no image)")
                elif (img.source == "FILE" and not img.packed_file
                      and not os.path.exists(bpy.path.abspath(img.filepath))):
                    missing.append(f"{m.name}/{img.name} (file not found)")
    if missing:
        return [_result("Materials", WARN,
                        f"{len(mats)} material(s); texture problems: {', '.join(missing[:3])}",
                        len(missing))]
    return [_result("Materials", PASS, f"{len(mats)} material(s)")]


# ------------------------------------------------------------- run it all

def check_object(obj, stretch_limit=2.0, overlap_res=512):
    """Run every check on one mesh object. Uses the evaluated mesh, so
    modifiers are included, and leaves the original untouched."""
    import bpy
    depsgraph = bpy.context.evaluated_depsgraph_get()
    eval_obj = obj.evaluated_get(depsgraph)
    mesh = eval_obj.to_mesh()
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        results = []
        results += check_geometry(bm)
        results += check_topology(bm)
        results += check_uvs(bm, mesh, stretch_limit, overlap_res)
    finally:
        bm.free()
        eval_obj.to_mesh_clear()
    results += check_transform(obj)
    results += check_materials(obj)
    return {
        "object": obj.name,
        "status": worst([r["status"] for r in results]),
        "results": results,
    }


def report_to_markdown(reports, title="Asset check"):
    lines = [f"# {title}", ""]
    for rep in reports:
        lines.append(f"## {rep['object']}: {rep['status']}")
        lines.append("")
        lines.append("| Check | Result | Detail |")
        lines.append("|---|---|---|")
        for r in rep["results"]:
            lines.append(f"| {r['check']} | {r['status']} | {r['detail']} |")
        lines.append("")
    return "\n".join(lines)
