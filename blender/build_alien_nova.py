"""Build Alien Nova from Cat's alien_avatar.py and render agent assets.

Run: blender -b --factory-startup --python blender/build_alien_nova.py
Outputs (assets/): alien_{idle,blink,talk,think,happy,sleep}.png,
anim_alien/{idle,talk}_NN.png, alien_nova_portrait.png,
alien_nova_full.png, alien_nova.blend, alien_nova.glb
"""
import bpy
import math
import os
from mathutils import Vector

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
ASSETS = os.path.join(ROOT, "assets")

# Clean scene first: the generator only removes its own objects, and the
# default Cube/Light/Camera would block the model and steal the studio setup.
bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete()

exec(compile(open(os.path.join(HERE, "alien_avatar.py")).read(),
             "alien_avatar.py", "exec"))

body = bpy.data.objects["Alien_Female"]
root = bpy.data.objects["Alien_Female_Root"]
eyes = [bpy.data.objects["Alien_Female_Eye_L"],
        bpy.data.objects["Alien_Female_Eye_R"]]

# --- proportions: a touch more presence (hips/chest/head) -----------------
sv = body.data.skin_vertices[0].data
# vertex order follows the generator's joints dict insertion order
order = ["pelvis", "waist", "chest", "neck_base", "neck", "head_base",
         "head_mid", "head_top", "chin"]
bigger = {"pelvis": (0.17, 0.11), "chest": (0.15, 0.10),
          "head_base": (0.085, 0.10), "head_mid": (0.108, 0.115),
          "head_top": (0.096, 0.104)}
for name, rad in bigger.items():
    sv[order.index(name)].radius = rad

for e in eyes:  # slightly smaller, deep violet glow
    e.scale = (0.026, 0.018, 0.046)
eye_bsdf = bpy.data.materials["Alien_Female_Eye"].node_tree.nodes[
    "Principled BSDF"]
eye_bsdf.inputs["Base Color"].default_value = (0.015, 0.005, 0.04, 1)
for key, val in (("Emission Color", (0.22, 0.07, 0.55, 1)),
                 ("Emission", (0.22, 0.07, 0.55, 1)),
                 ("Emission Strength", 0.10)):
    if key in eye_bsdf.inputs:
        eye_bsdf.inputs[key].default_value = val


def mat(name, color, rough=0.4, metallic=0.0, emission=None, estr=0.0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metallic
    if emission:
        for key in ("Emission Color", "Emission"):
            if key in b.inputs:
                b.inputs[key].default_value = (*emission, 1)
        if "Emission Strength" in b.inputs:
            b.inputs["Emission Strength"].default_value = estr
    return m


violet = mat("Nova_VioletDress", (0.16, 0.05, 0.30), 0.32)
gold = mat("Nova_Gold", (0.85, 0.55, 0.15), 0.25, 1.0,
           (0.5, 0.3, 0.05), 0.25)
lip_mat = mat("Nova_Lips", (0.30, 0.08, 0.38), 0.25)
hair_mat = mat("Nova_Tendrils", (0.07, 0.03, 0.16), 0.55)
streak_mat = mat("Nova_PurpleStreak", (0.30, 0.10, 0.62), 0.4,
                 emission=(0.2, 0.05, 0.5), estr=0.25)


def add_sphere(name, loc, scale, material):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16,
                                         location=loc)
    o = bpy.context.active_object
    o.name = name
    o.scale = scale
    bpy.ops.object.shade_smooth()
    o.data.materials.append(material)
    o.parent = root
    return o


skin_ramp = bpy.data.materials["Alien_Female_Skin"].node_tree.nodes[
    "Color Ramp"].color_ramp
skin_ramp.elements[0].color = (0.10, 0.36, 0.44, 1)
skin_ramp.elements[1].color = (0.32, 0.16, 0.52, 1)
for side in ("L", "R"):
    bpy.data.objects[f"Alien_Female_Cheek_{side}"].hide_render = True

