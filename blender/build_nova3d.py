"""Build Nova in realistic 3D: MPFB2 (MakeHuman, github.com/
makehumancommunity/mpfb2) human base shaped toward Nova, procedural
long wavy hair with purple streak, d20 tee, nose ring, crescent
jewelry, default rig. Run headless with MPFB extension installed:

  blender -b --factory-startup -noaudio --python build_nova3d.py

Outputs assets/nova_3d.blend, assets/nova_3d.glb, portrait + full-body
renders. Nova is an AI-generated persona (GalaxyWrites)."""
import bpy, addon_utils, importlib, sys, math, random, os
from mathutils import Vector

random.seed(7)
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "assets")
addon_utils.enable("bl_ext.user_default.mpfb", default_set=True)


def dyn(pkg, key):
    for m in sys.modules:
        if m.endswith(pkg):
            return getattr(importlib.import_module(m), key)
    raise RuntimeError(pkg)


HumanService = dyn("mpfb.services.humanservice", "HumanService")
TargetService = dyn("mpfb.services.targetservice", "TargetService")
HOP = dyn("mpfb.entities.objectproperties", "HumanObjectProperties")

bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete()

h = HumanService.create_human()
for k, v in [("gender", 1.0), ("age", 0.45), ("muscle", 0.35),
             ("weight", 0.42), ("height", 0.52), ("caucasian", 0.9),
             ("african", 0.05), ("asian", 0.05)]:
    try:
        HOP.set_value(k, v, entity_reference=h)
    except Exception as e:
        print("prop", k, e)
TargetService.reapply_macro_details(h)
# facial targets toward Nova: oval face, cheekbones, almond eyes,
# straight smaller nose, fuller lips, slight smile
LocationService = dyn("mpfb.services.locationservice", "LocationService")
_troot = LocationService.get_mpfb_data("targets")
for _cat, _name, _w in [
        ("head", "head-oval", 0.5),
        ("cheek", "l-cheek-bones-incr", 0.45),
        ("cheek", "r-cheek-bones-incr", 0.45),
        ("cheek", "l-cheek-volume-incr", 0.3),
        ("cheek", "r-cheek-volume-incr", 0.3),
        ("chin", "chin-width-decr", 0.3),
        ("chin", "chin-height-decr", 0.2),
        ("eyes", "l-eye-scale-incr", 0.35),
        ("eyes", "r-eye-scale-incr", 0.35),
        ("eyes", "l-eye-height2-incr", 0.3),
        ("eyes", "r-eye-height2-incr", 0.3),
        ("eyebrows", "eyebrows-angle-up", 0.25),
        ("eyebrows", "eyebrows-trans-down", 0.15),
        ("nose", "nose-scale-horiz-decr", 0.25),
        ("nose", "nose-volume-decr", 0.2),
        ("nose", "nose-nostrils-width-decr", 0.2),
        ("mouth", "mouth-upperlip-volume-incr", 0.45),
        ("mouth", "mouth-lowerlip-volume-incr", 0.45),
        ("mouth", "mouth-scale-horiz-incr", 0.15),
        ("mouth", "mouth-cupidsbow-incr", 0.3),
        ("mouth", "mouth-angles-up", 0.25),
        ("forehead", "forehead-scale-vert-decr", 0.15)]:
    try:
        TargetService.load_target(
            h, os.path.join(_troot, _cat, _name + ".target.gz"), weight=_w)
    except Exception as e:
        print("target", _name, e)
h.name = "Nova"
rig = HumanService.add_builtin_rig(h, "default")
rig.name = "NovaRig"

# pose: arms relaxed down (A-pose -> natural stand)
bpy.context.view_layer.objects.active = rig
bpy.ops.object.mode_set(mode='POSE')
for bone_name, ang in (("upperarm01.L", 0.85), ("upperarm01.R", -0.85),
                       ("lowerarm01.L", 0.18), ("lowerarm01.R", -0.18)):
    pb = rig.pose.bones.get(bone_name)
    if pb:
        pb.rotation_mode = 'XYZ'
        pb.rotation_euler.y = ang
bpy.ops.object.mode_set(mode='OBJECT')

