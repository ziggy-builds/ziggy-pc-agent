"""
Female alien avatar - base mesh generator (Blender 3.6+ / 4.x)

Run: Blender > Scripting tab > Open this file > Run Script
Or:  blender --python alien_avatar.py

Builds a ~1.95 m tall humanoid via a Skin modifier on a stick skeleton,
adds large almond eyes, slit nostrils, and a layered skin material.
Result is a clean, quad-based base mesh ready for sculpting
(Multires + Sculpt Mode), retopo, rigging and texturing.
"""
import bpy
import bmesh
import math
from mathutils import Vector

# ---------------------------------------------------------------- settings
NAME = "Alien_Female"
SKIN_COLOR = (0.32, 0.55, 0.62, 1.0)    # teal-blue
ACCENT_COLOR = (0.55, 0.30, 0.75, 1.0)  # violet freckle/vein tint
SUBSURF_VIEW = 2
SUBSURF_RENDER = 3
APPLY_MODIFIERS = False   # set True to bake Skin + Subsurf into the mesh

# ---------------------------------------------------------------- cleanup
for o in list(bpy.data.objects):
    if o.name.startswith(NAME):
        bpy.data.objects.remove(o, do_unlink=True)

# ---------------------------------------------------------------- skeleton
# name: (position, (radius_x, radius_y))   Z up, face looks toward -Y
joints = {}
edges = []


def J(name, pos, rad):
    joints[name] = (Vector(pos), rad)


def E(a, b):
    edges.append((a, b))


# torso + head (tall, elongated cranium, long slender neck)
J("pelvis",     (0, 0.00, 0.95), (0.15, 0.10))
J("waist",      (0, 0.00, 1.15), (0.10, 0.075))
J("chest",      (0, -0.01, 1.35), (0.13, 0.09))
J("neck_base",  (0, 0.00, 1.50), (0.055, 0.055))
J("neck",       (0, 0.02, 1.65), (0.045, 0.045))
J("head_base",  (0, 0.03, 1.77), (0.075, 0.09))
J("head_mid",   (0, 0.04, 1.88), (0.095, 0.105))
J("head_top",   (0, 0.06, 2.00), (0.085, 0.095))
J("chin",       (0, -0.05, 1.74), (0.045, 0.045))
for a, b in [("pelvis", "waist"), ("waist", "chest"), ("chest", "neck_base"),
             ("neck_base", "neck"), ("neck", "head_base"),
             ("head_base", "head_mid"), ("head_mid", "head_top"),
             ("head_base", "chin")]:
    E(a, b)

# limbs (built for both sides)
for s, side in ((1, "L"), (-1, "R")):
    # arms: long and slender
    J(f"clav_{side}",   (0.11 * s, 0, 1.48),  (0.04, 0.04))
    J(f"shoulder_{side}", (0.21 * s, 0, 1.46), (0.045, 0.045))
    J(f"elbow_{side}",  (0.37 * s, 0.02, 1.17), (0.035, 0.035))
    J(f"wrist_{side}",  (0.50 * s, 0.05, 0.93), (0.024, 0.02))
    J(f"palm_{side}",   (0.53 * s, 0.06, 0.86), (0.035, 0.012))
    # four long fingers + thumb (tips)
    for i, (dx, dy, dz) in enumerate([(0.020, 0.00, -0.115), (0.008, 0.01, -0.135),
                                       (-0.005, 0.02, -0.125), (-0.018, 0.03, -0.100)]):
        J(f"f{i}_{side}", (0.53 * s + dx * s, 0.06 + dy, 0.86 + dz), (0.009, 0.009))
        E(f"palm_{side}", f"f{i}_{side}")
    J(f"thumb_{side}",  (0.57 * s, 0.00, 0.83), (0.010, 0.010))
    E(f"palm_{side}", f"thumb_{side}")
    for a, b in [("neck_base", f"clav_{side}"), (f"clav_{side}", f"shoulder_{side}"),
                 (f"shoulder_{side}", f"elbow_{side}"), (f"elbow_{side}", f"wrist_{side}"),
                 (f"wrist_{side}", f"palm_{side}")]:
        E(a, b)

    # legs: long, with an extra-mobile digitigrade hint
    J(f"hip_{side}",    (0.10 * s, 0, 0.90),  (0.085, 0.085))
    J(f"knee_{side}",   (0.12 * s, 0.02, 0.50), (0.055, 0.055))
    J(f"ankle_{side}",  (0.12 * s, 0.03, 0.09), (0.032, 0.035))
    J(f"toe_{side}",    (0.12 * s, -0.12, 0.03), (0.032, 0.015))
    E("pelvis", f"hip_{side}")
    E(f"hip_{side}", f"knee_{side}")
    E(f"knee_{side}", f"ankle_{side}")
    E(f"ankle_{side}", f"toe_{side}")