# lips (talk animation scales these)
lips = add_sphere("Alien_Nova_Lips", (0, -0.090, 1.752),
                  (0.023, 0.011, 0.008), lip_mat)

# hair-like violet tendrils down the back + one purple streak (Nova's)
for i, x in enumerate((-0.075, -0.045, -0.015, 0.015, 0.045, 0.075)):
    t = add_sphere(f"Alien_Nova_Tendril_{i}", (x, 0.085, 1.72),
                   (0.015, 0.015, 0.32), hair_mat)
    t.rotation_euler = (math.radians(6), math.radians(x * 60), 0)
streak = add_sphere("Alien_Nova_Streak", (0.10, 0.05, 1.70),
                    (0.006, 0.006, 0.26), streak_mat)
streak.rotation_euler = (math.radians(-4), math.radians(7), 0)
cap = add_sphere("Alien_Nova_HairCap", (0, 0.065, 1.96),
                 (0.098, 0.085, 0.100), hair_mat)

# dress: bodice + skirt cone + gold waist trim
add_sphere("Alien_Nova_Bodice", (0, -0.005, 1.34), (0.150, 0.098, 0.135),
           violet)
bpy.ops.mesh.primitive_cone_add(vertices=48, radius1=0.21, radius2=0.115,
                                depth=0.62, location=(0, 0, 0.98))
skirt = bpy.context.active_object
skirt.name = "Alien_Nova_Skirt"
skirt.scale = (1.0, 0.74, 1.0)
bpy.ops.object.shade_smooth()
skirt.data.materials.append(violet)
skirt.parent = root
bpy.ops.mesh.primitive_torus_add(major_radius=0.115, minor_radius=0.008,
                                 major_segments=48, minor_segments=8,
                                 location=(0, 0, 1.24))
trim = bpy.context.active_object
trim.name = "Alien_Nova_WaistTrim"
trim.scale = (1.0, 0.74, 1.0)
trim.data.materials.append(gold)
trim.parent = root

# crescent pendant + earring (Nova's crescent jewelry)
bpy.ops.mesh.primitive_torus_add(major_radius=0.034, minor_radius=0.006,
                                 major_segments=40, minor_segments=8,
                                 abso_major_rad=0.034, abso_minor_rad=0.006,
                                 location=(0, -0.108, 1.43))
pendant = bpy.context.active_object
pendant.name = "Alien_Nova_Pendant"
# trim torus into a crescent arc via vertex delete would need edit mode;
# rotate so the ring reads as a crescent against the bodice instead
import bmesh as _bm
_b = _bm.new(); _b.from_mesh(pendant.data)
_cut = [f for f in _b.faces
        if -0.6 < math.atan2(f.calc_center_median().y,
                             f.calc_center_median().x) < 0.9]
_bm.ops.delete(_b, geom=_cut, context='FACES')
_b.to_mesh(pendant.data); _b.free()
pendant.rotation_euler = (math.radians(78), 0, math.radians(35))
pendant.data.materials.append(gold)
pendant.parent = root
bpy.ops.mesh.primitive_torus_add(major_radius=0.018, minor_radius=0.004,
                                 major_segments=32, minor_segments=8,
                                 location=(0.105, -0.01, 1.80))
earring = bpy.context.active_object
earring.name = "Alien_Nova_Earring"
earring.rotation_euler = (0, math.radians(90), math.radians(30))
earring.data.materials.append(gold)
earring.parent = root

for o in bpy.data.objects:
    if o.type == 'LIGHT':
        o.data.energy *= 0.22

# --- scene / render setup --------------------------------------------------
scene = bpy.context.scene
scene.render.engine = 'CYCLES'
scene.cycles.samples = 32
scene.cycles.device = 'CPU'
scene.cycles.use_denoising = True
scene.render.film_transparent = True
world = bpy.data.worlds.new("NovaWorld")
scene.world = world
world.use_nodes = True
world.node_tree.nodes["Background"].inputs[0].default_value = (
    0.02, 0.05, 0.10, 1)
