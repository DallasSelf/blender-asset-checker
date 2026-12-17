"""Headless tests for the Asset Checker.

Run from the repo folder:
    blender -b --factory-startup --python-exit-code 1 --python tests/run_tests.py

Each test builds a small mesh with one deliberate problem and checks the
status the checker reports. Prints "ok" or "BAD" per expectation, then
"FAILS: N", and exits with code 1 if anything failed (so a script or CI can
tell). --python-exit-code 1 also makes a crash in this script fail the run.
"""
import math
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bmesh
import bpy
from mathutils import Vector

import asset_checker
from asset_checker import checks

asset_checker.register()


# ---------------------------------------------------------------- helpers

def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def cube(name="Cube"):
    bpy.ops.mesh.primitive_cube_add(size=1)
    o = bpy.context.active_object
    o.name = name
    return o


def statuses(rep):
    return {r["check"]: r["status"] for r in rep["results"]}


def row(rep, check):
    """One result row by check name ({} if missing)."""
    return next((r for r in rep["results"] if r["check"] == check), {})


def edit_bm(o, fn):
    """Run fn on a bmesh of o's mesh, then write it back."""
    me = o.data
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.faces.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    fn(bm)
    bm.to_mesh(me)
    bm.free()
    me.update()


fails = 0


def expect(label, rep, check, status):
    """status None means the check should not appear in the report at all."""
    global fails
    got = statuses(rep).get(check)
    ok = got == status
    fails += not ok
    print(("ok  " if ok else "BAD ") + f"{label}: {check} = {got} (expected {status})")


def expect_true(label, ok, info=""):
    global fails
    fails += not ok
    print(("ok  " if ok else "BAD ") + label + (f" ({info})" if info else ""))


# ------------------------------------------------------------ mesh and UVs

# 1 clean cube: the default cube's UVs are a cross layout with no overlap
fresh()
o = cube()
o.data.materials.append(bpy.data.materials.new("M"))
r = checks.check_object(o)
for c in ["Open edges (holes)", "Separate pieces", "Non-manifold edges", "Loose geometry",
          "Inconsistent normals", "UV overlap", "UV stretch", "Unapplied scale", "Materials",
          "Texture maps", "Triangle count"]:
    expect("clean cube", r, c, "PASS")
expect_true("clean cube is one piece", row(r, "Separate pieces").get("count") == 1)
expect("clean cube", r, "Split vertices", None)      # nothing to weld in a Blender mesh
expect("clean cube", r, "Unapplied rotation", None)
expect("clean cube", r, "Armature", None)            # no rig, no rig rows

# 2 hole
fresh()
o = cube()
edit_bm(o, lambda bm: bmesh.ops.delete(bm, geom=[bm.faces[0]], context="FACES_ONLY"))
expect("hole", checks.check_object(o), "Open edges (holes)", "WARN")


# 2b a closed body plus a separate open accessory (a loose quad, like the
# open shells of an AI character's pouches): the open edges are reported as
# the accessory's, not as a hole in the body
def add_quad(bm, x):
    vs = [bm.verts.new((x, y, z)) for y, z in ((0, 0), (0.1, 0), (0.1, 0.1), (0, 0.1))]
    bm.faces.new(vs)


fresh()
o = cube()
edit_bm(o, lambda bm: add_quad(bm, 2))
r = checks.check_object(o)
expect("accessory", r, "Open edges (holes)", "WARN")
expect_true("accessory: 2 pieces", row(r, "Separate pieces").get("count") == 2)
expect_true("accessory: body reported closed",
            "the largest piece is closed" in row(r, "Open edges (holes)").get("detail", ""),
            row(r, "Open edges (holes)").get("detail"))

# 2c the same with a hole in the body too: the open edges are split by piece
edit_bm(o, lambda bm: bmesh.ops.delete(bm, geom=[bm.faces[0]], context="FACES_ONLY"))
detail = row(checks.check_object(o), "Open edges (holes)").get("detail", "")
expect_true("hole + accessory: split count",
            "4 on the largest piece, 4 on 1 of the 1 other pieces" in detail, detail)


