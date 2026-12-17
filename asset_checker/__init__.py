"""Asset Checker: catch the problems AI-generated 3D models usually have.

Adds an "Asset Check" tab to the 3D View sidebar (press N):
  - Check Selected: runs mesh, UV, transform, material and rig checks
  - Select Problems: selects the bad geometry in Edit Mode so you can see it
  - Check Folder: imports every .glb/.gltf/.fbx/.obj in a folder, checks each
    one and writes a Markdown + JSON report next to the files
"""

import json
import os

import bpy
from bpy.props import FloatProperty, IntProperty, StringProperty

from . import checks

ICONS = {checks.PASS: "CHECKMARK", checks.WARN: "ERROR", checks.FAIL: "CANCEL"}
IMPORTERS = {
    ".glb": lambda p: bpy.ops.import_scene.gltf(filepath=p),
    ".gltf": lambda p: bpy.ops.import_scene.gltf(filepath=p),
    ".fbx": lambda p: bpy.ops.import_scene.fbx(filepath=p),
    ".obj": lambda p: bpy.ops.wm.obj_import(filepath=p),
}


def _settings(context):
    s = context.scene
    return dict(stretch_limit=s.asset_check_stretch, overlap_res=s.asset_check_uv_res,
                max_influences=s.asset_check_max_influences, max_tris=s.asset_check_max_tris,
                expected_size=s.asset_check_expected_size)


class ASSETCHECK_OT_check_selected(bpy.types.Operator):
    bl_idname = "asset_check.check_selected"
    bl_label = "Check Selected"
    bl_description = "Run all checks on the selected mesh objects"
    bl_options = {"REGISTER"}

    def execute(self, context):
        objs = [o for o in context.selected_objects if o.type == "MESH"]
        if not objs:
            self.report({"WARNING"}, "Select at least one mesh object")
            return {"CANCELLED"}
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        reports = [checks.check_object(o, **_settings(context)) for o in objs]
        context.scene.asset_check_report = json.dumps(reports)
        overall = checks.worst([r["status"] for r in reports])
        self.report({"INFO"}, f"Checked {len(reports)} object(s): {overall}")
        return {"FINISHED"}


class ASSETCHECK_OT_select_problems(bpy.types.Operator):
    bl_idname = "asset_check.select_problems"
    bl_label = "Select Problems"
    bl_description = ("Enter Edit Mode on the active object and select holes, "
                      "non-manifold edges and loose geometry")
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.active_object and context.active_object.type == "MESH"

    def execute(self, context):
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_mode(type="VERT")
        bpy.ops.mesh.select_all(action="DESELECT")
        bpy.ops.mesh.select_non_manifold()  # holes, 3+ face edges, loose parts, wire
        return {"FINISHED"}


class ASSETCHECK_OT_check_folder(bpy.types.Operator):
    bl_idname = "asset_check.check_folder"
    bl_label = "Check Folder"
    bl_description = ("Import each .glb/.gltf/.fbx/.obj in the folder into a temporary "
                      "scene, check it, and save a report in the folder")

    directory: StringProperty(subtype="DIR_PATH")

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        reports = check_folder(self.directory, **_settings(context))
        if reports is None:
            self.report({"WARNING"}, "No .glb, .gltf, .fbx or .obj files found")
            return {"CANCELLED"}
        context.scene.asset_check_report = json.dumps(reports)
        self.report({"INFO"}, f"Checked {len(reports)} object(s). Report saved in the folder")
        return {"FINISHED"}


def _id_uids():
    """The session_uid of every data-block in the file right now."""
    return {id_.session_uid for id_ in bpy.data.user_map()}


def _remove_new_ids(before):
    """Delete every data-block created since `before` was taken: the temporary
    scene and everything the importer made (objects, meshes, materials,
    images, node groups ...). Data that was already in the file is left alone,
    even if it is unused (a file-wide orphan purge would delete that too)."""
    bpy.data.batch_remove([id_ for id_ in bpy.data.user_map() if id_.session_uid not in before])


