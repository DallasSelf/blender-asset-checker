# Asset Checker for Blender

A Blender extension that checks 3D models for the problems AI generators tend to leave in them. It looks at the
mesh, the UVs, the scale, the texture maps and the rig, and gives each one a PASS, WARN or FAIL in the sidebar. It
can also go through a whole folder of exports and write the results to Markdown and JSON.

It's aimed at AI output, but nothing in it is specific to AI, so it works on any mesh.

<img src="docs/images/asset_check_panel.png" width="640" alt="The Asset Check sidebar panel in Blender showing PASS, WARN and FAIL rows for the Tripo character">

*Check Selected on the Tripo character, with Expected size set to 1.75 m. The panel cuts long details short; Save
Report and Check Folder write them out in full.*

A generator can give you a model in a couple of minutes. That doesn't make it ready to use. The two Tripo models I
tested both came in scaled to exactly 1 m, and the camera, a prop you'd hold in one hand, had almost 5 million
triangles. This finds that kind of problem for me, so I can spend the time fixing it.

## What it found on two Tripo models

I made two models in Tripo to test it: a textured film camera and a rigged crew character with a walk cycle.

**The camera** (checked with an expected size of 0.14 m):

<img src="docs/images/camera_tripo.jpg" width="480" alt="The Tripo camera from the front, right, three-quarter and back">

- 4,974,958 triangles, about 50 times the default budget, for a prop you'd hold in one hand.
- The longest side is exactly 1 m. A real camera like this is about 14 cm wide.
- A second, separate piece: a small plate sitting loose inside a window frame on the side, not attached to
  anything.
- 31 faces with no area.

<img src="docs/images/camera_loose_plate.jpg" width="400" alt="Close-ups of a grey plate floating inside an oval window frame on the camera's side">

*The loose plate in the side window, from four angles. The piece count is what found it.*

**The character** (expected size 1.75 m):

<img src="docs/images/character_tripo.jpg" width="480" alt="The Tripo crew character in a T-pose from the front, back, right and three-quarter">

- 1 m tall.
- 311 open edges. Most are the borders of accessories (headset parts, pouches, belt pieces) that are separate open
  shells sitting on the body. The ones on the body itself include an open slit where the mouth should be.
- 21 non-manifold edges and one flipped edge, on the mouth, the headset and a pouch.
- Only a base color map. Roughness is a flat 0.9 and metallic 0 for skin, fabric and metal buckles alike, and the
  Normal input is wired to an empty Normal Map node.
- The rig itself was fine: every vertex weighted, weights normalized, no more than 4 bones per vertex, 29 left/right
  pairs.

<img src="docs/images/character_walk.png" width="600" alt="Six frames of the character's walk cycle">

*Six frames from Tripo's walk cycle.*

Several checks exist because of these two files. Before I tested on them, the checker passed the 1 m scale and the
triangle count without a word. It checked the character in whatever pose the current frame showed, and it couldn't
tell a hole in the body from the edge of a pouch. The triangle budget, the expected size, the rest-pose switch, the
piece count and the texture-map row were all added after that.

Here's the table from the character's report, as Check Folder wrote it:

