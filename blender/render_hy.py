import bpy
from mathutils import Vector
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath="assets/nova_hunyuan_shape.glb")
objs=[o for o in bpy.context.scene.objects if o.type=='MESH']
print("MESHES", [(o.name, len(o.data.polygons)) for o in objs])
mins=Vector((1e9,)*3); maxs=Vector((-1e9,)*3)
for o in objs:
    for c in o.bound_box:
        w=o.matrix_world @ Vector(c)
        for i in range(3):
            mins[i]=min(mins[i],w[i]); maxs[i]=max(maxs[i],w[i])
print("BOUNDS", list(mins), list(maxs))
mat=bpy.data.materials.new("clay"); mat.use_nodes=True
bsdf=mat.node_tree.nodes["Principled BSDF"]
bsdf.inputs["Base Color"].default_value=(0.75,0.72,0.70,1)
bsdf.inputs["Roughness"].default_value=0.55
for o in objs:
    o.data.materials.clear(); o.data.materials.append(mat)
scene=bpy.context.scene
scene.render.engine='CYCLES'; scene.cycles.samples=32
scene.cycles.use_denoising=True
scene.render.resolution_x=640; scene.render.resolution_y=800
world=bpy.data.worlds.new("W"); scene.world=world; world.use_nodes=True
world.node_tree.nodes["Background"].inputs[0].default_value=(0.02,0.04,0.09,1)
def light(loc,energy,size=2):
    d=bpy.data.lights.new("L",'AREA'); d.energy=energy; d.shape='DISK'; d.size=size
    o=bpy.data.objects.new("L",d); scene.collection.objects.link(o); o.location=loc
    o.rotation_euler=((Vector((0,0,0.9))-Vector(loc)).to_track_quat('-Z','Y')).to_euler()
h=maxs.z-mins.z; cx=(mins.x+maxs.x)/2; cy=(mins.y+maxs.y)/2
light((cx+2,cy-3,mins.z+h*0.9),900); light((cx-2.5,cy-2,mins.z+h*0.6),350)
light((cx,cy+3,mins.z+h),600)
cam=bpy.data.cameras.new("C"); co=bpy.data.objects.new("C",cam)
scene.collection.objects.link(co); scene.camera=co
def shot(name,loc,target,lens=50):
    co.location=loc; cam.lens=lens
    co.rotation_euler=((Vector(target)-Vector(loc)).to_track_quat('-Z','Y')).to_euler()
    scene.render.filepath=f"assets/{name}.png"
    bpy.ops.render.render(write_still=True)
shot("nova_hy_full_front",(cx,cy-h*2.2,mins.z+h*0.55),(cx,cy,mins.z+h*0.5))
shot("nova_hy_full_back",(cx,cy+h*2.2,mins.z+h*0.55),(cx,cy,mins.z+h*0.5))
shot("nova_hy_portrait",(cx+0.15,cy-h*0.62,mins.z+h*0.93),(cx,cy,mins.z+h*0.88),60)
bpy.ops.wm.save_as_mainfile(filepath="assets/nova_hunyuan.blend")
print("DONE")
