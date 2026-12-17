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

def weld_copy(bm, rel_dist=1e-5):
    """Return (copy of bm with coincident vertices merged, number merged).

    glTF files (and often FBX/OBJ) split vertices along UV seams and hard
    edges, so one closed surface arrives as separate patches. The edge and
    normal checks need those patches joined again, so they run on a welded
    copy. The merge distance scales with the mesh: rel_dist times the
    bounding-box diagonal (0.01 mm on a 1 m model). UVs live on face
    corners, so welding keeps them."""
    welded = bm.copy()
    if not welded.verts:
        return welded, 0
    co = np.array([v.co[:] for v in welded.verts])
    dist = rel_dist * float(np.linalg.norm(co.max(axis=0) - co.min(axis=0)))
    before = len(welded.verts)
    bmesh.ops.remove_doubles(welded, verts=list(welded.verts), dist=dist)
    return welded, before - len(welded.verts)


def _piece_labels(bm):
    """Split a mesh into its separate pieces: the parts Blender's Separate >
    By Loose Parts makes (parts touching at a single vertex count as one).
    Returns (label per vertex index, mask of vertices that belong to a face).
    Vertices in the same piece share a label.

    Works on all edges at once in numpy: each pass hooks every piece onto the
    lowest-numbered piece it touches, then follows the hooks to the end. A
    few passes are enough even for millions of vertices, where a walk from
    face to face in Python would take far longer."""
    bm.verts.index_update()
    n = len(bm.verts)
    ev = np.array([(e.verts[0].index, e.verts[1].index) for e in bm.edges if e.link_faces],
                  dtype=np.int64).reshape(-1, 2)
    label = np.arange(n)
    a, b = ev[:, 0], ev[:, 1]
    while True:
        la, lb = label[a], label[b]
        apart = la != lb
        if not apart.any():
            break
        np.minimum.at(label, np.maximum(la, lb)[apart], np.minimum(la, lb)[apart])
        while True:                          # follow the hooks until each points at its piece's root
            nxt = label[label]
            if np.array_equal(nxt, label):
                break
            label = nxt
    in_face = np.zeros(n, dtype=bool)
    in_face[ev.ravel()] = True
    return label, in_face


def check_geometry(bm, area_bm=None):
    """Holes, separate pieces, non-manifold edges, loose verts/edges,
    zero-area faces, winding.

    Pass the welded mesh as bm. Zero-area faces are counted on area_bm (the
    unwelded mesh) when given, because welding deletes faces whose corners
    sit on the same spot, which are exactly the zero-area ones."""
    out = []

    # Separate pieces: AI characters often come as a body plus many loose
    # accessories (pouches, headset parts ...), each an open shell. Telling
    # which open edges are on the main piece separates holes in the body from
    # the normal borders of those accessories.
    label, in_face = _piece_labels(bm)
    sizes = np.bincount(label[in_face], minlength=len(label))
    n_pieces = int(np.count_nonzero(sizes))
    main = int(sizes.argmax()) if n_pieces else -1

    boundary = [e for e in bm.edges if e.is_boundary]
    detail = f"{len(boundary)} edges on an open border" if boundary else "Mesh is closed"
    if boundary and n_pieces > 1:
        on_main = sum(1 for e in boundary if label[e.verts[0].index] == main)
        open_others = len({int(label[e.verts[0].index]) for e in boundary} - {main})
        others = f"{open_others} of the {n_pieces - 1} other pieces"
        if on_main == len(boundary):
            detail += ", all on the largest piece"
        elif on_main == 0:
            detail += f", all on {others} (the largest piece is closed)"
        else:
            detail += f": {on_main} on the largest piece, {len(boundary) - on_main} on {others}"
    out.append(_result("Open edges (holes)", WARN if boundary else PASS, detail, len(boundary)))

    if n_pieces > 1:
        rest = int(in_face.sum()) - int(sizes[main])
        who = "the other has" if n_pieces == 2 else f"the {n_pieces - 1:,} others have"
        detail = (f"{n_pieces:,} separate pieces: the largest has {int(sizes[main]):,} vertices, "
                  f"{who} {rest:,}")
    else:
        detail = "One connected piece"
    out.append(_result("Separate pieces", PASS, detail, n_pieces))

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

    tiny = [f for f in (area_bm or bm).faces if f.calc_area() < 1e-10]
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