# 2d a triangle that touches the cube at one corner only is not a separate
# piece (Blender's Separate > By Loose Parts keeps them together too). Its
# other corners point away from the cube, so welding can't join them to it.
def corner_fin(bm):
    bm.verts.ensure_lookup_table()
    v = bm.verts[0]
    a = bm.verts.new(v.co + v.co.normalized())
    b = bm.verts.new(v.co + v.co.normalized() + Vector((0, 0, 1)))
    bm.faces.new((v, a, b))


fresh()
o = cube()
edit_bm(o, corner_fin)
expect_true("corner contact: one piece", row(checks.check_object(o), "Separate pieces").get("count") == 1)

# 3 loose vert
fresh()
o = cube()
edit_bm(o, lambda bm: bm.verts.new((3, 3, 3)))
expect("loose", checks.check_object(o), "Loose geometry", "WARN")

# 4 flipped face
fresh()
o = cube()
edit_bm(o, lambda bm: bm.faces[0].normal_flip())
expect("flipped", checks.check_object(o), "Inconsistent normals", "FAIL")

# 5 non-manifold: add a fin face sharing an edge
fresh()
o = cube()


def fin(bm):
    e = bm.edges[0]
    v3 = bm.verts.new((2, 2, 2))
    bm.faces.new((e.verts[0], e.verts[1], v3))


edit_bm(o, fin)
expect("fin", checks.check_object(o), "Non-manifold edges", "FAIL")

# 6 overlap: every face uses the whole 0-1 square (big triangles, bug a)
fresh()
o = cube()


def stack(bm):
    uvl = bm.loops.layers.uv.active
    for f in bm.faces:
        for i, loop in enumerate(f.loops):
            loop[uvl].uv = [(0, 0), (1, 0), (1, 1), (0, 1)][i % 4]


edit_bm(o, stack)
expect("overlap", checks.check_object(o), "UV overlap", "FAIL")
# 6a the same on a finer grid, where each triangle is too big for one chunk
# and gets checked in bands of rows
expect("overlap 2048 grid", checks.check_object(o, overlap_res=2048), "UV overlap", "FAIL")

# 6b a face partly outside 0-1 is not squeezed into a false overlap.
# Clamping UVs onto the border would stretch the slanted face A below over
# the spot where face B sits, although the real faces don't touch.
fresh()
o = cube()


def partly_outside(bm):
    uvl = bm.loops.layers.uv.active
    quads = [
        [(0.8, 0.0), (1.8, 0.0), (2.8, 1.0), (1.8, 1.0)],      # A: only a thin wedge is inside 0-1
        [(0.9, 0.4), (0.99, 0.4), (0.99, 0.6), (0.9, 0.6)],    # B: inside, right of A's real edge
    ] + [[(x, 0.05), (x + 0.08, 0.05), (x + 0.08, 0.13), (x, 0.13)] for x in (0.05, 0.15, 0.25, 0.35)]
    for f, quad in zip(bm.faces, quads):
        for loop, uv in zip(f.loops, quad):
            loop[uvl].uv = uv


edit_bm(o, partly_outside)
r = checks.check_object(o)
expect("uv partly outside", r, "UV overlap", "PASS")
expect("uv partly outside", r, "UVs outside 0-1", "WARN")

# 7 stretch: squash one face's UVs
fresh()
o = cube()


def squash(bm):
    uvl = bm.loops.layers.uv.active
    f = bm.faces[0]
    center = sum((loop[uvl].uv for loop in f.loops), Vector((0, 0))) / 4
    for loop in f.loops:
        loop[uvl].uv = center + (loop[uvl].uv - center) * 0.1


edit_bm(o, squash)
expect("stretch", checks.check_object(o), "UV stretch", "FAIL")

# 7b collapsed UVs on a big face: a sixth of the surface gets one texel's color
fresh()
o = cube()


def collapse(faces, uvl):
    for f in faces:
        point = f.loops[0][uvl].uv.copy()
        for loop in f.loops:
            loop[uvl].uv = point


