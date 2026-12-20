"""Render Nova idle/talk loops from assets/nova_3d.blend.

Frames land in assets/anim/idle_XX.png and talk_XX.png (512x512),
played by the agent window when the Nova 3D skin is active.
Run: blender -b assets/nova_3d.blend --python blender/animate_nova.py
"""
import math
import os

import bpy
from mathutils import Vector

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "assets", "anim")
os.makedirs(OUT, exist_ok=True)

rig = bpy.data.objects["NovaRig"]
scene = bpy.context.scene
scene.render.engine = "CYCLES"  # Eevee needs EGL, absent headless
scene.cycles.samples = 12
scene.cycles.use_denoising = True
scene.render.resolution_x = 384
scene.render.resolution_y = 384
if os.environ.get("NOVA_GPU"):  # Cat's PC: render on his GPU
    prefs = bpy.context.preferences.addons["cycles"].preferences
    for backend in ("OPTIX", "CUDA", "HIP", "ONEAPI", "METAL"):
        try:
            prefs.compute_device_type = backend
            prefs.get_devices()
            gpus = [d for d in prefs.devices if d.type != "CPU"]
            if gpus:
                for d in prefs.devices:
                    d.use = d.type != "CPU"
                scene.cycles.device = "GPU"
                scene.cycles.samples = 32
                scene.render.resolution_x = 512
                scene.render.resolution_y = 512
                print("GPU", backend, [d.name for d in gpus], flush=True)
                break
        except Exception as exc:  # noqa: BLE001
            print("GPU backend", backend, "unavailable:", exc, flush=True)
scene.render.resolution_percentage = 100

cam_data = bpy.data.cameras.new("AnimCam")
cam_data.lens = 55
cam = bpy.data.objects.new("AnimCam", cam_data)
scene.collection.objects.link(cam)
cam.location = (0.16, -0.88, 1.56)
direction = Vector((0, -0.05, 1.43)) - cam.location
cam.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
scene.camera = cam

BASE = {name: tuple(rig.pose.bones[name].rotation_euler)
        for name in ("head", "neck02", "spine03", "jaw")}


def pose(head_z=0.0, head_x=0.0, neck_x=0.0, spine_x=0.0, jaw_x=0.0):
    vals = {"head": (head_x, 0.0, head_z), "neck02": (neck_x, 0.0, 0.0),
            "spine03": (spine_x, 0.0, 0.0), "jaw": (jaw_x, 0.0, 0.0)}
    for name, delta in vals.items():
        bone = rig.pose.bones[name]
        bone.rotation_mode = "XYZ"
        bone.rotation_euler = tuple(b + d for b, d in zip(BASE[name], delta))
    bpy.context.view_layer.update()


def shoot(name):
    scene.render.filepath = os.path.join(OUT, name)
    bpy.ops.render.render(write_still=True)
    print("FRAME", name, flush=True)


# idle: 24-frame breathing + gentle head sway loop (2s at 12fps)
for i in range(16):
    t = i / 16 * 2 * math.pi
    pose(head_z=math.sin(t) * 0.035,
         head_x=math.sin(t * 2) * 0.012,
         spine_x=math.sin(t * 2) * 0.018,
         neck_x=math.sin(t) * 0.015)
    shoot(f"idle_{i:02d}.png")

# talk: 16-frame jaw + nod loop
for i in range(12):
    t = i / 12 * 2 * math.pi
    jaw = (math.sin(t * 3) * 0.5 + 0.5) * 0.16 + \
        (math.sin(t * 7) * 0.5 + 0.5) * 0.05
    pose(head_z=math.sin(t) * 0.02,
         head_x=math.sin(t * 2) * 0.02,
         spine_x=math.sin(t * 2) * 0.01,
         jaw_x=jaw)
    shoot(f"talk_{i:02d}.png")

pose()
print("ANIM DONE")