def check_folder(directory, stretch_limit=2.0, overlap_res=512, max_influences=4,
                 max_tris=100_000, expected_size=0.0):
    """Check every supported file in a folder. Usable from the command line,
    with the extension installed and enabled:
    blender -b --python-expr "import bl_ext.user_default.asset_checker as a; a.check_folder('C:/models')"
    The settings are the same as check_object's (expected_size=0.14 for a
    14 cm prop, for example).
    """
    files = sorted(f for f in os.listdir(directory)
                   if os.path.splitext(f)[1].lower() in IMPORTERS)
    if not files:
        return None
    window = bpy.context.window
    original = window.scene
    reports = []
    for name in files:
        before = _id_uids()
        temp = bpy.data.scenes.new("_asset_check_temp")
        window.scene = temp
        try:
            IMPORTERS[os.path.splitext(name)[1].lower()](os.path.join(directory, name))
            for obj in [o for o in temp.objects if o.type == "MESH"]:
                rep = checks.check_object(obj, stretch_limit, overlap_res, max_influences,
                                          max_tris, expected_size)
                rep["file"] = name
                rep["object"] = f"{name} / {obj.name}"
                reports.append(rep)
        except Exception as err:  # keep going if one file won't import
            reports.append({"object": name, "file": name, "status": checks.FAIL,
                            "results": [{"check": "Import", "status": checks.FAIL,
                                         "detail": str(err), "count": 1}]})
        finally:
            window.scene = original
            _remove_new_ids(before)
    with open(os.path.join(directory, "asset_check_report.md"), "w", encoding="utf-8") as f:
        f.write(checks.report_to_markdown(reports, f"Asset check: {os.path.basename(os.path.normpath(directory))}"))
    with open(os.path.join(directory, "asset_check_report.json"), "w", encoding="utf-8") as f:
        json.dump(reports, f, indent=2)
    return reports


class ASSETCHECK_OT_save_report(bpy.types.Operator):
    bl_idname = "asset_check.save_report"
    bl_label = "Save Report"
    bl_description = "Save the last check as a Markdown file"

    filepath: StringProperty(subtype="FILE_PATH", default="asset_check_report.md")

    @classmethod
    def poll(cls, context):
        return bool(context.scene.asset_check_report)

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        reports = json.loads(context.scene.asset_check_report)
        with open(self.filepath, "w", encoding="utf-8") as f:
            f.write(checks.report_to_markdown(reports))
        self.report({"INFO"}, f"Saved {self.filepath}")
        return {"FINISHED"}


class ASSETCHECK_PT_panel(bpy.types.Panel):
    bl_label = "Asset Check"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Asset Check"

    def draw(self, context):
        layout = self.layout
        scene = context.scene

        col = layout.column(align=True)
        col.operator("asset_check.check_selected", icon="VIEWZOOM")
        col.operator("asset_check.select_problems", icon="RESTRICT_SELECT_OFF")
        col.operator("asset_check.check_folder", icon="FILE_FOLDER")

        box = layout.box()
        box.label(text="Settings")
        box.prop(scene, "asset_check_stretch")
        box.prop(scene, "asset_check_uv_res")
        box.prop(scene, "asset_check_max_influences")
        box.prop(scene, "asset_check_max_tris")
        box.prop(scene, "asset_check_expected_size")

        if not scene.asset_check_report:
            return
        for rep in json.loads(scene.asset_check_report):
            box = layout.box()
            box.label(text=f"{rep['object']}: {rep['status']}", icon=ICONS[rep["status"]])
            for r in rep["results"]:
                row = box.row()
                row.label(text=r["check"], icon=ICONS[r["status"]])
                row.label(text=r["detail"])
        layout.operator("asset_check.save_report", icon="EXPORT")


CLASSES = (
    ASSETCHECK_OT_check_selected,
    ASSETCHECK_OT_select_problems,
    ASSETCHECK_OT_check_folder,
    ASSETCHECK_OT_save_report,
    ASSETCHECK_PT_panel,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.asset_check_report = StringProperty(options={"SKIP_SAVE"})
    bpy.types.Scene.asset_check_stretch = FloatProperty(
        name="Stretch limit", default=2.0, min=1.1, max=10.0,
        description="Flag triangles whose texel density is off by more than this factor")
    bpy.types.Scene.asset_check_uv_res = IntProperty(
        name="Overlap grid", default=512, min=64, max=4096,
        description="Resolution used to detect overlapping UVs (higher is finer but slower)")
    bpy.types.Scene.asset_check_max_influences = IntProperty(
        name="Max bones per vertex", default=4, min=1, max=16,
        description="Flag vertices moved by more bones than this (many game engines use 4)")
    bpy.types.Scene.asset_check_max_tris = IntProperty(
        name="Triangle budget", default=100_000, min=0,
        description="Flag meshes with more triangles than this (0 = no budget)")
    bpy.types.Scene.asset_check_expected_size = FloatProperty(
        name="Expected size (m)", default=0.0, min=0.0, precision=3,
        description=("Longest side the asset should have, in meters. Many generators scale every "
                     "model to 1 m. 0 = only flag sizes below 1 cm or above 500 m"))


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
    del bpy.types.Scene.asset_check_report
    del bpy.types.Scene.asset_check_stretch
    del bpy.types.Scene.asset_check_uv_res
    del bpy.types.Scene.asset_check_max_influences
    del bpy.types.Scene.asset_check_max_tris
    del bpy.types.Scene.asset_check_expected_size
