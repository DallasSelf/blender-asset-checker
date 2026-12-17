import sys, os, json, tempfile, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import bpy, bmesh
import asset_checker
from asset_checker import checks
asset_checker.register()

def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)

def cube(name="Cube"):
    bpy.ops.mesh.primitive_cube_add(size=1)
    o = bpy.context.active_object; o.name = name
    return o

def statuses(rep):
    return {r["check"]: r["status"] for r in rep["results"]}

def edit_bm(o, fn):
    me = o.data; bm = bmesh.new(); bm.from_mesh(me); bm.faces.ensure_lookup_table(); bm.edges.ensure_lookup_table(); fn(bm); bm.to_mesh(me); bm.free(); me.update()

fails = 0
def expect(label, rep, check, status):
    global fails
    got = statuses(rep).get(check)
    ok = got == status
    fails += not ok
    print(("ok  " if ok else "BAD ") + f"{label}: {check} = {got} (expected {status})")

fresh()
# 1 clean cube (default cube has UVs, overlapping? default cube UV is a cross layout - no overlap)
o = cube(); mat = bpy.data.materials.new("M"); o.data.materials.append(mat)
r = checks.check_object(o)
for c in ["Open edges (holes)","Non-manifold edges","Loose geometry","Inconsistent normals","UV overlap","UV stretch","Unapplied scale","Materials"]:
    expect("clean cube", r, c, "PASS")


# 2 hole
fresh(); o = cube()
edit_bm(o, lambda bm: bmesh.ops.delete(bm, geom=[bm.faces[0]], context="FACES_ONLY"))
expect("hole", checks.check_object(o), "Open edges (holes)", "WARN")

# 3 loose vert
fresh(); o = cube()
edit_bm(o, lambda bm: bm.verts.new((3,3,3)))
expect("loose", checks.check_object(o), "Loose geometry", "WARN")

# 4 flipped face
fresh(); o = cube()
def flip(bm):
    bm.faces.ensure_lookup_table(); bm.faces[0].normal_flip()
edit_bm(o, flip)
expect("flipped", checks.check_object(o), "Inconsistent normals", "FAIL")

# 5 non-manifold: add a fin face sharing an edge
fresh(); o = cube()
def fin(bm):
    bm.edges.ensure_lookup_table(); e = bm.edges[0]
    v3 = bm.verts.new((2,2,2)); bm.faces.new((e.verts[0], e.verts[1], v3))
edit_bm(o, fin)
expect("fin", checks.check_object(o), "Non-manifold edges", "FAIL")

# 6 overlap: all faces same UV
fresh(); o = cube()
def stack(bm):
    uvl = bm.loops.layers.uv.active
    for f in bm.faces:
        for i,l in enumerate(f.loops):
            l[uvl].uv = [(0,0),(1,0),(1,1),(0,1)][i%4]
edit_bm(o, stack)
expect("overlap", checks.check_object(o), "UV overlap", "FAIL")

# 7 stretch: squash one face's UVs
fresh(); o = cube()
def squash(bm):
    uvl = bm.loops.layers.uv.active
    bm.faces.ensure_lookup_table()
    f = bm.faces[0]; c = sum((l[uvl].uv for l in f.loops), start=__import__('mathutils').Vector((0,0)))/4
    for l in f.loops: l[uvl].uv = c + (l[uvl].uv - c)*0.1
edit_bm(o, squash)
expect("stretch", checks.check_object(o), "UV stretch", "FAIL")

# 8 no UVs
fresh(); o = cube()
o.data.uv_layers.remove(o.data.uv_layers[0])
expect("no uv", checks.check_object(o), "UV map", "FAIL")

# 9 scale
fresh(); o = cube(); o.scale = (2,2,2)
expect("scale", checks.check_object(o), "Unapplied scale", "WARN")

# 10 perf on big dense mesh
fresh(); bpy.ops.mesh.primitive_uv_sphere_add(segments=512, ring_count=256)
o = bpy.context.active_object
t=time.time(); r = checks.check_object(o); dt=time.time()-t
print(f"perf: {len(o.data.polygons):,} faces in {dt:.2f}s ->", statuses(r))

# 11 batch folder with glb
fresh(); d = tempfile.mkdtemp()
o = cube("Good"); bpy.ops.export_scene.gltf(filepath=os.path.join(d,"good.glb"), use_selection=True)
bpy.ops.object.delete()
o = cube("Holey"); edit_bm(o, lambda bm: bmesh.ops.delete(bm, geom=[bm.faces[0]], context="FACES_ONLY"))
bpy.ops.export_scene.gltf(filepath=os.path.join(d,"holey.glb"), use_selection=True)
open(os.path.join(d,"broken.glb"),"wb").write(b"not a model")
fresh()
reps = asset_checker.check_folder(d)
for rp in reps: print("batch:", rp["object"], rp["status"])
print(open(os.path.join(d,"asset_check_report.md")).read()[:900])
print("FAILS:", fails)