edit_bm(o, lambda bm: collapse([bm.faces[0]], bm.loops.layers.uv.active))
expect("collapsed face", checks.check_object(o), "Collapsed UVs", "WARN")

# 7c collapsed slivers on a dense mesh (as in AI output): every 20th face of a
# 200 x 200 grid, 5% of the surface. With a 64 px texture each one is far
# smaller than a texel, so nothing shows. With no texture the checker assumes
# 1024 px, where the same faces are bigger than a texel.
fresh()
bpy.ops.mesh.primitive_grid_add(x_subdivisions=200, y_subdivisions=200, size=1)
o = bpy.context.active_object
edit_bm(o, lambda bm: collapse(list(bm.faces)[::20], bm.loops.layers.uv.active))
expect("collapsed slivers, no texture", checks.check_object(o), "Collapsed UVs", "WARN")
mat = bpy.data.materials.new("Textured")
if mat.node_tree is None:       # Blender versions before 5.0 create materials without nodes
    mat.use_nodes = True
mat.node_tree.nodes.new("ShaderNodeTexImage").image = bpy.data.images.new("Tex", 64, 64)
o.data.materials.append(mat)
expect("collapsed slivers, 64 px texture", checks.check_object(o), "Collapsed UVs", "PASS")

# 7d triangle budget: the cube's 12 triangles against a budget of 10
fresh()
expect("triangle budget", checks.check_object(cube(), max_tris=10), "Triangle count", "WARN")

# 8 no UVs, removed from Python with no mesh.update() (bug b: stale evaluated mesh)
fresh()
o = cube()
o.data.uv_layers.remove(o.data.uv_layers[0])
expect("no uv", checks.check_object(o), "UV map", "FAIL")

# ---------------------------------------------------------------- transform

# 9 scale
fresh()
o = cube()
o.scale = (2, 2, 2)
expect("scale", checks.check_object(o), "Unapplied scale", "WARN")

# 9b rotation in each rotation mode (the glTF importer uses quaternions)
fresh()
o = cube()
o.rotation_euler = (0, 0, math.radians(30))
expect("rotation euler", checks.check_object(o), "Unapplied rotation", "WARN")
o.rotation_euler = (0, 0, 0)                          # so only the quaternion is set below
o.rotation_mode = "QUATERNION"
o.rotation_quaternion = (math.cos(math.radians(15)), 0, 0, math.sin(math.radians(15)))
expect("rotation quaternion", checks.check_object(o), "Unapplied rotation", "WARN")
o.rotation_quaternion = (-1, 0, 0, 0)                 # the same as no rotation
expect("rotation quaternion -1", checks.check_object(o), "Unapplied rotation", None)

# 9c size includes a parent's scale
fresh()
o = cube()
parent = bpy.data.objects.new("Root", None)
bpy.context.collection.objects.link(parent)
parent.scale = (1000, 1000, 1000)
o.parent = parent
bpy.context.view_layer.update()
expect("parent scale", checks.check_object(o), "Real-world size", "WARN")

# 9d expected size: a 1 m cube passes as a 1.2 m object, but not as a 14 cm
# one (generators often scale every model to 1 m)
fresh()
o = cube()
expect("expected 1.2 m", checks.check_object(o, expected_size=1.2), "Real-world size", "PASS")
expect("expected 0.14 m", checks.check_object(o, expected_size=0.14), "Real-world size", "WARN")

# --------------------------------------------------------------- texture maps