def check_topology(bm, max_tris=100_000):
    """Tri / quad / n-gon mix (a warning for n-gons), and the triangle count
    against a budget. Generators often deliver millions of triangles for a
    small prop. max_tris=0 turns the budget off."""
    tris = quads = ngons = 0
    n_tris = 0   # after triangulation: a face with n corners makes n - 2 triangles
    for f in bm.faces:
        n = len(f.verts)
        n_tris += n - 2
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
    out = [res]

    if max_tris and n_tris > max_tris:
        out.append(_result("Triangle count", WARN,
                           f"{n_tris:,} triangles: {n_tris / max_tris:.3g}x the budget of {max_tris:,}",
                           n_tris))
    else:
        out.append(_result("Triangle count", PASS,
                           f"{n_tris:,} triangles" + (f" (budget {max_tris:,})" if max_tris else ""),
                           n_tris))
    return out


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


def _uv_overlap_fraction(uv, res, max_cells=2_000_000):
    """Rasterize UV triangles onto a res x res grid over the 0-1 tile and
    return the share of covered cells hit by more than one triangle.
    In a clean layout every cell lies in at most one triangle.

    Only the 0-1 tile is checked: the parts of triangles outside it are left
    out (clamping them onto the border counted as false overlap). Triangles
    of every size are checked; they are processed in chunks of about
    `max_cells` grid cells (one big triangle in bands of rows), so memory
    stays bounded at any grid size."""
    uv = uv * res
    lo = np.floor(uv.min(axis=1) - 0.5).astype(int).clip(0, res - 1)
    hi = np.ceil(uv.max(axis=1) - 0.5).astype(int).clip(0, res - 1)
    w = hi[:, 0] - lo[:, 0] + 1
    n_cells = w * (hi[:, 1] - lo[:, 1] + 1)

    grid = np.zeros(res * res, dtype=np.int32)
    ends = np.cumsum(n_cells)
    first = 0
    while first < len(uv):
        done = ends[first - 1] if first else 0
        # Take triangles until the chunk reaches max_cells (always at least one).
        last = max(int(np.searchsorted(ends, done + max_cells, side="right")), first + 1)
        if n_cells[first] > max_cells:
            # One triangle bigger than the whole budget: do its box in bands of rows.
            rows = max(1, max_cells // int(w[first]))
            for y in range(lo[first, 1], hi[first, 1] + 1, rows):
                band = min(rows, hi[first, 1] - y + 1)
                _rasterize(uv[first:first + 1], np.array([[lo[first, 0], y]]), w[first:first + 1],
                           w[first:first + 1] * band, grid, res)
            last = first + 1
        else:
            _rasterize(uv[first:last], lo[first:last], w[first:last], n_cells[first:last], grid, res)
        first = last
    covered = np.count_nonzero(grid)
    return float(np.count_nonzero(grid > 1)) / covered if covered else 0.0


def _rasterize(uv, lo, w, n_cells, grid, res):
    """Add 1 to every grid cell whose sample point lies inside a triangle."""
    tri_idx = np.repeat(np.arange(len(uv)), n_cells)
    start = np.repeat(np.cumsum(n_cells) - n_cells, n_cells)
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
    np.add.at(grid, cy[inside] * res + cx[inside], 1)


def _texture_res(obj, default=1024):
    """(Largest image texture side in obj's materials, True), or (default,
    False) when the materials use no image."""
    best = 0
    for slot in obj.material_slots:
        tree = slot.material.node_tree if slot.material else None
        for node in (tree.nodes if tree else []):
            if node.type == "TEX_IMAGE" and node.image:
                best = max(best, *node.image.size)
    return (best, True) if best else (default, False)


def _collapsed_uvs(collapsed, valid, uv_area, xyz_area, texture_res):
    """Triangles with no UV area get a single texel's color. That only shows
    when the triangle is bigger than one texel at the mesh's usual texel
    density, so the warning counts those. Dense AI meshes have many tiny
    slivers that collapse without any visible effect."""
    res, found = texture_res
    where = f"{res} px map" if found else f"no image texture, {res} px assumed"
    total = xyz_area.sum()
    n = int(collapsed.sum())
    share_all = float(xyz_area[collapsed].sum() / total)
    if valid.any():
        density = uv_area[valid].sum() / xyz_area[valid].sum()   # UV area per unit of surface
        texel = 1.0 / (density * res * res)                        # surface one texel covers
        visible = collapsed & (xyz_area > texel)
    else:
        visible = collapsed
    share_vis = float(xyz_area[visible].sum() / total)
    if share_vis > 0.01:
        return _result("Collapsed UVs", WARN,
                       f"{int(visible.sum()):,} triangles bigger than one texel have no UV area: "
                       f"{share_vis:.1%} of the surface ({where})", n)
    return _result("Collapsed UVs", PASS,
                   f"{n:,} triangles have no UV area ({share_all:.1%} of the surface); the ones bigger "
                   f"than one texel cover {share_vis:.2%} ({where})", n)


def check_uvs(bm, mesh, stretch_limit=2.0, overlap_res=512, texture_res=(1024, False)):
    """Missing UVs, collapsed UVs, overlaps, stretching, and UVs outside 0-1.
    texture_res is (pixels, found) from _texture_res()."""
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
    valid = (xyz_area > 1e-10) & (uv_area > 1e-12)
    collapsed = (uv_area < 1e-12) & (xyz_area > 1e-10)
    if collapsed.any():
        out.append(_collapsed_uvs(collapsed, valid, uv_area, xyz_area, texture_res))

    outside = int(np.count_nonzero((uv < -1e-4) | (uv > 1 + 1e-4)))

    # Overlap. Triangles with no UV area cover nothing, so they are left out
    # (otherwise many collapsed triangles on one spot look like an overlap).
    frac = _uv_overlap_fraction(uv[uv_area > 1e-12], overlap_res)
    status = FAIL if frac > 0.05 else WARN if frac > 0.005 else PASS
    out.append(_result("UV overlap", status,
                       f"{frac:.1%} of used UV space is shared by more than one face"
                       + (" (0-1 tile only)" if outside else ""), round(frac, 4)))

    # Stretch: compare each triangle's texture density (UV area / 3D area)
    # with the mesh's overall density. Far off in either direction = stretched
    # or squashed texture.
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

    if outside:
        out.append(_result("UVs outside 0-1", WARN,
                           "Some UVs fall outside 0-1 (fine for tiling or UDIMs, a problem otherwise)",
                           outside))
    return out


# ------------------------------------------------------- transform & scale

# How far the longest side may be from the expected size, as a factor either
# way. A first guess: it catches the 1 m that many generators scale every
# model to, for anything much smaller or bigger than that.
SIZE_TOLERANCE = 1.5


def check_transform(obj, size_min=0.01, size_max=500.0, expected_size=0.0):
    """Unapplied scale/rotation, negative scale, and real-world size. With an
    expected_size (longest side in m), the size is compared with it; without
    one, only sizes outside size_min..size_max are flagged."""
    out = []
    s = obj.scale
    if any(abs(v - 1.0) > 1e-4 for v in s):
        out.append(_result("Unapplied scale", WARN,
                           f"Scale is ({s.x:.3g}, {s.y:.3g}, {s.z:.3g}). Apply it before export", 1))
    else:
        out.append(_result("Unapplied scale", PASS, "Scale is 1"))

    angle = _rotation_angle(obj)
    if angle > 1e-4:
        out.append(_result("Unapplied rotation", WARN,
                           f"Object is rotated {math.degrees(angle):.3g} degrees and it isn't applied", 1))

    if any(v < 0 for v in s):
        out.append(_result("Negative scale", FAIL,
                           "Negative scale flips normals on export", 1))

    # Size in world space, so a scaled parent (common in imported hierarchies)
    # counts too. bound_box is in the object's own space, before any scale.
    bb = obj.bound_box
    world_scale = obj.matrix_world.to_scale()
    d = [abs((max(c[i] for c in bb) - min(c[i] for c in bb)) * world_scale[i]) for i in range(3)]
    biggest = max(d)
    dims = (f"{d[0]:.3g} x {d[1]:.3g} x {d[2]:.3g} m"
            + (" (with the parent's scale)" if obj.parent else ""))
    if expected_size > 0:
        ratio = biggest / expected_size
        off = ratio > SIZE_TOLERANCE or ratio < 1 / SIZE_TOLERANCE
        status = WARN if off else PASS
        detail = dims + (f": longest side is {ratio:.3g}x the expected {expected_size:g} m" if off
                         else f", close to the expected {expected_size:g} m")
    else:
        status = WARN if (biggest < size_min or biggest > size_max) else PASS
        detail = dims + ("  (check units: this is unusually small or large)" if status == WARN else "")
    out.append(_result("Real-world size", status, detail, round(biggest, 4)))
    return out


def _rotation_angle(obj):
    """The object's own rotation as one angle in radians, in any rotation
    mode. The glTF importer stores rotation as a quaternion, so reading
    rotation_euler alone misses it."""
    mode = obj.rotation_mode
    if mode == "QUATERNION":
        angle = obj.rotation_quaternion.angle
    elif mode == "AXIS_ANGLE":
        angle = abs(obj.rotation_axis_angle[0]) % (2 * math.pi)
    else:
        angle = obj.rotation_euler.to_quaternion().angle
    return min(angle, 2 * math.pi - angle)  # 350 degrees is a 10 degree turn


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


# The Principled BSDF inputs a PBR texture set feeds (input name, label).
_PBR_MAPS = (("Base Color", "base color"), ("Normal", "normal"),
             ("Roughness", "roughness"), ("Metallic", "metallic"))


def _images_feeding(socket):
    """Image textures that feed a shader input, following the links back
    through any nodes in between (Normal Map, Separate Color, Mix ...).
    Images inside node groups are not followed."""
    images, seen = [], set()
    stack = [link.from_node for link in socket.links]
    while stack:
        node = stack.pop()
        if node.as_pointer() in seen:
            continue
        seen.add(node.as_pointer())
        if node.type == "TEX_IMAGE":
            if node.image:
                images.append(node.image)
        else:
            stack += [link.from_node for inp in node.inputs for link in inp.links]
    return images


def check_texture_maps(obj):
    """Which texture maps feed each material's Principled BSDF: base color,
    normal, roughness, metallic. Generators sometimes deliver only the color,
    so every part (skin, cloth, metal) gets the same flat roughness and no
    surface detail. Warns when a material has a base color texture but
    neither a roughness nor a normal map, and when the Normal input is wired
    to a node (an empty Normal Map, say) that no texture feeds.
    No row for meshes whose materials have no Principled BSDF."""
    notes, warn = [], False
    for mat in dict.fromkeys(s.material for s in obj.material_slots if s.material):
        bsdfs = [n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"] if mat.node_tree else []
        if not bsdfs:
            continue
        imgs = {name: [im for b in bsdfs if b.inputs.get(name) for im in _images_feeding(b.inputs[name])]
                for name, _ in _PBR_MAPS}
        have = [label for name, label in _PBR_MAPS if imgs[name]]
        px = max((max(im.size) for ims in imgs.values() for im in ims), default=0)
        parts = [", ".join(have) + (f" ({px} px)" if px else "") if have else "no image textures"]
        fixed = [f"{label} {bsdfs[0].inputs[name].default_value:.3g}" for name, label in _PBR_MAPS[2:]
                 if bsdfs[0].inputs.get(name) and not bsdfs[0].inputs[name].is_linked]
        if fixed:
            verb = " are fixed values" if len(fixed) > 1 else " is a fixed value"
            parts.append(" and ".join(fixed) + verb)
        color_only = bool(imgs["Base Color"]) and not imgs["Roughness"] and not imgs["Normal"]
        empty_normal = any(b.inputs["Normal"].is_linked for b in bsdfs if b.inputs.get("Normal")) \
            and not imgs["Normal"]
        if color_only and have == ["base color"]:
            parts[0] = f"only a base color map ({px} px)"
        elif color_only:
            parts.append("no roughness or normal map")
        if empty_normal:
            parts.append("the Normal input is wired to a node with no texture")
        bad = color_only or empty_normal
        warn |= bad
        notes.append((not bad, f"{mat.name}: " + "; ".join(parts)))
    if not notes:
        return []
    notes.sort(key=lambda n: n[0])          # materials with problems first
    detail = ". ".join(text for _, text in notes[:3]) + (" ..." if len(notes) > 3 else "")
    return [_result("Texture maps", WARN if warn else PASS, detail,
                    sum(1 for ok, _ in notes if not ok))]


# --------------------------------------------------------------------- rig

def _flip_side(name):
    """The matching bone name on the other side, or `name` if it has no side.
    Blender's flip_name handles 'arm.L', 'Arm_L' and 'LeftHand'. This also
    handles a namespace prefix ('mixamorig:LeftArm', common on auto-rigs)
    and a side as its own word ('Bip01 L Thigh')."""
    import bpy
    flipped = bpy.utils.flip_name(name)
    if flipped != name:
        return flipped
    prefix, colon, base = name.rpartition(":")
    if colon and bpy.utils.flip_name(base) != base:
        return prefix + colon + bpy.utils.flip_name(base)
    words = name.split(" ")
    swap = {"L": "R", "R": "L", "l": "r", "r": "l"}
    for i, word in enumerate(words):
        if word in swap:
            words[i] = swap[word]
            return " ".join(words)
    return name


def _find_armature(obj):
    """(Armature modifier or None, armature object or None) for a mesh.
    A mesh can also be deformed by an armature parent with no modifier."""
    for mod in obj.modifiers:
        if mod.type == "ARMATURE":
            return mod, mod.object
    if obj.parent and obj.parent.type == "ARMATURE" and obj.parent_type == "ARMATURE":
        return None, obj.parent
    return None, None


def check_rig(obj, max_influences=4):
    """Skinning checks for a mesh deformed by an armature: the armature
    itself, vertices no bone moves, weights that don't add up to 1, too many
    bones per vertex, and left/right bones without a partner.
    Returns nothing for meshes without a rig."""
    mod, arm = _find_armature(obj)
    if mod is None and arm is None:
        return []
    if arm is None:
        return [_result("Armature", FAIL, "Armature modifier has no armature object set", 1)]

    deform = {b.name for b in arm.data.bones if b.use_deform}
    s = arm.scale
    scaled = any(abs(v - 1.0) > 1e-4 for v in s)
    out = []

    if mod is not None and not mod.use_vertex_groups:
        out.append(_result("Armature", WARN if scaled else PASS,
                           f"'{arm.name}' deforms by bone envelopes, not weights; weight checks skipped", 0))
        return out

    # Vertex group index -> bone name, for groups that drive a deform bone.
    # Other groups (masks, hair density ...) don't move the mesh.
    bone_of_group = {vg.index: vg.name for vg in obj.vertex_groups if vg.name in deform}
    unweighted = bad_sum = too_many = 0
    weighted_bones = set()
    for v in obj.data.vertices:
        weights = [(bone_of_group[g.group], g.weight) for g in v.groups
                   if g.group in bone_of_group and g.weight > 1e-6]
        if not weights:
            unweighted += 1
            continue
        weighted_bones.update(name for name, _ in weights)
        if abs(sum(w for _, w in weights) - 1.0) > 0.01:
            bad_sum += 1
        if len(weights) > max_influences:
            too_many += 1
    n_verts = max(len(obj.data.vertices), 1)

    unused = len(deform - weighted_bones)
    detail = (f"'{arm.name}': {len(deform)} deform bones"
              + (f", {unused} move no vertices" if unused else ""))
    if scaled:
        out.append(_result("Armature", WARN, detail + f". Armature scale is ({s.x:.3g}, {s.y:.3g}, "
                                                      f"{s.z:.3g}). Apply it before export", 1))
    else:
        out.append(_result("Armature", PASS, detail))

    out.append(_result(
        "Unweighted vertices", WARN if unweighted else PASS,
        f"{unweighted} vertices ({unweighted / n_verts:.1%}) follow no bone and will stay behind"
        if unweighted else "Every vertex follows a bone", unweighted))
    out.append(_result(
        "Weight sums", WARN if bad_sum else PASS,
        f"{bad_sum} vertices have weights that don't add up to 1 (most pipelines expect normalized weights)"
        if bad_sum else "Weights add up to 1", bad_sum))
    out.append(_result(
        "Bone influences", WARN if too_many else PASS,
        f"{too_many} vertices are moved by more than {max_influences} bones"
        if too_many else f"No vertex has more than {max_influences} bones", too_many))

    bones = {b.name for b in arm.data.bones}
    sided = [n for n in bones if _flip_side(n) != n]
    unpaired = sorted(n for n in sided if _flip_side(n) not in bones)
    if unpaired:
        out.append(_result("Left/right bones", WARN,
                           f"{len(unpaired)} bones have no partner on the other side: "
                           + ", ".join(unpaired[:3]) + (" ..." if len(unpaired) > 3 else ""),
                           len(unpaired)))
    else:
        out.append(_result("Left/right bones", PASS,
                           f"{len(sided) // 2} left/right pairs" if sided else "No left/right bone names"))
    return out


# ------------------------------------------------------------- run it all

def check_object(obj, stretch_limit=2.0, overlap_res=512, max_influences=4,
                 max_tris=100_000, expected_size=0.0):
    """Run every check on one mesh object. Uses the evaluated mesh, so
    modifiers are included, and leaves the original untouched.
    max_tris=0 turns the triangle budget off; expected_size=0 means no
    expected size (only absurd sizes are flagged)."""
    import bpy
    # A skinned mesh is checked in its rest pose: the evaluated mesh follows
    # the armature, so otherwise the size and UV stretch would depend on the
    # animation frame that happens to be showing (a walk pose is a third as
    # wide as the T-pose). The armature goes back to its pose afterwards.
    _, arm = _find_armature(obj)
    posed = arm is not None and arm.data.pose_position == "POSE"
    if posed:
        arm.data.pose_position = "REST"
    results = []
    try:
        # Some edits made from Python (uv_layers.remove(), for one) don't tell
        # Blender to re-evaluate the mesh, so the evaluated copy below would be
        # stale. Tagging the mesh makes the depsgraph rebuild it.
        obj.data.update_tag()
        depsgraph = bpy.context.evaluated_depsgraph_get()
        eval_obj = obj.evaluated_get(depsgraph)
        mesh = eval_obj.to_mesh()
        bm = bmesh.new()
        welded = None
        try:
            bm.from_mesh(mesh)
            welded, n_split = weld_copy(bm)
            results += check_geometry(welded, area_bm=bm)
            if n_split:
                results.append(_result(
                    "Split vertices", PASS,
                    f"{n_split} split vertices welded for the mesh checks (normal in glTF/FBX files)",
                    n_split))
            results += check_topology(bm, max_tris)
            results += check_uvs(bm, mesh, stretch_limit, overlap_res, _texture_res(obj))
        finally:
            bm.free()
            if welded is not None:
                welded.free()
            eval_obj.to_mesh_clear()
        results += check_transform(obj, expected_size=expected_size)   # bound_box is posed too
    finally:
        if posed:
            arm.data.pose_position = "POSE"
    results += check_materials(obj)
    results += check_texture_maps(obj)
    rig = check_rig(obj, max_influences)
    if rig and arm is not None:
        rig[0]["detail"] += " (mesh checked in its rest pose)"
    results += rig
    return {
        "object": obj.name,
        "status": worst([r["status"] for r in results]),
        "results": results,
    }


def _md_cell(text):
    """Make text safe for one Markdown table cell: line breaks become spaces
    (an import error message can span several lines) and pipes are escaped."""
    return " ".join(str(text).split()).replace("|", "\\|")


def report_to_markdown(reports, title="Asset check"):
    lines = [f"# {title}", ""]
    for rep in reports:
        lines.append(f"## {' '.join(str(rep['object']).split())}: {rep['status']}")
        lines.append("")
        lines.append("| Check | Result | Detail |")
        lines.append("|---|---|---|")
        for r in rep["results"]:
            lines.append(f"| {_md_cell(r['check'])} | {r['status']} | {_md_cell(r['detail'])} |")
        lines.append("")
    return "\n".join(lines)