names = list(joints.keys())
idx = {n: i for i, n in enumerate(names)}
verts = [joints[n][0] for n in names]
edge_idx = [(idx[a], idx[b]) for a, b in edges]

mesh = bpy.data.meshes.new(NAME + "_mesh")
mesh.from_pydata(verts, edge_idx, [])
mesh.update()
body = bpy.data.objects.new(NAME, mesh)
bpy.context.collection.objects.link(body)
bpy.context.view_layer.objects.active = body
body.select_set(True)

# ---------------------------------------------------------------- skin modifier
skin = body.modifiers.new("Skin", 'SKIN')
skin.use_smooth_shade = True
skin.branch_smoothing = 0.8
sv = mesh.skin_vertices[0].data
for n, i in idx.items():
    sv[i].radius = joints[n][1]
sv[idx["pelvis"]].use_root = True

# Slight asymmetric-free hourglass: make waist narrow in X, hips wider
sv[idx["waist"]].radius = (0.085, 0.07)

sub = body.modifiers.new("Subsurf", 'SUBSURF')
sub.levels = SUBSURF_VIEW
sub.render_levels = SUBSURF_RENDER

# ---------------------------------------------------------------- face detail
def add_uv_sphere(name, loc, scale, rot=(0, 0, 0), segs=48, rings=24):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=segs, ring_count=rings, location=loc)
    o = bpy.context.active_object
    o.name = name
    o.scale = scale
    o.rotation_euler = [math.radians(a) for a in rot]
    bpy.ops.object.shade_smooth()
    return o


eyes = []
for s, side in ((1, "L"), (-1, "R")):
    # large almond eyes, angled up and outward
    eye = add_uv_sphere(f"{NAME}_Eye_{side}", (0.052 * s, -0.082, 1.85),
                        (0.040, 0.026, 0.078), rot=(0, 18 * s * -1, 0))
    eyes.append(eye)

# nostril slits (small dark ellipsoids pushed into the face)
slits = []
for s, side in ((1, "L"), (-1, "R")):
    sl = add_uv_sphere(f"{NAME}_Nostril_{side}", (0.012 * s, -0.098, 1.775),
                       (0.005, 0.008, 0.016), segs=16, rings=8)
    slits.append(sl)

# brow ridge / cheekbone hint blobs (will blend after Subsurf; refine in sculpt)
accents = []
for s, side in ((1, "L"), (-1, "R")):
    cb = add_uv_sphere(f"{NAME}_Cheek_{side}", (0.055 * s, -0.070, 1.775),
                       (0.030, 0.018, 0.020), segs=24, rings=12)
    accents.append(cb)

# ---------------------------------------------------------------- materials
def principled(mat):
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    out.location = (600, 0)
    bsdf.location = (300, 0)
    return nt, bsdf


def set_in(bsdf, names, value):
    for n in names:
        if n in bsdf.inputs:
            bsdf.inputs[n].default_value = value
            return


# Skin: noise-driven color variation, subsurface scattering, fine pore bump
skin_mat = bpy.data.materials.new(NAME + "_Skin")
nt, bsdf = principled(skin_mat)