def material_with_maps(name, maps, empty_normal=False):
    """A material whose Principled BSDF gets a small image on each input in
    `maps` (the normal through a Normal Map node, as importers wire it).
    empty_normal adds a Normal Map node with no image, as the FBX importer
    leaves when a model comes with only a color map."""
    mat = bpy.data.materials.new(name)
    if mat.node_tree is None:       # Blender versions before 5.0 create materials without nodes
        mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    for inp in maps:
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = bpy.data.images.new(f"{name} {inp}", 16, 16)
        if inp == "Normal":
            nm = nt.nodes.new("ShaderNodeNormalMap")
            nt.links.new(tex.outputs["Color"], nm.inputs["Color"])
            nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
        else:
            nt.links.new(tex.outputs["Color"], bsdf.inputs[inp])
    if empty_normal:
        nt.links.new(nt.nodes.new("ShaderNodeNormalMap").outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def check_with(maps, empty_normal=False):
    """Check a cube with a material_with_maps() material."""
    fresh()
    o = cube()
    o.data.materials.append(material_with_maps("M", maps, empty_normal))
    return checks.check_object(o)


# 9e full PBR set (like the Tripo camera), base color + normal, and a plain
# material with no images all pass
for label, maps in (("full PBR", ["Base Color", "Normal", "Roughness", "Metallic"]),
                    ("color + normal", ["Base Color", "Normal"]), ("plain", [])):
    expect(label, check_with(maps), "Texture maps", "PASS")

# 9f only a color map, and the empty Normal Map node (the Tripo character)
r = check_with(["Base Color"], empty_normal=True)
expect("color only, empty normal", r, "Texture maps", "WARN")
detail = row(r, "Texture maps").get("detail", "")
expect_true("color only, empty normal: both named",
            "only a base color map" in detail and "Normal input" in detail, detail)
expect("color only", check_with(["Base Color"]), "Texture maps", "WARN")

# 9g an empty Normal Map node is flagged even when the other maps are there
expect("empty normal", check_with(["Base Color", "Roughness"], empty_normal=True), "Texture maps", "WARN")

# 9h no material: the Materials row warns, and there is no Texture maps row
fresh()
expect("no material", checks.check_object(cube()), "Texture maps", None)

# --------------------------------------------------------------------- rig


def add_armature(bone_names):
    """An armature object with one bone per name, side by side along X."""
    data = bpy.data.armatures.new("Rig")
    arm = bpy.data.objects.new("Rig", data)
    bpy.context.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    for i, name in enumerate(bone_names):
        bone = data.edit_bones.new(name)
        bone.head = (i * 0.2, 0, 0)
        bone.tail = (i * 0.2, 0, 0.5)
    bpy.ops.object.mode_set(mode="OBJECT")
    return arm


def rigged_cube(bone_names, weight=1.0, with_armature=True):
    """A cube skinned to an armature: each bone gives every vertex `weight`."""
    o = cube()
    arm = add_armature(bone_names)
    all_verts = list(range(len(o.data.vertices)))
    for name in bone_names:
        o.vertex_groups.new(name=name).add(all_verts, weight, "REPLACE")
    mod = o.modifiers.new("Armature", "ARMATURE")
    if with_armature:
        mod.object = arm
    bpy.context.view_layer.objects.active = o
    return o


# 10 clean rig
fresh()
r = checks.check_object(rigged_cube(["spine"]))
for c in ["Armature", "Unweighted vertices", "Weight sums", "Bone influences", "Left/right bones"]:
    expect("clean rig", r, c, "PASS")

# 10b vertices with no weight
fresh()
o = rigged_cube(["spine"])
o.vertex_groups["spine"].remove([0, 1, 2])
expect("unweighted", checks.check_object(o), "Unweighted vertices", "WARN")

# 10c weights that add up to 0.5
fresh()
expect("weight sums", checks.check_object(rigged_cube(["spine"], weight=0.5)), "Weight sums", "WARN")

# 10d five bones on every vertex (each 0.2, so the sums are fine)
fresh()
r = checks.check_object(rigged_cube(["b1", "b2", "b3", "b4", "b5"], weight=0.2))
expect("influences", r, "Bone influences", "WARN")
expect("influences", r, "Weight sums", "PASS")

# 10e left/right pairs, with Blender and Mixamo-style names
fresh()
expect("pairs", checks.check_object(rigged_cube(["arm.L", "arm.R", "mixamorig:LeftLeg", "mixamorig:RightLeg"])),
       "Left/right bones", "PASS")
fresh()
expect("unpaired .L", checks.check_object(rigged_cube(["arm.L"])), "Left/right bones", "WARN")
fresh()
expect("unpaired mixamo", checks.check_object(rigged_cube(["mixamorig:LeftArm"])), "Left/right bones", "WARN")

# 10f armature modifier with no armature object
fresh()
expect("no armature", checks.check_object(rigged_cube(["spine"], with_armature=False)), "Armature", "FAIL")

# 10g a posed skinned mesh is checked in its rest pose: the bone scales the
# 1 m cube to 3 m, but the size is still 1 m, and the pose comes back after
fresh()
o = rigged_cube(["spine"])
arm = o.modifiers["Armature"].object
arm.pose.bones["spine"].scale = (3, 3, 3)
r = checks.check_object(o, expected_size=1.0)
expect("posed rig", r, "Real-world size", "PASS")
expect_true("posed rig: pose restored", arm.data.pose_position == "POSE")
expect_true("posed rig: rest pose noted", "rest pose" in row(r, "Armature").get("detail", ""),
            row(r, "Armature").get("detail"))

# ------------------------------------------------------------- performance

# 11 big dense mesh
fresh()
bpy.ops.mesh.primitive_uv_sphere_add(segments=512, ring_count=256)
o = bpy.context.active_object
t = time.time()
r = checks.check_object(o)
dt = time.time() - t
print(f"perf: {len(o.data.polygons):,} faces in {dt:.2f}s ->", statuses(r))
expect_true("perf under 10 s", dt < 10, f"{dt:.2f} s")
expect("perf sphere", r, "Triangle count", "WARN")       # about 261,000 triangles

# ------------------------------------------------------------ batch folder

# 12 glb files: split verts get welded, flipped faces and glTF rotation are
# caught, a broken file becomes a FAIL row, the user's own data survives,
# and the Markdown report stays a valid table.
fresh()
folder = tempfile.mkdtemp()


def export_glb(o, name):
    bpy.ops.object.select_all(action="DESELECT")
    o.select_set(True)
    bpy.context.view_layer.objects.active = o
    bpy.ops.export_scene.gltf(filepath=os.path.join(folder, name), use_selection=True)
    bpy.data.objects.remove(o, do_unlink=True)


export_glb(cube("Good"), "good.glb")
o = cube("Holey")
edit_bm(o, lambda bm: bmesh.ops.delete(bm, geom=[bm.faces[0]], context="FACES_ONLY"))
export_glb(o, "holey.glb")
o = cube("Flipped")
edit_bm(o, lambda bm: bm.faces[0].normal_flip())
export_glb(o, "flipped.glb")
o = cube("Turned")
o.rotation_euler = (0, 0, math.radians(30))
export_glb(o, "turned.glb")
with open(os.path.join(folder, "broken.glb"), "wb") as f:
    f.write(b"not a model")

fresh()
keep = bpy.data.materials.new("KeepMe")             # unused, like a user's spare material
n_ids = len(bpy.data.user_map())
reps = {rp["file"]: rp for rp in asset_checker.check_folder(folder)}
for rp in reps.values():
    print("batch:", rp["object"], rp["status"])

expect("good.glb", reps["good.glb"], "Open edges (holes)", "PASS")
expect("good.glb", reps["good.glb"], "Split vertices", "PASS")
expect("holey.glb", reps["holey.glb"], "Open edges (holes)", "WARN")
expect("flipped.glb", reps["flipped.glb"], "Inconsistent normals", "FAIL")
expect("turned.glb", reps["turned.glb"], "Unapplied rotation", "WARN")
expect("broken.glb", reps["broken.glb"], "Import", "FAIL")
expect_true("user's unused material kept", "KeepMe" in bpy.data.materials)
expect_true("no data left behind", len(bpy.data.user_map()) == n_ids,
            f"{n_ids} data-blocks before, {len(bpy.data.user_map())} after")

with open(os.path.join(folder, "asset_check_report.md"), encoding="utf-8") as f:
    md = f.read()
bad_lines = [line for line in md.splitlines() if line and not line.startswith(("#", "|"))]
expect_true("report is valid Markdown tables", not bad_lines, f"stray lines: {bad_lines[:2]}")

print("FAILS:", fails)
sys.exit(1 if fails else 0)
