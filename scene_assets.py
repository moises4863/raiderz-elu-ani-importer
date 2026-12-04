# SPDX-License-Identifier: GPL-3.0-or-later
"""Convert parsed ELU and ANI data into Blender geometry and actions."""

from bisect import bisect_right
from collections import defaultdict
from pathlib import Path
import json
import math
import struct

import bpy
import numpy as np
from bpy_extras import anim_utils
from mathutils import Matrix, Quaternion, Vector

IDENTITY = Matrix.Identity(4)
TEMP_DATA = ("objects", "collections", "armatures", "meshes", "shape_keys", "actions", "materials", "images")


def absolute_path(value):
    return Path(bpy.path.abspath(value)).expanduser().resolve()


def snapshot():
    return {name: {block.as_pointer() for block in getattr(bpy.data, name)} for name in TEMP_DATA}


def discard_new_data(before):
    for name in TEMP_DATA:
        blocks = getattr(bpy.data, name)
        unused = [block for block in blocks if block.as_pointer() not in before[name]
                  and (name in {"objects", "collections"} or not block.users)]
        if unused:
            bpy.data.batch_remove(ids=unused)


def matrix(raw):
    return Matrix(raw.get_matrix_as_tuples()).transposed()

def vector(raw):
    return Vector(raw.get_vec_data_as_tuple())

def quaternion(raw):
    q = Quaternion((raw.W,raw.X,raw.Y,raw.Z))
    return q.normalized() if q.magnitude>0.000001 else Quaternion()

def ordering(parents):
    ordered=[]
    pending=dict(parents)
    available={None}
    while pending:
        before=len(pending)
        for name,parent in list(pending.items()):
            if parent in available:
                ordered.append(name)
                available.add(name)
                del pending[name]
        if len(pending)==before:
            raise ValueError(f"Invalid node hierarchy {list(pending.items())[:4]}")
    return ordered

def base_trs(node):
    if node.LocalMatrix is not None:
        return matrix(node.LocalMatrix).decompose()
    scale_bits=node.BaseScale.get_vec_data_as_tuple()
    scale=Vector(struct.unpack("<3f",struct.pack("<3i",*scale_bits)))
    return vector(node.BaseTranslation),quaternion(node.BaseRotation),scale

def new_curve(bag,path,index,frames,values,interpolation="LINEAR"):
    curve=bag.fcurves.new(path,index=index)
    points=curve.keyframe_points
    points.add(len(frames))
    components=np.column_stack((frames,values)).astype(np.float32)
    points.foreach_set("co",components.ravel())
    for point in points:
        point.interpolation=interpolation
    curve.update()

def track(keys,initial,get):
    values={0:initial}
    for key in keys:
        values[key.Frame]=get(key)
    times=sorted(values)
    return times,[values[t] for t in times]

def sample(track,tick,is_rotation=False):
    times,values=track
    left=bisect_right(times,tick)-1
    if left<0: return values[0]
    if left==len(times)-1 or times[left]==tick: return values[left]
    mix=(tick-times[left])/(times[left+1]-times[left])
    if is_rotation:
        return values[left].slerp(values[left+1],mix)
    return values[left].lerp(values[left+1],mix)

