"""Alien Nova v2 from Cat's 3D character blueprint.

Transforms the realistic MPFB human base (assets/nova_3d.blend) into the
blueprint alien: blue-grey SSS skin, cranial ridges, pointed ears, green
eyes, dark collar armor. Renders portrait/full/front/side/back + the six
expression sprites and idle/talk loops the agent window plays.
"""
import bpy
import math
import os
from mathutils import Vector

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(ROOT, "assets")

bpy.ops.wm.open_mainfile(filepath=os.path.join(ASSETS, "nova_3d.blend"))
scene = bpy.context.scene

for name in ("Nova.long01", "Nova.shoes01", "Plane", "NoseRing",
             "Earring"):
    ob = bpy.data.objects.get(name)
    if ob:
        bpy.data.objects.remove(ob, do_unlink=True)

body = bpy.data.objects["Nova"]
rig = bpy.data.objects["NovaRig"]
suit = bpy.data.objects["Nova.female_casualsuit01"]


def mat(name, color, rough=0.45, metallic=0.0, sss=0.0, sss_color=None):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (*color, 1)
    bsdf.inputs["Roughness"].default_value = rough
    bsdf.inputs["Metallic"].default_value = metallic
    if sss and "Subsurface Weight" in bsdf.inputs:
        bsdf.inputs["Subsurface Weight"].default_value = sss
        if sss_color and "Subsurface Radius" in bsdf.inputs:
            bsdf.inputs["Subsurface Radius"].default_value = sss_color
    return m


# --- alien skin: blue-grey, fine noise bump, SSS ---
skin = mat("AlienSkin", (0.30, 0.40, 0.52), rough=0.42, sss=0.12,
           sss_color=(0.25, 0.45, 0.70))
nt = skin.node_tree
bsdf = nt.nodes["Principled BSDF"]
texco = nt.nodes.new("ShaderNodeTexCoord")
noise = nt.nodes.new("ShaderNodeTexNoise")
noise.inputs["Scale"].default_value = 260.0
noise.inputs["Detail"].default_value = 4.0
noise.inputs["Roughness"].default_value = 0.75
bump = nt.nodes.new("ShaderNodeBump")
bump.inputs["Strength"].default_value = 0.22
bump.inputs["Distance"].default_value = 0.0015
nt.links.new(texco.outputs["Object"], noise.inputs["Vector"])
nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
# subtle mottling into base color
ramp = nt.nodes.new("ShaderNodeValToRGB")
ramp.color_ramp.elements[0].color = (0.020, 0.045, 0.095, 1)
ramp.color_ramp.elements[1].color = (0.065, 0.115, 0.20, 1)
big_noise = nt.nodes.new("ShaderNodeTexNoise")
big_noise.inputs["Scale"].default_value = 7.0
big_noise.inputs["Detail"].default_value = 3.0
nt.links.new(texco.outputs["Object"], big_noise.inputs["Vector"])
nt.links.new(big_noise.outputs["Fac"], ramp.inputs["Fac"])
nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])

lips = mat("AlienLips", (0.16, 0.20, 0.34), rough=0.35, sss=0.3,
           sss_color=(0.2, 0.3, 0.6))
body.data.materials.clear()
for _ in range(5):
    body.data.materials.append(skin)
for poly in body.data.polygons:
    if poly.material_index > 0:
        poly.material_index = 0

# --- outfit: dark leather/metal armor suit ---
armor = mat("AlienArmor", (0.05, 0.045, 0.06), rough=0.38, metallic=0.55)
suit.data.materials.clear()
suit.data.materials.append(armor)

# --- eyes: green iris ---
eye_mat = mat("AlienEye", (0.10, 0.22, 0.12), rough=0.12)
eye_mat.node_tree.nodes["Principled BSDF"].inputs[
    "Emission Color"].default_value = (0.05, 0.18, 0.08, 1)
eye_mat.node_tree.nodes["Principled BSDF"].inputs[
    "Emission Strength"].default_value = 0.35
for name in ("EyeL", "EyeR"):
    ob = bpy.data.objects[name]
    ob.data.materials.clear()
    ob.data.materials.append(eye_mat)
    ob.scale = (1.25, 1.25, 1.35)

ridge_mat = mat("AlienRidge", (0.05, 0.09, 0.17), rough=0.5, sss=0.4,
                sss_color=(0.2, 0.4, 0.65))


def parent_head(ob):
    pass  # static: bone parenting offset the parts off the skull