tex = nt.nodes.new("ShaderNodeTexCoord")
tex.location = (-900, 0)
noise = nt.nodes.new("ShaderNodeTexNoise")
noise.location = (-700, 150)
noise.inputs["Scale"].default_value = 18
noise.inputs["Detail"].default_value = 10
ramp = nt.nodes.new("ShaderNodeValToRGB")
ramp.location = (-480, 150)
ramp.color_ramp.elements[0].color = SKIN_COLOR
ramp.color_ramp.elements[1].color = ACCENT_COLOR
ramp.color_ramp.elements[0].position = 0.35
ramp.color_ramp.elements[1].position = 0.75
pores = nt.nodes.new("ShaderNodeTexNoise")
pores.location = (-700, -200)
pores.inputs["Scale"].default_value = 900
pores.inputs["Detail"].default_value = 3
bump = nt.nodes.new("ShaderNodeBump")
bump.location = (-200, -250)
bump.inputs["Strength"].default_value = 0.15
bump.inputs["Distance"].default_value = 0.002

nt.links.new(tex.outputs["Object"], noise.inputs["Vector"])
nt.links.new(tex.outputs["Object"], pores.inputs["Vector"])
nt.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
nt.links.new(pores.outputs["Fac"], bump.inputs["Height"])
nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

bsdf.inputs["Roughness"].default_value = 0.42
set_in(bsdf, ["Subsurface Weight", "Subsurface"], 0.25)
set_in(bsdf, ["Subsurface Radius"], (0.6, 0.25, 0.35))
set_in(bsdf, ["Specular IOR Level", "Specular"], 0.45)
set_in(bsdf, ["Sheen Weight", "Sheen"], 0.15)
body.data.materials.append(skin_mat)

# Eyes: deep glossy iris with clearcoat "wet" look
eye_mat = bpy.data.materials.new(NAME + "_Eye")
nt, ebsdf = principled(eye_mat)
ebsdf.inputs["Base Color"].default_value = (0.01, 0.01, 0.03, 1)
ebsdf.inputs["Roughness"].default_value = 0.03
set_in(ebsdf, ["Coat Weight", "Clearcoat"], 1.0)
set_in(ebsdf, ["Coat Roughness", "Clearcoat Roughness"], 0.0)
set_in(ebsdf, ["Specular IOR Level", "Specular"], 1.0)
set_in(ebsdf, ["Emission Color", "Emission"], (0.10, 0.35, 0.60, 1))
set_in(ebsdf, ["Emission Strength"], 0.15)
for e in eyes:
    e.data.materials.append(eye_mat)

dark_mat = bpy.data.materials.new(NAME + "_Dark")
nt, dbsdf = principled(dark_mat)
dbsdf.inputs["Base Color"].default_value = (0.01, 0.01, 0.015, 1)
dbsdf.inputs["Roughness"].default_value = 0.6
for s_ in slits:
    s_.data.materials.append(dark_mat)

for c in accents:
    c.data.materials.append(skin_mat)

# ---------------------------------------------------------------- finish
parts = [body] + eyes + slits + accents
for o in bpy.data.objects:
    o.select_set(False)

if APPLY_MODIFIERS:
    bpy.context.view_layer.objects.active = body
    for m in list(body.modifiers):
        bpy.ops.object.modifier_apply(modifier=m.name)

# Parent everything under an empty for easy handling
root = bpy.data.objects.new(NAME + "_Root", None)
bpy.context.collection.objects.link(root)
for o in parts:
    o.parent = root

# Simple studio setup
if not any(o.type == 'LIGHT' for o in bpy.data.objects):
    bpy.ops.object.light_add(type='AREA', location=(2.2, -3, 3))
    key = bpy.context.active_object
    key.data.energy = 600
    key.data.size = 2.5
    key.rotation_euler = (math.radians(60), 0, math.radians(35))
    bpy.ops.object.light_add(type='AREA', location=(-3, 2, 2))
    rim = bpy.context.active_object
    rim.data.energy = 350
    rim.data.color = (0.5, 0.6, 1.0)
    rim.rotation_euler = (math.radians(70), 0, math.radians(-130))

if not bpy.context.scene.camera:
    bpy.ops.object.camera_add(location=(0, -4.2, 1.1),
                              rotation=(math.radians(88), 0, 0))
    bpy.context.scene.camera = bpy.context.active_object

bpy.context.scene.render.engine = 'CYCLES'
bpy.context.scene.cycles.samples = 128

print(f"{NAME}: base mesh built. Next: Multires + sculpt face, retopo, rig, bake textures.")
