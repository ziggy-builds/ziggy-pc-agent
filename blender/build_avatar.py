"""Build Ziggy's robot-cat body in Blender and render the desktop sprite set.

Run headless:  blender -b --python build_avatar.py -- <output_dir>
Or open Blender > Scripting > Open this file > Run Script, then render.

Outputs: avatar_<state>.png (transparent, 512x512) + ziggy_avatar.glb
States: idle, blink, talk, think, happy, sleep
"""
import math
import os
import sys

import bpy
from mathutils import Vector

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
OUT = os.path.abspath(argv[0]) if argv else os.path.dirname(os.path.abspath(__file__))
os.makedirs(OUT, exist_ok=True)

# ---- clean scene -----------------------------------------------------------
bpy.ops.object.select_all(action="SELECT")
bpy.ops.object.delete()
for block in (bpy.data.meshes, bpy.data.cameras, bpy.data.lights):
    for item in list(block):
        if item.users == 0:
            block.remove(item)

# ---- materials (GalaxyWrites navy / teal / gold) ---------------------------
def mat(name, rgb, metallic=0.0, roughness=0.45, emission=None, e_strength=0.0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (*rgb, 1.0)
    bsdf.inputs["Metallic"].default_value = metallic
    bsdf.inputs["Roughness"].default_value = roughness
    if emission is not None:
        try:
            bsdf.inputs["Emission Color"].default_value = (*emission, 1.0)
            bsdf.inputs["Emission Strength"].default_value = e_strength
        except KeyError:
            pass
    return m

NAVY = mat("NavyShell", (0.035, 0.07, 0.16), metallic=0.35, roughness=0.32)
TEAL = mat("TealGlow", (0.0, 0.55, 0.55), roughness=0.3,
           emission=(0.0, 0.9, 0.85), e_strength=0.55)
CREAM = mat("CreamFace", (0.92, 0.87, 0.76), roughness=0.55)
GOLD = mat("GoldBell", (0.85, 0.58, 0.12), metallic=0.9, roughness=0.25)
DARK = mat("DarkEye", (0.012, 0.02, 0.035), roughness=0.15)
PINK = mat("PinkNose", (0.85, 0.35, 0.45), roughness=0.4)
WHITE = mat("EyeShine", (1, 1, 1), roughness=0.1,
            emission=(1, 1, 1), e_strength=1.2)

parts = {}

def add(name, kind, loc, scale, material, rot=(0, 0, 0), major=1.0, minor=0.25):
    if kind == "sphere":
        bpy.ops.mesh.primitive_uv_sphere_add(segments=48, ring_count=32, location=loc)
    elif kind == "cone":
        bpy.ops.mesh.primitive_cone_add(vertices=32, location=loc)
    elif kind == "cylinder":
        bpy.ops.mesh.primitive_cylinder_add(vertices=32, location=loc)
    elif kind == "torus":
        bpy.ops.mesh.primitive_torus_add(major_segments=48, minor_segments=16, major_radius=major, minor_radius=minor, location=loc)
    obj = bpy.context.object
    obj.name = name
    obj.scale = scale
    obj.rotation_euler = rot
    if material:
        obj.data.materials.append(material)
    bpy.ops.object.shade_smooth()
    parts[name] = obj
    return obj

D = math.radians
# body + belly
add("Body", "sphere", (0, 0, 0.62), (0.62, 0.52, 0.66), NAVY)
add("Belly", "sphere", (0, -0.34, 0.58), (0.42, 0.26, 0.5), CREAM)
add("ChestLight", "sphere", (0, -0.56, 0.78), (0.11, 0.06, 0.11), TEAL)
# head + face plate
add("Head", "sphere", (0, 0, 1.72), (0.78, 0.68, 0.66), NAVY)
add("Face", "sphere", (0, -0.42, 1.64), (0.6, 0.34, 0.5), CREAM)
# ears (outer + inner)
for side, x in (("L", -0.5), ("R", 0.5)):
    add(f"Ear{side}", "cone", (x, 0.02, 2.38), (0.26, 0.2, 0.42), NAVY,
        rot=(0, D(-14 if side == "L" else 14), 0))
    add(f"EarIn{side}", "cone", (x, -0.13, 2.34), (0.15, 0.1, 0.28), TEAL,
        rot=(0, D(-14 if side == "L" else 14), 0))
# antenna + gold tip
add("Antenna", "cylinder", (0, 0, 2.52), (0.035, 0.035, 0.22), GOLD)
add("AntennaTip", "sphere", (0, 0, 2.78), (0.1, 0.1, 0.1), TEAL)
# eyes + shine
for side, x in (("L", -0.27), ("R", 0.27)):
    add(f"Eye{side}", "sphere", (x, -0.72, 1.78), (0.115, 0.06, 0.16), DARK)
    add(f"Shine{side}", "sphere", (x - 0.035, -0.775, 1.86), (0.035, 0.02, 0.05), WHITE)
# nose + mouth
add("Nose", "sphere", (0, -0.755, 1.58), (0.07, 0.035, 0.045), PINK)
add("Mouth", "sphere", (0, -0.74, 1.44), (0.09, 0.03, 0.028), DARK)
# whiskers
for side, sx in (("L", -1), ("R", 1)):
    for i, dz in enumerate((0.05, -0.04)):
        add(f"Whisker{side}{i}", "cylinder", (sx * 0.52, -0.68, 1.56 + dz),
            (0.008, 0.008, 0.3), CREAM, rot=(0, D(sx * 82), 0))
# collar + bell
add("Collar", "torus", (0, 0, 1.13), (1, 1, 1), TEAL, major=0.52, minor=0.07)
add("Bell", "sphere", (0, -0.52, 1.02), (0.13, 0.13, 0.13), GOLD)
# arms + paws
for side, x in (("L", -0.68), ("R", 0.68)):
    add(f"Arm{side}", "sphere", (x, -0.08, 0.72), (0.17, 0.17, 0.34), NAVY,
        rot=(0, D(18 if side == "L" else -18), 0))
    add(f"Paw{side}", "sphere", (x * 1.14, -0.16, 0.42), (0.16, 0.16, 0.14), TEAL)
# feet
for side, x in (("L", -0.3), ("R", 0.3)):
    add(f"Foot{side}", "sphere", (x, -0.3, 0.1), (0.24, 0.34, 0.12), NAVY)
# tail: torus arc behind, tip teal
add("Tail", "torus", (0.72, 0.34, 0.55), (1, 1, 1), NAVY, rot=(0, D(90), D(-25)), major=0.42, minor=0.09)
add("TailTip", "sphere", (0.78, 0.3, 1.02), (0.13, 0.13, 0.13), TEAL)

# ---- camera + lights -------------------------------------------------------
bpy.ops.object.camera_add(location=(0, -7.2, 1.45))
cam = bpy.context.object
cam.rotation_euler = (D(90), 0, 0)
cam.data.type = "ORTHO"
cam.data.ortho_scale = 3.6
bpy.context.scene.camera = cam

def light(name, loc, energy, size=4.0):
    bpy.ops.object.light_add(type="AREA", location=loc)
    o = bpy.context.object
    o.name = name
    o.data.energy = energy
    o.data.size = size
    direction = Vector((0, 0, 1.2)) - Vector(loc)
    o.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    return o

light("Key", (-3.5, -5, 4.5), 900)
light("Fill", (3.5, -5, 2.0), 350)
light("Rim", (2.5, 3.5, 4.0), 700)

scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.samples = 64
scene.cycles.device = "CPU"
scene.render.resolution_x = 512
scene.render.resolution_y = 512
scene.render.film_transparent = True
scene.render.image_settings.file_format = "PNG"
scene.render.image_settings.color_mode = "RGBA"
world = bpy.data.worlds.new("World")
scene.world = world
world.use_nodes = True
world.node_tree.nodes["Background"].inputs[0].default_value = (0.05, 0.08, 0.14, 1)
world.node_tree.nodes["Background"].inputs[1].default_value = 0.55

# ---- poses -----------------------------------------------------------------
BASE = {n: (tuple(o.location), tuple(o.scale), tuple(o.rotation_euler))
        for n, o in parts.items()}

def reset():
    for n, (loc, scale, rot) in BASE.items():
        o = parts[n]
        o.location, o.scale, o.rotation_euler = loc, scale, rot

def eyes(squash=1.0, dx=0.0, dz=0.0):
    for side in "LR":
        e = parts[f"Eye{side}"]
        e.scale.z = BASE[f"Eye{side}"][1][2] * squash
        e.location.x += dx
        e.location.z += dz
        s = parts[f"Shine{side}"]
        s.scale.z = BASE[f"Shine{side}"][1][2] * squash
        s.location.x += dx
        s.location.z += dz

def pose(state):
    reset()
    if state == "blink":
        eyes(squash=0.08)
    elif state == "talk":
        m = parts["Mouth"]
        m.scale = (0.1, 0.035, 0.11)
        m.location.z -= 0.03
        eyes(squash=0.85)
    elif state == "think":
        eyes(dx=0.05, dz=0.045)
        parts["AntennaTip"].scale = (0.14, 0.14, 0.14)
        parts["Head"].rotation_euler.z = D(4)
    elif state == "happy":
        eyes(squash=0.16)
        parts["Mouth"].scale = (0.14, 0.035, 0.07)
        for side in "LR":
            parts[f"Arm{side}"].location.z += 0.42
            parts[f"Paw{side}"].location.z += 0.62
            parts[f"Paw{side}"].location.x *= 1.12
    elif state == "sleep":
        eyes(squash=0.06)
        parts["Head"].location.z -= 0.09
        parts["Face"].location.z -= 0.09
        for n in ("EarL", "EarR", "EarInL", "EarInR", "Antenna", "AntennaTip",
                  "EyeL", "EyeR", "ShineL", "ShineR", "Nose", "Mouth",
                  "WhiskerL0", "WhiskerL1", "WhiskerR0", "WhiskerR1"):
            parts[n].location.z -= 0.09
        parts["ChestLight"].scale = (0.07, 0.04, 0.07)

for state in ("idle", "blink", "talk", "think", "happy", "sleep"):
    pose(state)
    scene.render.filepath = os.path.join(OUT, f"avatar_{state}.png")
    bpy.ops.render.render(write_still=True)
    print("rendered", state)

reset()
bpy.ops.object.select_all(action="SELECT")
bpy.ops.export_scene.gltf(filepath=os.path.join(OUT, "ziggy_avatar.glb"),
                          export_format="GLB")
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(OUT, "ziggy_avatar.blend"))
print("AVATAR_DONE", OUT)