# --- cranial ridges: swept tubes front-to-back over the skull ---
# head bounds x +-0.113, y -0.168..0.055, z 1.421..1.667; front is -Y
def ridge(x_off, height, radius, y0=-0.108, y1=0.042):
    pts = []
    for i in range(17):
        t = i / 16
        y = y0 + (y1 - y0) * t
        dome = math.sin(math.pi * (0.10 + 0.80 * t))
        z = 1.534 + height * dome
        x = x_off * (0.5 + 0.5 * dome)
        pts.append(Vector((x, y, z)))
    verts, faces = [], []
    SEG = 10
    for i, c in enumerate(pts):
        taper = math.sin(math.pi * (0.08 + 0.84 * i / 16)) ** 0.5
        r = radius * max(0.25, taper)
        for j in range(SEG):
            a = 2 * math.pi * j / SEG
            verts.append((c.x + r * math.cos(a), c.y,
                          c.z + r * 0.75 * math.sin(a)))
    for i in range(len(pts) - 1):
        for j in range(SEG):
            k = (j + 1) % SEG
            faces.append((i * SEG + j, i * SEG + k,
                          (i + 1) * SEG + k, (i + 1) * SEG + j))
    me = bpy.data.meshes.new("Ridge")
    me.from_pydata(verts, [], faces)
    me.update()
    for poly in me.polygons:
        poly.use_smooth = True
    ob = bpy.data.objects.new("CranialRidge", me)
    scene.collection.objects.link(ob)
    ob.data.materials.append(ridge_mat)
    return ob


ridge(0.0, 0.132, 0.012)
for s in (-1, 1):
    ridge(s * 0.036, 0.124, 0.010)
    ridge(s * 0.068, 0.106, 0.009)
    ridge(s * 0.092, 0.082, 0.007)

# --- pointed ears ---
for s in (-1, 1):
    bpy.ops.mesh.primitive_cone_add(
        radius1=0.019, radius2=0.001, depth=0.072, vertices=24,
        location=(s * 0.112, -0.010, 1.552))
    ear = bpy.context.active_object
    ear.name = "AlienEar"
    ear.scale = (1.0, 0.42, 1.0)
    ear.rotation_euler = (math.radians(-38), s * math.radians(52),
                          s * math.radians(-18))
    bpy.ops.object.transform_apply(scale=True)
    ear.data.materials.append(skin)
    parent_head(ear)

# --- high collar armor: lathe around neck, taller at back ---
profile = [(0.078, 1.330), (0.096, 1.365), (0.088, 1.405),
           (0.080, 1.445), (0.084, 1.475)]
verts, faces = [], []
SEG = 48
for i in range(SEG):
    a = 2 * math.pi * i / SEG
    back = max(0.0, math.sin(a))  # +Y is back
    for r, z in profile:
        front = max(0.0, -math.sin(a))
        zz = (z + back * 0.075 * ((z - 1.330) / 0.145)
              - front * 0.045 * ((z - 1.330) / 0.145))
        verts.append((r * math.cos(a), -0.045 + r * math.sin(a), zz))
for i in range(SEG):
    j = (i + 1) % SEG
    for k in range(len(profile) - 1):
        faces.append((i * len(profile) + k, j * len(profile) + k,
                      j * len(profile) + k + 1, i * len(profile) + k + 1))
me = bpy.data.meshes.new("Collar")
me.from_pydata(verts, [], faces)
me.update()
for poly in me.polygons:
    poly.use_smooth = True
collar = bpy.data.objects.new("CollarArmor", me)
scene.collection.objects.link(collar)
collar.data.materials.append(
    mat("CollarMetal", (0.035, 0.028, 0.022), rough=0.34, metallic=0.85))
sol = collar.modifiers.new("Solidify", 'SOLIDIFY')
sol.thickness = 0.006
bpy.context.view_layer.objects.active = collar
bpy.ops.object.modifier_apply(modifier=sol.name)


# pendant stays (Nova's crescent), gold
pend = bpy.data.objects.get("Pendant")

# --- render setup: cinematic dark blueprint lighting ---
scene.render.engine = 'CYCLES'
scene.cycles.samples = 32
scene.cycles.use_denoising = True
scene.render.film_transparent = False
world = bpy.data.worlds.new("W")
scene.world = world
world.use_nodes = True
world.node_tree.nodes["Background"].inputs[0].default_value = (
    0.008, 0.02, 0.045, 1)
world.node_tree.nodes["Background"].inputs[1].default_value = 0.7