# ---------------------------------------------------------------- materials
def mat(name, color, rough=0.6, metallic=0.0, sss=0.0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (*color, 1)
    bsdf.inputs["Roughness"].default_value = rough
    bsdf.inputs["Metallic"].default_value = metallic
    if sss:
        bsdf.inputs["Subsurface Weight"].default_value = sss
        bsdf.inputs["Subsurface Radius"].default_value = (0.9, 0.35, 0.25)
        bsdf.inputs["Subsurface Scale"].default_value = 0.012
    return m


SKIN = mat("NovaSkin", (0.48, 0.26, 0.16), 0.55, sss=0.35)
LIPS = mat("NovaLips", (0.26, 0.04, 0.04), 0.45)
TEE = mat("NovaTee", (0.0015, 0.0015, 0.002), 0.95)
JEANS = mat("NovaJeans", (0.004, 0.008, 0.035), 0.9)
SHOES = mat("NovaShoes", (0.03, 0.03, 0.035), 0.7)
HAIR = mat("NovaHair", (0.006, 0.004, 0.003), 0.68)
PURPLE = mat("NovaStreak", (0.09, 0.012, 0.30), 0.45)
SILVER = mat("Silver", (0.8, 0.82, 0.85), 0.25, metallic=1.0)
GOLD = mat("Gold", (0.83, 0.62, 0.2), 0.3, metallic=1.0)
WHITE = mat("EyeWhite", (0.95, 0.94, 0.92), 0.25)
IRIS = mat("Iris", (0.23, 0.11, 0.04), 0.2)


# project Nova's portrait onto the face (aligned texture baked from
# nova_idle.png: freckles, brows, makeup, lip colour)
def _face_projection(material):
    nt = material.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    base = tuple(bsdf.inputs["Base Color"].default_value)
    tc = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(tc.outputs["Object"], sep.inputs["Vector"])

    def math(op, a=None, b=None):
        n = nt.nodes.new("ShaderNodeMath")
        n.operation = op
        if a is not None:
            if hasattr(a, "name"):
                nt.links.new(a, n.inputs[0])
            else:
                n.inputs[0].default_value = a
        if b is not None:
            n.inputs[1].default_value = b
        return n.outputs[0]

    u = math('DIVIDE', math('ADD', sep.outputs["X"], 0.08), 0.16)
    v = math('DIVIDE', math('SUBTRACT', sep.outputs["Z"], 1.392), 0.24)
    comb = nt.nodes.new("ShaderNodeCombineXYZ")
    nt.links.new(u, comb.inputs["X"])
    nt.links.new(v, comb.inputs["Y"])
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = bpy.data.images.load(
        os.path.join(OUT, "nova_face_texture.png"))
    tex.extension = 'CLIP'
    nt.links.new(comb.outputs["Vector"], tex.inputs["Vector"])
    geo = nt.nodes.new("ShaderNodeNewGeometry")
    nsep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(geo.outputs["Normal"], nsep.inputs["Vector"])
    mr = nt.nodes.new("ShaderNodeMapRange")
    mr.inputs["From Min"].default_value = -0.10
    mr.inputs["From Max"].default_value = -0.55
    mr.inputs["To Min"].default_value = 0.0
    mr.inputs["To Max"].default_value = 1.0
    nt.links.new(nsep.outputs["Y"], mr.inputs["Value"])
    fac = math('MULTIPLY', tex.outputs["Alpha"], 1.0)
    mul = nt.nodes.new("ShaderNodeMath")
    mul.operation = 'MULTIPLY'
    nt.links.new(fac, mul.inputs[0])
    nt.links.new(mr.outputs["Result"], mul.inputs[1])
    mix = nt.nodes.new("ShaderNodeMixRGB")
    mix.inputs["Color1"].default_value = base
    nt.links.new(mul.outputs[0], mix.inputs["Fac"])
    nt.links.new(tex.outputs["Color"], mix.inputs["Color2"])
    nt.links.new(mix.outputs["Color"], bsdf.inputs["Base Color"])


_face_projection(SKIN)

for m in (SKIN, LIPS, TEE, JEANS, SHOES):
    h.data.materials.append(m)
IDX = {m.name: i for i, m in enumerate(h.data.materials)}

# clothing/skin by face position (front is -Y; posed mesh via depsgraph)
for mod in h.modifiers:
    if mod.type == 'MASK':
        mod.show_viewport = False
bpy.context.view_layer.update()
deps = bpy.context.evaluated_depsgraph_get()
ev = h.evaluated_get(deps)
posed = [ev.matrix_world @ v.co for v in ev.data.vertices]
for poly in h.data.polygons:
    c = sum((posed[i] for i in poly.vertices), Vector()) / len(poly.vertices)
    name = "NovaSkin"
    if c.z < 0.09:
        name = "NovaShoes"
    elif c.z < 0.93 and abs(c.x) < 0.24:
        name = "NovaJeans"
    elif 0.92 < c.z < 1.405 and (abs(c.x) < 0.235 or
                                 (c.z > 1.26 and abs(c.x) < 0.34)):
        name = "NovaTee"
    pass  # lips: natural shading (painted patch read as a wound)
    poly.material_index = IDX[name]
for mod in h.modifiers:  # helper geometry back under the mask
    if mod.type == 'MASK':
        mod.show_viewport = True
bpy.context.view_layer.update()

# ---------------------------------------------------------------- helpers
def group_center(obj, gname):
    gi = obj.vertex_groups[gname].index
    pts = [obj.matrix_world @ v.co for v in obj.data.vertices
           if any(g.group == gi and g.weight > 0.5 for g in v.groups)]
    return sum(pts, Vector()) / len(pts), pts


def add_sphere(name, loc, scale, material):
    bpy.ops.mesh.primitive_uv_sphere_add(location=loc, segments=32,
                                         ring_count=16)
    o = bpy.context.active_object
    o.name = name
    o.scale = scale
    bpy.ops.object.transform_apply(scale=True)
    o.data.materials.append(material)
    bpy.ops.object.shade_smooth()
    return o


# eyeballs flush in sockets; portrait texture carries iris/brows
for side, gname in (("L", "helper-l-eye"), ("R", "helper-r-eye")):
    c, _ = group_center(h, gname)
    add_sphere(f"Eye{side}", (c.x, c.y - 0.002, c.z),
               (0.0135, 0.0135, 0.0135), WHITE)

# ---------------------------------------------------------------- hair
# scalp as ellipsoid over the skull (helper-hair is a long volume,
# not a scalp, so sample mathematically)
scalp = []
C = Vector((0, -0.045, 1.562))
R = Vector((0.089, 0.099, 0.106))
while len(scalp) < 1100:
    d = Vector((random.gauss(0, 1), random.gauss(0, 1),
                random.gauss(0, 1)))
    if d.length < 0.01:
        continue
    d.normalize()
    if d.z < -0.15:
        continue
    if d.y < -0.30:  # face opening: no front strands
        continue
    scalp.append(C + Vector((d.x * R.x, d.y * R.y, d.z * R.z)))
strands = {"NovaHair": [], "NovaStreak": []}
for p in scalp:
    p = Vector(p) + Vector((random.uniform(-0.004, 0.004),
                            random.uniform(-0.004, 0.004),
                            random.uniform(-0.003, 0.003)))
    length = random.uniform(0.52, 0.72)
    phase = random.uniform(0, 6.28)
    # drape: horizontal position moves out to the hair silhouette,
    # front strands sweep back off the face, z drops slowly at first
    side = 1 if p.x >= 0 else -1
    tx = side * max(abs(p.x) + 0.02, random.uniform(0.095, 0.125))
    ty = max(p.y, -0.015) if p.y < 0 else p.y + 0.02
    pts = []
    for i in range(8):
        t = i / 7
        ease = t * t * (3 - 2 * t)
        wave = math.sin(phase + t * 9.0) * 0.017 * t
        q = Vector((p.x + (tx - p.x) * ease + wave,
                    p.y + (ty - p.y) * ease + wave * 0.4,
                    p.z - length * (t ** 1.35)))
        if q.z > 1.46:  # stay outside the skull ellipsoid
            f = math.sqrt(max(0.0, 1 - ((q.z - 1.562) / 0.108) ** 2))
            rx, ry = 0.095 * f, 0.104 * f
            rel = Vector((q.x, q.y + 0.045, 0))
            e = (rel.x / rx) ** 2 + (rel.y / ry) ** 2 if rx > 0.01 else 9
            if e < 1.06:
                k = math.sqrt(1.06 / max(e, 0.001))
                q.x, q.y = rel.x * k, rel.y * k - 0.045
        pts.append(q)
    key = "NovaStreak" if 0.035 < p.x < 0.078 and p.y < -0.06 \
        else "NovaHair"
    strands[key].append(pts)

for name, material in (("NovaHair", HAIR), ("NovaStreak", PURPLE)):
    cu = bpy.data.curves.new(name, 'CURVE')
    cu.dimensions = '3D'
    cu.bevel_depth = 0.00145
    cu.bevel_resolution = 2
    for pts in strands[name]:
        sp = cu.splines.new('POLY')
        sp.points.add(len(pts) - 1)
        for i, q in enumerate(pts):
            sp.points[i].co = (*q, 1)
    o = bpy.data.objects.new(name, cu)
    bpy.context.collection.objects.link(o)
    cu.materials.append(material)
    print(name, "strands", len(strands[name]))

# scalp cap so no skin shows through hair


# hair shell (wig volume): ellipsoid, face cut out, wavy hem,
# purple streak section, procedural strand stripes
bpy.ops.mesh.primitive_uv_sphere_add(location=(0, -0.045, 1.515),
                                     segments=48, ring_count=32)
shell = bpy.context.active_object
shell.name = "NovaHairShell"
shell.scale = (0.118, 0.136, 0.215)
bpy.ops.object.transform_apply(scale=True)
bpy.ops.object.shade_smooth()
shell.data.materials.append(HAIR)
shell.data.materials.append(PURPLE)
import bmesh as _bm2
bpy.context.view_layer.objects.active = shell
bpy.ops.object.mode_set(mode='EDIT')
bm = _bm2.from_edit_mesh(shell.data)
for v in bm.verts:
    w = shell.matrix_world @ v.co
    ang = math.atan2(w.y + 0.028, w.x)
    if w.z < 1.62:  # wave the silhouette, stronger toward the hem
        d = math.sin(ang * 9 + w.z * 9) * 0.006 * max(0.0, 1.62 - w.z) * 2.2
        r = math.hypot(w.x, w.y + 0.045) or 1
        v.co.x += w.x / r * d
        v.co.y += (w.y + 0.045) / r * d
    hem = 1.20 + 0.05 * math.sin(ang * 7 + 1.3)
    face_cut = w.y < -0.100 and w.z < 1.590 and abs(w.x) < 0.070
    v.select = face_cut or w.z < hem
_bm2.update_edit_mesh(shell.data)
bpy.ops.mesh.delete(type='VERT')
bpy.ops.object.mode_set(mode='OBJECT')
for poly in shell.data.polygons:
    c = shell.matrix_world @ poly.center
    if 0.045 < c.x < 0.086 and c.y < -0.050:
        poly.material_index = 1
sol = shell.modifiers.new("sol", 'SOLIDIFY')
sol.thickness = 0.004
# strand stripes on hair materials
for hm in (HAIR, PURPLE):
    nt = hm.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    wave = nt.nodes.new("ShaderNodeTexWave")
    wave.wave_type = 'BANDS'
    wave.bands_direction = 'Z'
    wave.inputs["Scale"].default_value = 55
    wave.inputs["Distortion"].default_value = 6
    wave.inputs["Detail"].default_value = 3
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.7
    bump.inputs["Distance"].default_value = 0.002
    nt.links.new(wave.outputs["Color"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    bsdf.inputs["Sheen Weight"].default_value = 0.0

# ---------------------------------------------------------------- jewelry
# nose ring (her left nostril)
bpy.ops.mesh.primitive_torus_add(
    location=(0.018, -0.162, 1.502), major_radius=0.0055,
    minor_radius=0.0012, rotation=(0, math.radians(80), 0))
ring = bpy.context.active_object
ring.name = "NoseRing"
ring.data.materials.append(SILVER)

# crescent earring + necklace pendant: torus arcs
def crescent(name, loc, r, material, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_torus_add(location=loc, major_radius=r,
                                     minor_radius=r * 0.16, rotation=rot)
    o = bpy.context.active_object
    o.name = name
    # cut a wedge: delete verts in one quadrant -> crescent-ish arc
    bpy.context.view_layer.objects.active = o
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.ops.mesh.select_all(action='DESELECT')
    bpy.ops.object.mode_set(mode='OBJECT')
    keep = []
    for v in o.data.vertices:
        a = math.atan2(v.co.y, v.co.x)
        keep.append(not (-0.6 < a < 1.5))
    bpy.ops.object.mode_set(mode='EDIT')
    import bmesh
    bm = bmesh.from_edit_mesh(o.data)
    for v in bm.verts:
        v.select = not keep[v.index]
    bmesh.update_edit_mesh(o.data)
    bpy.ops.mesh.delete(type='VERT')
    bpy.ops.object.mode_set(mode='OBJECT')
    o.data.materials.append(material)
    return o


crescent("Earring", (0.098, -0.055, 1.505), 0.013, GOLD,
         rot=(0, math.radians(90), 0))
crescent("Pendant", (0, -0.148, 1.345), 0.016, GOLD,
         rot=(math.radians(15), 0, math.radians(115)))

# ---------------------------------------------------------------- d20 decal
try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    Image = None
if Image:
    img = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pts = [(128, 18), (228, 82), (196, 218), (60, 218), (28, 82)]
    d.polygon(pts, outline=(150, 80, 230, 255), width=9)
    d.line([pts[0], (128, 128)], fill=(150, 80, 230, 255), width=5)
    d.line([pts[1], (128, 128)], fill=(150, 80, 230, 255), width=5)
    d.line([pts[4], (128, 128)], fill=(150, 80, 230, 255), width=5)
    try:
        font = ImageFont.truetype(
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 64)
    except Exception:
        font = ImageFont.load_default()
    d.text((128, 150), "20", fill=(190, 130, 255, 255), font=font,
           anchor="mm")
    path = "/tmp/nova_d20.png"
    img.save(path)
    bpy.ops.mesh.primitive_plane_add(location=(0, -0.152, 1.27),
                                     rotation=(math.radians(82), 0, 0))
    decal = bpy.context.active_object
    decal.name = "D20Decal"
    decal.dimensions = (0.13, 0.13, 0)
    m = bpy.data.materials.new("D20")
    m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    tex = m.node_tree.nodes.new("ShaderNodeTexImage")
    tex.image = bpy.data.images.load(path)
    m.node_tree.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    m.node_tree.links.new(tex.outputs["Alpha"], bsdf.inputs["Alpha"])
    bsdf.inputs["Roughness"].default_value = 0.8
    decal.data.materials.append(m)

# ---------------------------------------------------------------- studio
bpy.ops.mesh.primitive_plane_add(size=8, location=(0, 0.6, 0))
floor = bpy.context.active_object
floor.data.materials.append(mat("Floor", (0.008, 0.01, 0.025), 0.9))
world = bpy.data.worlds.new("W")
bpy.context.scene.world = world
world.use_nodes = True
world.node_tree.nodes["Background"].inputs[0].default_value = \
    (0.02, 0.03, 0.06, 1)
world.node_tree.nodes["Background"].inputs[1].default_value = 0.6


def light(name, loc, energy, color=(1, 1, 1)):
    ld = bpy.data.lights.new(name, 'AREA')
    ld.energy = energy
    ld.color = color
    ld.shape = 'DISK'
    ld.size = 1.2
    o = bpy.data.objects.new(name, ld)
    o.location = loc
    bpy.context.collection.objects.link(o)
    o.rotation_euler = (Vector((0, 0, 1.2)) - Vector(loc)) \
        .to_track_quat('-Z', 'Y').to_euler()
    return o


light("Key", (-1.6, -2.2, 2.2), 150, (1, 0.95, 0.9))
light("Fill", (1.8, -1.6, 1.4), 90, (0.85, 0.9, 1))
light("Rim", (0.8, 1.6, 2.4), 160, (0.7, 0.5, 1))
light("Face", (0.2, -1.3, 1.65), 18, (1, 0.96, 0.92))

cam_data = bpy.data.cameras.new("Cam")
cam = bpy.data.objects.new("Cam", cam_data)
bpy.context.collection.objects.link(cam)
bpy.context.scene.camera = cam


def shoot(name, loc, target, lens=55):
    cam.location = loc
    cam_data.lens = lens
    cam.rotation_euler = (Vector(target) - Vector(loc)) \
        .to_track_quat('-Z', 'Y').to_euler()
    sc = bpy.context.scene
    sc.render.engine = 'CYCLES'
    sc.cycles.samples = 48
    sc.cycles.use_denoising = True
    sc.render.resolution_x = 720
    sc.render.resolution_y = 960
    sc.render.filepath = os.path.join(OUT, name)
    bpy.ops.render.render(write_still=True)
    print("RENDERED", name)


shoot("nova_3d_portrait.png", (0.35, -1.05, 1.58), (0, -0.05, 1.47), 60)
if not os.environ.get("NOVA_PORTRAIT_ONLY"):
    shoot("nova_3d_full.png", (0.7, -3.1, 1.15), (0, 0, 0.85), 50)

bpy.ops.wm.save_as_mainfile(filepath=os.path.join(OUT, "nova_3d.blend"))
# GLB export (hair curves convert automatically)
bpy.ops.object.select_all(action='SELECT')
bpy.ops.export_scene.gltf(filepath=os.path.join(OUT, "nova_3d.glb"),
                          export_format='GLB')
print("NOVA3D DONE")