def mesh_object(collection,node,rig,mats,transform,elu_nodes,warnings):
    mesh=bpy.data.meshes.new(node.NodeName)
    obj=bpy.data.objects.new(node.NodeName,mesh)
    collection.objects.link(obj)
    filtered=[]
    for poly in node.PolygonTable:
        indices=[d.p for d in poly.FaceSubDatas]
        if len(set(indices))>=3 and min(indices)>=0 and max(indices)<node.PointsCount:
            filtered.append((poly,indices))
    if not filtered:
        bpy.data.objects.remove(obj,do_unlink=True)
        bpy.data.meshes.remove(mesh)
        return None
    mesh.from_pydata([transform @ vector(p) for p in node.PointsTable],[],[p[1] for p in filtered])
    mesh.update()
    for mat in mats:
        mesh.materials.append(mat)
    coords=node.TexCoordTable
    uv=mesh.uv_layers.new(name="UVMap") if coords else None
    uv2_data=node.TexCoordExtraTable
    uv2=mesh.uv_layers.new(name="UVMap_2") if uv2_data else None
    normals=[]
    normal_data=node.NormalsTable
    normal_matrix=transform.to_3x3().inverted_safe().transposed()
    invalid_uvs = 0
    for poly,(raw,_) in zip(mesh.polygons,filtered):
        poly.use_smooth=True
        if 0<=raw.MaterialID<len(mats):
            poly.material_index=raw.MaterialID
        for corner,raw_corner in zip(poly.loop_indices,raw.FaceSubDatas):
            if uv is not None and 0<=raw_corner.uv<len(coords):
                p=coords[raw_corner.uv]
                if math.isfinite(p.X) and math.isfinite(p.Y):
                    uv.uv[corner].vector=(p.X,1-p.Y)
                else:
                    uv.uv[corner].vector=(0.0,0.0)
                    invalid_uvs += 1
            if uv2 is not None and 0<=raw_corner.uv2<len(uv2_data):
                p=uv2_data[raw_corner.uv2]
                if math.isfinite(p.X) and math.isfinite(p.Y):
                    uv2.uv[corner].vector=(p.X,1-p.Y)
                else:
                    uv2.uv[corner].vector=(0.0,0.0)
                    invalid_uvs += 1
            if normal_data:
                normal=normal_matrix @ vector(normal_data[raw_corner.n]) if 0<=raw_corner.n<len(normal_data) else Vector()
                normals.append(tuple(normal.normalized()))
    if normals and len(normals)==len(mesh.loops):
        mesh.normals_split_custom_set(normals)
    if invalid_uvs:
        warnings.append(f"{node.NodeName}: {invalid_uvs} invalid UV coordinates set to (0, 0)")
    if rig is not None:
        groups={}
        for vertex in mesh.vertices:
            links=defaultdict(float)
            if vertex.index<len(node.PhysiqueTable):
                for item in node.PhysiqueTable[vertex.index].PhysiqueSubDatas:
                    if 0<=item.cid<len(node.BoneTableIndices):
                        index=node.BoneTableIndices[item.cid]
                        if 0<=index<len(elu_nodes) and item.weight>0:
                            links[elu_nodes[index].NodeName]+=item.weight
            if not links: links[node.NodeName]=1.0
            total=sum(links.values())
            for name,weight in links.items():
                if name not in groups:
                    groups[name]=obj.vertex_groups.new(name=name)
                groups[name].add([vertex.index],weight/total,"REPLACE")
        mod=obj.modifiers.new("Armature","ARMATURE")
        mod.object=rig
        mod.use_vertex_groups=True
    return obj

def skeletal_bake(rig,name,clips,ordered,parents,world,frames):
    rig.animation_data_create()
    action=bpy.data.actions.new(name)
    rig.animation_data.action=action
    slot=action.slots.new("OBJECT",rig.name)
    rig.animation_data.action_slot=slot
    bag=anim_utils.action_ensure_channelbag_for_slot(action,slot)
    corrections={name:world[name].inverted_safe() @ rig.data.bones[name].matrix_local for name in ordered}
    for name in ordered:
        bone=rig.pose.bones[name]
        bone.rotation_mode="QUATERNION"
        ori=clips.get(name)
        if ori:
            available = any(t.Data for t in (ori.PositionKeyTrack,ori.RotationKeyTrack,ori.ScaleKeyTrack))
            t,r,s=base_trs(ori)
            channels=(track(ori.PositionKeyTrack.Data,t,lambda key:vector(key.Vector)),
                      track(ori.RotationKeyTrack.Data,r,lambda key:quaternion(key.Quat)),
                      track(ori.ScaleKeyTrack.Data,s,lambda key:vector(key.Vector)))
        else:
            available=False
            channels=None
        vis=ori.VisKeyTrack.Data if ori else []
        if vis:
            bone["RaiderZ_Visibility_Keys"]=json.dumps([[k.Frame,k.Vis] for k in vis],separators=(",",":"))
        if not available and not channels:
            continue
        ticks=[f*160 for f in frames] if available else [0]
        f=frames if available else frames[:1]
        parent=parents[name]
        blender_local=rig.data.bones[name].matrix_local
        if parent:
            blender_local=rig.data.bones[parent].matrix_local.inverted() @ blender_local
        inverse_parent=corrections[parent].inverted_safe() if parent else IDENTITY
        left=blender_local.inverted_safe() @ inverse_parent
        correction=corrections[name]
        values=[]
        previous=None
        for tick in ticks:
            p,r,s=channels
            local=Matrix.LocRotScale(sample(p,tick),sample(r,tick,True),sample(s,tick))
            basis=left @ local @ correction
            if not all(math.isfinite(value) for row in basis for value in row):
                raise ValueError(f"Non-finite transformations in {name}")
            loc,rot,scale=basis.decompose()
            if previous is not None and previous.dot(rot)<0:
                rot.negate()
            previous=rot
            values.append((*loc,*rot,*scale))
        vals=np.array(values)
        for suffix,cols in (("location",range(3)),("rotation_quaternion",range(3,7)),("scale",range(7,10))):
            path=bone.path_from_id(suffix)
            for local_i,i in enumerate(cols):
                if len(vals)>1 and np.max(np.abs(vals[:,i]-vals[0,i]))>0.0000006:
                    new_curve(bag,path,local_i,f,vals[:,i])
                else:
                    new_curve(bag,path,local_i,[frames[0]],[vals[0,i]])
    action.use_frame_range=True
    action.frame_start,action.frame_end=frames[0],frames[-1]