world.node_tree.nodes["Background"].inputs[1].default_value = 0.5

cam = scene.camera
base_eye_scale = [tuple(e.scale) for e in eyes]
base_eye_loc = [tuple(e.location) for e in eyes]
base_lip_scale = tuple(lips.scale)


def pose(eye_z=1.0, eye_up=0.0, lip=1.0, tilt_z=0.0, tilt_x=0.0,
         bob=0.0):
    for e, bs, bl in zip(eyes, base_eye_scale, base_eye_loc):
        e.scale = (bs[0], bs[1], bs[2] * eye_z)
        e.location = (bl[0], bl[1], bl[2] + eye_up)
    lips.scale = (base_lip_scale[0] * (2 - lip) ** 0.5,
                  base_lip_scale[1], base_lip_scale[2] * lip)
    root.rotation_euler = (math.radians(tilt_x), 0, math.radians(tilt_z))
    root.location = (0, 0, bob)


def render(path, x, y, cam_loc, target, lens):
    cam.location = cam_loc
    direction = Vector(target) - Vector(cam_loc)
    cam.rotation_euler = direction.to_track_quat('-Z', 'Y').to_euler()
    cam.data.lens = lens
    scene.render.resolution_x = x
    scene.render.resolution_y = y
    scene.render.filepath = path
    bpy.ops.render.render(write_still=True)
    print("RENDERED", path)


BUST = ((0.24, -1.30, 1.76), (0, 0, 1.66), 58)
os.makedirs(os.path.join(ASSETS, "anim_alien"), exist_ok=True)

# expression sprites (512, transparent, bust framing like nova_*.png)
sprites = {
    "idle": dict(),
    "blink": dict(eye_z=0.10),
    "talk": dict(lip=1.9, tilt_x=1.5),
    "think": dict(eye_up=0.012, tilt_z=5, tilt_x=-2),
    "happy": dict(eye_z=0.55, lip=0.7, tilt_z=-4),
    "sleep": dict(eye_z=0.06, tilt_x=7, tilt_z=3),
}
for state, kw in sprites.items():
    pose(**kw)
    render(os.path.join(ASSETS, f"alien_{state}.png"), 512, 512, *BUST)

# idle loop: breathing bob + blink
for i in range(16):
    t = i / 16 * 2 * math.pi
    pose(bob=math.sin(t) * 0.006,
         eye_z=0.10 if i in (11, 12) else 1.0,
         tilt_z=math.sin(t) * 1.2)
    render(os.path.join(ASSETS, "anim_alien", f"idle_{i:02d}.png"),
           512, 512, *BUST)

# talk loop: lip movement + head bob (no jaw rig on this mesh)
for i in range(12):
    t = i / 12 * 2 * math.pi
    pose(lip=1.0 + abs(math.sin(t * 2)) * 1.1,
         bob=math.sin(t * 2) * 0.004, tilt_x=1.5 + math.sin(t) * 1.5)
    render(os.path.join(ASSETS, "anim_alien", f"talk_{i:02d}.png"),
           512, 512, *BUST)

pose()
render(os.path.join(ASSETS, "alien_nova_portrait.png"), 720, 960,
       (0.5, -1.7, 1.80), (0, 0, 1.55), 62)
render(os.path.join(ASSETS, "alien_nova_full.png"), 720, 960,
       (0.6, -4.8, 1.10), (0, 0, 1.0), 50)

bpy.ops.wm.save_as_mainfile(
    filepath=os.path.join(ASSETS, "alien_nova.blend"))
for o in bpy.data.objects:
    o.select_set(o.name.startswith(("Alien_Female", "Alien_Nova")))
bpy.context.view_layer.objects.active = body
bpy.ops.export_scene.gltf(
    filepath=os.path.join(ASSETS, "alien_nova.glb"),
    export_format='GLB', use_selection=True, export_apply=True)
print("ALIEN NOVA DONE")