| Check | Result | Detail |
|---|---|---|
| Open edges (holes) | WARN | 311 edges on an open border: 27 on the largest piece, 284 on 27 of the 33 other pieces |
| Separate pieces | PASS | 34 separate pieces: the largest has 2,918 vertices, the 33 others have 2,396 |
| Non-manifold edges | FAIL | 21 edges shared by more than two faces |
| Loose geometry | PASS | None |
| Zero-area faces | PASS | None |
| Inconsistent normals | FAIL | 1 edges between faces facing opposite ways |
| Face types | PASS | 5,614 faces: 83% quads, 17% tris, 0 n-gons |
| Triangle count | PASS | 10,255 triangles (budget 100,000) |
| UV map | PASS | Using 'd2784f18_75d1_4ce4_94a3_851905344ee5_PackedUVMap' |
| UV overlap | PASS | 0.0% of used UV space is shared by more than one face |
| UV stretch | PASS | 0.0% of the surface has texel density off by more than 2x |
| Unapplied scale | PASS | Scale is 1 |
| Real-world size | WARN | 0.974 x 0.271 x 1 m (with the parent's scale): longest side is 0.571x the expected 1.75 m |
| Materials | PASS | 1 material(s) |
| Texture maps | WARN | tripo_mat_957261a7: only a base color map (4096 px); roughness 0.9 and metallic 0 are fixed values; the Normal input is wired to a node with no texture |
| Armature | PASS | 'Armature': 65 deform bones, 13 move no vertices (mesh checked in its rest pose) |
| Unweighted vertices | PASS | Every vertex follows a bone |
| Weight sums | PASS | Weights add up to 1 |
| Bone influences | PASS | No vertex has more than 4 bones |
| Left/right bones | PASS | 29 left/right pairs |

The 13 bones that move no vertices are Mixamo's end bones (`HeadTop_End`, the toe and finger tips), which is
normal.

## What it doesn't catch

I still look for these by eye:

- Lighting painted into the base color, like the bright patches on the backs of the character's hands.
- Sides the generator couldn't see and made up. On the camera the front leather is brown and the side panels are
  grey.
- Everything fused into one mesh with one material. On the camera you can't select the lens or give the leather its
  own material.
- Whether the model matches the prompt or the reference image.
- Animation. The character's walk keeps its feet a few millimeters under the floor the whole time, and nothing here
  looks at that.
- A closed mesh with every normal pointing inward. The normals are consistent with each other, so it passes.
- Small floating pieces. They're counted, but not flagged.

<img src="docs/images/character_basecolor.jpg" width="400" alt="The character's base color texture, with bright highlights painted onto the hands">

*The character's base color map. The bright patches on the hands, top left, are light painted into the color.*

## What it checks

Every row is PASS, WARN or FAIL, and an object's result is its worst row. The rig rows only show up on meshes that
an armature deforms.

| Row | What it looks for | When it complains |
|---|---|---|
| Open edges (holes) | Edges with only one face. When the mesh is in several pieces, it says how many are on the largest piece and how many on the others, since loose accessories are often open shells. | WARN |
| Separate pieces | How many pieces the mesh splits into (the same ones Separate > By Loose Parts gives you) and their size. | Never, it's information |
| Non-manifold edges | Edges shared by three or more faces. | FAIL |
| Loose geometry | Vertices and edges that aren't part of a face. | WARN |
| Zero-area faces | Faces with no area. | WARN |
| Inconsistent normals | Neighboring faces that point opposite ways. | FAIL |
| Split vertices | How many vertices were welded before the edge checks (see below). | Never, it's information |
| Face types | The mix of quads, triangles and n-gons. | WARN on any n-gon |
| Triangle count | Triangles against the budget. | WARN over the budget |
| UV map | Whether there's a UV map at all. | FAIL if there isn't |
| Collapsed UVs | Triangles with no UV area. Dense AI meshes are full of tiny slivers like this that never show, so it only counts the ones bigger than one texel. | WARN if those cover more than 1% of the surface |
| UV overlap | How much of the used UV space more than one face shares. Only the 0-1 tile is checked. | WARN over 0.5%, FAIL over 5% |
| UV stretch | How much of the surface has a texel density too far from the mesh's average (the stretch limit). | WARN over 2%, FAIL over 10% |
| UVs outside 0-1 | UVs past the 0-1 square. Fine for tiling or UDIMs, a problem otherwise. | WARN |
| Unapplied scale, Unapplied rotation | Transforms that weren't applied. The rotation row only appears when there's a rotation. | WARN |
| Negative scale | A negative scale on any axis. It flips normals on export. | FAIL |
| Real-world size | The size in meters, a parent's scale included. | With an expected size: WARN when the longest side is more than 1.5x off either way. Without one: WARN below 1 cm or above 500 m |
| Materials | No material, or image nodes with no image or a missing file. | WARN |
| Texture maps | Which images feed the Principled BSDF's base color, normal, roughness and metallic. | WARN on a color map with no roughness or normal map, or a Normal input wired to a node with no texture behind it |
| Armature | The armature and how many deform bones it has. | FAIL if the Armature modifier has no object, WARN on unapplied armature scale |
| Unweighted vertices | Vertices no bone moves. They stay behind when the rig moves. | WARN |
| Weight sums | Vertices whose weights don't add up to 1. | WARN |
| Bone influences | Vertices moved by more bones than the limit. | WARN |
| Left/right bones | Bones with a side in their name (`arm.L`, `LeftArm`, `mixamorig:LeftArm`, `Bip01 L Thigh`) and no partner on the other side. | WARN |

## Install

It needs Blender 4.2 or newer, because it uses the extension format. I've only tested it on Blender 5.2.

1. Download `asset_checker-0.4.0.zip` from the [Releases](../../releases) page, or build it yourself (below).
2. In Blender, go to Edit > Preferences > Add-ons, click the drop-down arrow at the top right, choose
   **Install from Disk...** and pick the zip. It's enabled as soon as it's installed.

To build the zip from this repo:

```
blender --command extension build --source-dir asset_checker --output-dir dist
```

## Use

Press N in the 3D Viewport and open the **Asset Check** tab.

- **Check Selected** runs every check on the selected mesh objects and shows the results in the panel.
- **Select Problems** puts the active object in Edit Mode and runs Blender's Select Non-Manifold, so you can see the
  holes and bad edges. On a glTF import it also selects every UV seam, because the importer splits vertices there.
- **Check Folder** asks for a folder, imports each .glb, .gltf, .fbx and .obj file in it into a temporary scene,
  checks every mesh, and writes `asset_check_report.md` and `asset_check_report.json` into that folder. Whatever an
  import created gets deleted afterwards, and the rest of your file is left alone. A file that won't import gets a
  FAIL row and the check moves on.
- **Save Report** saves the last check as a Markdown file.

Settings:

| Setting | Default | |
|---|---|---|
| Stretch limit | 2.0 | How far a triangle's texel density can be from the mesh's average, as a factor. |
| Overlap grid | 512 | Grid size for the UV overlap check. Higher is finer and slower. |
| Max bones per vertex | 4 | Many game engines use 4. |
| Triangle budget | 100,000 | 0 turns it off. |
| Expected size (m) | 0 (off) | The longest side the asset should have. Set it when you know. A model scaled to 1 m passes without it. |

### From the command line

With the extension installed and enabled, you can check a folder without opening the UI:

```
blender -b --python-expr "import bl_ext.user_default.asset_checker as a; a.check_folder('C:/models', expected_size=1.75)"
```

`check_folder` takes the same settings as the panel: `stretch_limit`, `overlap_res`, `max_influences`, `max_tris`
and `expected_size`. `user_default` is the repository Install from Disk uses by default.

## How it works

All the checks are plain functions in `asset_checker/checks.py`. Each returns rows like
`{check, status, detail, count}` and has no UI code, so the panel, Check Folder and the tests all run the same code.
`__init__.py` is the Blender side: the panel, the buttons and the folder import.

The checks read the evaluated mesh, with modifiers applied, and never change your object.

glTF and FBX importers split vertices along UV seams and hard edges. A closed model arrives as a set of patches, and
every seam would count as a hole. So the edge and normal checks run on a welded copy, and the "Split vertices" row
says how many vertices were welded.

A rigged mesh is checked in its rest pose. The checker switches the armature to Rest Position, runs the mesh checks,
and switches it back, so the result doesn't depend on which frame you're on.

UV overlap is measured by drawing the UV triangles onto a grid (the Overlap grid setting) and counting the cells
more than one triangle covers.

## Tests

`tests/run_tests.py` builds small meshes with one deliberate problem each: a cube with a hole, a flipped face, UVs
stacked on top of each other, weights that only add up to 0.5, and so on. It also times a check on a 131,000-face
mesh and runs Check Folder on five .glb files, one of which won't import. Run it from the repo folder:

```
blender -b --factory-startup --python-exit-code 1 --python tests/run_tests.py
```

It prints `ok` or `BAD` for each of its 76 expectations, then the number of failures, and exits with code 1 if
anything failed.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).

Built with Claude Code.