def add_vertex_anim(obj,node,frames):
    by_time=dict(zip(node.VertexFrame,node.VertexTable))
    if not by_time: return 0
    count=len(obj.data.vertices)
    if not all(len(shape)==count for shape in by_time.values()):
        raise ValueError(f"Vertex count mismatch in {node.Name}: mesh {count}, clip {node.Vertex_V_Count}")
    obj.shape_key_add(name="Basis",from_mix=False)
    key_id=obj.data.shape_keys
    key_id.animation_data_create()
    action=bpy.data.actions.new(node.Name+"_vertex")
    key_id.animation_data.action=action
    slot=action.slots.new("KEY",key_id.name)
    key_id.animation_data.action_slot=slot
    bag=anim_utils.action_ensure_channelbag_for_slot(action,slot)
    times=sorted(by_time)
    weights=np.zeros((len(times),len(frames)),np.float32)
    for i,f in enumerate(frames):
        t=f*160
        left=bisect_right(times,t)-1
        if left<0: weights[0,i]=1
        elif left==len(times)-1 or times[left]==t: weights[left,i]=1
        else:
            amount=(t-times[left])/(times[left+1]-times[left])
            weights[left,i]=1-amount
            weights[left+1,i]=amount
    for i,t in enumerate(times):
        shape=obj.shape_key_add(name=f"Frame_{t/160:07.2f}",from_mix=False)
        points=np.array([vector(v) for v in by_time[t]],dtype=np.float32)
        shape.data.foreach_set("co",points.ravel())
        new_curve(bag,shape.path_from_id("value"),0,frames,weights[i])
    action.use_frame_range=True
    action.frame_start,action.frame_end=frames[0],frames[-1]
    return len(times)


def add_rig(context, collection, name, ordered, parents, world):
    armature = bpy.data.armatures.new(name)
    rig = bpy.data.objects.new(name + "_rig", armature)
    collection.objects.link(rig)
    context.view_layer.objects.active = rig
    rig.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        for name in ordered:
            bone = armature.edit_bones.new(name)
            if bone.name != name:
                raise ValueError(f"Bone name cannot be preserved in Blender: {name}")
            if parents[name]:
                bone.parent = armature.edit_bones[parents[name]]
            bone.tail = (0, 0.5, 0)
            bind = world[name]
            if abs(bind.determinant()) < 1e-12:
                loc, rot, _scale = bind.decompose()
                bind = Matrix.LocRotScale(loc, rot, Vector((1, 1, 1)))
            bone.matrix = bind
            bone.length = max(bone.length, 0.01)
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")
    return rig