def light(loc, energy, color=(1, 1, 1), size=1.2):
    d = bpy.data.lights.new("L", 'AREA')
    d.energy = energy
    d.color = color
    d.shape = 'DISK'
    d.size = size
    o = bpy.data.objects.new("L", d)
    scene.collection.objects.link(o)
    o.location = loc
    o.rotation_euler = ((Vector((0, -0.05, 1.45)) - Vector(loc))
                        .to_track_quat('-Z', 'Y')).to_euler()
    return o


light((1.1, -1.6, 2.1), 90, (0.85, 0.92, 1.0))
light((-1.4, -0.9, 1.7), 35, (0.55, 0.75, 1.0))
light((0.4, 1.6, 2.2), 120, (0.45, 0.70, 1.0))
light((0, -2.2, 1.2), 25, (1.0, 0.9, 0.8))

cam_data = bpy.data.cameras.new("C")
cam = bpy.data.objects.new("C", cam_data)
scene.collection.objects.link(cam)
scene.camera = cam


def shot(path, loc, target, lens=55, res=(720, 900), transparent=False):
    scene.render.resolution_x, scene.render.resolution_y = res
    scene.render.film_transparent = transparent
    cam.location = loc
    cam_data.lens = lens
    cam.rotation_euler = ((Vector(target) - Vector(loc))
                          .to_track_quat('-Z', 'Y')).to_euler()
    scene.render.filepath = path
    bpy.ops.render.render(write_still=True)


shot(os.path.join(ASSETS, "alien_nova_portrait.png"),
     (0.22, -1.05, 1.58), (0, -0.04, 1.47), 62)
QUICK = os.environ.get("QUICK")
if not QUICK:
    shot(os.path.join(ASSETS, "alien_nova_full.png"),
         (0.35, -3.1, 1.15), (0, 0, 0.88), 50, res=(640, 960))
shot(os.path.join(ASSETS, "alien_blueprint_front.png"),
     (0, -1.0, 1.55), (0, -0.04, 1.50), 60, res=(640, 800))
shot(os.path.join(ASSETS, "alien_blueprint_side.png"),
     (1.0, -0.05, 1.55), (0, -0.04, 1.50), 60, res=(640, 800))
shot(os.path.join(ASSETS, "alien_blueprint_back.png"),
     (0, 1.0, 1.55), (0, -0.04, 1.50), 60, res=(640, 800))

if QUICK:
    print("DONE")
    raise SystemExit
# --- expression sprites + loops via head/jaw pose, transparent bg ---
head_bone = rig.pose.bones['head']
jaw_bone = rig.pose.bones['jaw']
for pb in (head_bone, jaw_bone):
    pb.rotation_mode = 'XYZ'


def pose(head_x=0.0, head_z=0.0, jaw=0.0):
    head_bone.rotation_euler = (math.radians(head_x), 0,
                                math.radians(head_z))
    jaw_bone.rotation_euler = (math.radians(jaw), 0, 0)
    bpy.context.view_layer.update()


SPRITE_CAM = ((0.10, -0.92, 1.56), (0, -0.04, 1.46))
poses = {
    "idle": dict(),
    "blink": dict(head_x=2.5),
    "talk": dict(jaw=7),
    "think": dict(head_z=6, head_x=-3),
    "happy": dict(head_z=-4, jaw=3),
    "sleep": dict(head_x=9, head_z=3),
}
for name, kw in poses.items():
    pose(**kw)
    shot(os.path.join(ASSETS, f"alien_{name}.png"),
         *SPRITE_CAM, 62, res=(560, 700), transparent=True)
pose()

os.makedirs(os.path.join(ASSETS, "anim_alien"), exist_ok=True)
for i in range(16):  # idle: breathing sway + blink dip
    t = i / 16 * 2 * math.pi
    pose(head_x=1.6 * math.sin(t) + (2.5 if i in (11, 12) else 0),
         head_z=1.2 * math.sin(t + 1))
    shot(os.path.join(ASSETS, "anim_alien", f"idle_{i:02d}.png"),
         *SPRITE_CAM, 62, res=(420, 525), transparent=True)
for i in range(12):  # talk: jaw cycle
    pose(jaw=3.5 + 3.5 * math.sin(i / 12 * 4 * math.pi),
         head_x=1.0 * math.sin(i / 12 * 2 * math.pi))
    shot(os.path.join(ASSETS, "anim_alien", f"talk_{i:02d}.png"),
         *SPRITE_CAM, 62, res=(420, 525), transparent=True)
pose()

bpy.ops.wm.save_as_mainfile(
    filepath=os.path.join(ASSETS, "alien_nova.blend"))
bpy.ops.export_scene.gltf(
    filepath=os.path.join(ASSETS, "alien_nova.glb"),
    export_format='GLB')
print("DONE")