def build_geometry(context, name, model, raw_nodes, skeletal_nodes, use_rig, loader):
    collection = bpy.data.collections.new(name)
    context.scene.collection.children.link(collection)
    collection["raiderz_asset"] = True
    collection["raiderz_name"] = name
    if model:
        collection["raiderz_elu"] = str(model)

    warnings = []
    parents = {node.NodeName: node.NodeParentName or None for node in raw_nodes}
    rest = {node.NodeName: matrix(node.LocalMatrix) for node in raw_nodes}
    if "" in skeletal_nodes and "" not in rest:
        warnings.append("Ignored an unnamed ANI skeleton node")
    for node_name, channel in skeletal_nodes.items():
        if node_name and node_name not in rest:
            parents[node_name] = channel.ParentName or None
            rest[node_name] = Matrix.LocRotScale(*base_trs(channel))
    external = {parent for parent in parents.values() if parent and parent not in parents}
    if external:
        warnings.append("Missing ELU/ANI parent nodes: " + ", ".join(sorted(external)))
        parents = {child: None if parent in external else parent for child, parent in parents.items()}
    ordered = ordering(parents)
    world = {}
    for node_name in ordered:
        parent = parents[node_name]
        world[node_name] = world[parent] @ rest[node_name] if parent else rest[node_name]

    rig = None
    if ordered and use_rig:
        rig = add_rig(context, collection, name, ordered, parents, world)
    materials = loader.load(model, warnings) if model else []
    objects = {}
    for node in raw_nodes:
        if node.PointsCount <= 0 or not node.PolygonTable:
            continue
        obj = mesh_object(collection, node, rig, materials, world[node.NodeName], raw_nodes, warnings)
        if obj:
            objects[node.NodeName] = obj
    return collection, rig, objects, ordered, parents, world, warnings


def visibility_tracks(raw_nodes, clips, rig, objects, prefer_bones=False):
    baseline = {node.NodeName: float(node.BaseVisibility) for node in raw_nodes}
    for node_name in baseline.keys() | clips.keys():
        channel = clips.get(node_name)
        track = [(key.Frame, key.Vis) for key in channel.VisKeyTrack.Data] if channel else []
        start = baseline.get(node_name, 1.0)
        if not track and start == 1.0:
            continue
        bone = rig.pose.bones.get(node_name) if rig else None
        target = (bone or objects.get(node_name)) if prefer_bones else (objects.get(node_name) or bone)
        if target:
            yield target, {"base": start, "keys": track}


def build_asset(context, name, model, raw_nodes, clip, loader):
    """Create an independent collection for one model and animation pair."""
    clips = clip.nodes if clip else {}
    vertex_animation = clip is not None and clip.kind == 1
    skeletal_nodes = clips if not vertex_animation else {}
    if model and skeletal_nodes and not any(node.NodeName in skeletal_nodes for node in raw_nodes):
        raise ValueError(f"{model.name}: no common node names with animation {name}")
    collection, rig, objects, ordered, parents, world, warnings = build_geometry(
        context, name, model, raw_nodes, skeletal_nodes, not vertex_animation, loader,
    )

    if clip:
        frames = list(range(clip.end + 1))
        if vertex_animation:
            shapes = 0
            for node_name, channel in clips.items():
                if not channel.VertexTable:
                    continue
                obj = objects.get(node_name)
                if obj is None:
                    if model:
                        warnings.append(f"Vertex-animation node missing from ELU: {node_name}")
                        continue
                    mesh = bpy.data.meshes.new(node_name)
                    mesh.from_pydata([vector(p) for p in channel.VertexTable[0]], [], [])
                    obj = bpy.data.objects.new(node_name, mesh)
                    collection.objects.link(obj)
                    objects[node_name] = obj
                shapes += add_vertex_anim(obj, channel, frames)
            if shapes == 0:
                raise ValueError("ANI contains no usable vertex-animation tracks for this model")
        else:
            skeletal_bake(rig, name, clips, ordered, parents, world, frames)

    for target, data in visibility_tracks(raw_nodes, clips, rig, objects):
        target["raiderz_visibility"] = json.dumps(data, separators=(",", ":"))
    if not collection.objects:
        raise ValueError("The selected file did not produce Blender objects")
    collection["raiderz_animated"] = bool(clip)
    collection["raiderz_frame_end"] = clip.end if clip else 0
    context.view_layer.update()
    return collection, rig, warnings

