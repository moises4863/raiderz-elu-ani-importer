# SPDX-License-Identifier: GPL-3.0-or-later
"""Convert RaiderZ folders to model FBX files and separate animation FBX files."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from os import walk
import json

import bpy
from bpy.props import BoolProperty, StringProperty

from .elu_ani_readers.raidflags import RM_FLAG_BONE_MESH
from .exporter import export_fbx, export_take, preserve_context
from .formats import listed_animations, read_clip, read_model, sibling
from .materials import MaterialLoader
from .scene_assets import (
    absolute_path, add_vertex_anim, build_geometry, discard_new_data, skeletal_bake, snapshot,
    visibility_tracks,
)


@dataclass
class Take:
    name: str
    end: int
    bindings: list
    visibility: dict


def model_clips(model, asset_root, load_listed, log, find_shared):
    paths = []
    for candidate in (model.with_suffix(".ani"), model.with_suffix(model.suffix + ".ani")):
        if path := sibling(candidate):
            paths.append(path.resolve())
    if load_listed:
        try:
            listed, missing = listed_animations(model, asset_root, find_shared)
            paths.extend(listed)
            for name in missing:
                log(f"CLIP MISSING {model}: {name}")
        except (OSError, SyntaxError, ValueError) as error:
            log(f"CLIP LIST ERROR {model}: {error}")
    return dict.fromkeys(paths)


def clip_destinations(paths, folder):
    names = set()
    for path in paths:
        name = path.stem
        if name.casefold().endswith(".elu"):
            name = name[:-4]
        base = name
        suffix = 2
        while name.casefold() in names:
            name = f"{base} ({suffix})"
            suffix += 1
        names.add(name.casefold())
        yield path, folder / (name + ".fbx")


def build_take(name, raw_nodes, clip, rig, objects, ordered, parents, world):
    frames = range(clip.end + 1)
    bindings = []
    skeletal = clip.kind == 2
    if skeletal:
        skeletal_bake(rig, name, clip.nodes, ordered, parents, world, frames)
        anim = rig.animation_data
        bindings.append((rig, anim.action, anim.action_slot))
    else:
        channels = [(objects[node], channel) for node, channel in clip.nodes.items()
                    if node in objects and channel.VertexTable]
        if not channels or any(len(shape) != len(obj.data.vertices)
                               for obj, channel in channels for shape in channel.VertexTable):
            raise ValueError("ANI has no matching vertex tracks or contains a different vertex count")
        for obj, channel in channels:
            add_vertex_anim(obj, channel, frames)
            owner = obj.data.shape_keys
            bindings.append((owner, owner.animation_data.action, owner.animation_data.action_slot))
    visibility = {(isinstance(target, bpy.types.PoseBone), target.name): data
                  for target, data in visibility_tracks(raw_nodes, clip.nodes, rig, objects, prefer_bones=skeletal)}
    return Take(name, clip.end, bindings, visibility)


class Batch:
    def __init__(self, source, output, asset_root, recursive, load_listed, load_textures, overwrite):
        self.source = source
        self.output = output
        self.asset_root = asset_root
        self.load_listed = load_listed
        self.overwrite = overwrite
        self.written = self.skipped = self.failed = self.animations = self.skipped_clips = self.clip_issues = self.index = 0
        self.destinations = set()
        self.loader = MaterialLoader(asset_root, load_textures)
        self.animation_index = None
        self.models = []
        scan_errors = []
        for folder, directories, files in walk(source, onerror=scan_errors.append):
            parent = absolute_path(folder)
            directories[:] = sorted(
                (name for name in directories if recursive and (parent / name).resolve() != output),
                key=str.casefold,
            )
            self.models.extend(parent / name for name in sorted(files, key=str.casefold)
                               if name.casefold().endswith(".elu"))
        if not self.models:
            raise ValueError(f"No ELU models found in {source}")
        output.mkdir(parents=True, exist_ok=True)
        self.log_path = output / "raiderz_batch.log"
        self.log(f"START {datetime.now().astimezone().isoformat(timespec='seconds')} | {source} | {len(self.models)} ELU")
        for error in scan_errors:
            self.log(f"SCAN ERROR {error}")

    def log(self, message):
        if message.startswith(("CLIP ERROR", "CLIP MISSING", "CLIP LIST ERROR")):
            self.clip_issues += 1
        with self.log_path.open("a", encoding="utf-8", errors="backslashreplace") as stream:
            stream.write(message + "\n")

    def find_shared_clip(self, model, name):
        if self.animation_index is None:
            self.animation_index = defaultdict(list)
            for path in self.asset_root.rglob("*.ani", case_sensitive=False):
                if path.is_file():
                    self.animation_index[path.name.casefold()].append(path)
        candidates = self.animation_index.get(name.casefold(), ())
        if len(candidates) == 1:
            return candidates[0]
        for parent in (model.parent, model.parent.parent):
            nearby = [path for path in candidates if path.is_relative_to(parent)]
            if len(nearby) == 1:
                return nearby[0]
            if nearby:
                break
        return None

    def convert(self, context, model, destination, plans, write_model):
        raw_nodes = read_model(model)
        model_names = {node.NodeName for node in raw_nodes}
        skeletal_nodes = {}
        clips = []
        for path, target in plans:
            try:
                clip = read_clip(path)
                if clip.kind == 2 and not model_names.intersection(clip.nodes):
                    raise ValueError("ANI shares no node names with the ELU")
            except Exception as error:
                self.log(f"CLIP ERROR {path}: {error}")
                continue
            if clip.kind == 2:
                for name, channel in clip.nodes.items():
                    skeletal_nodes.setdefault(name, channel)
            clips.append((path, target))
        use_rig = bool(skeletal_nodes) or any(
            node.BoneTableIndices or (node.dwFlag >= 0 and node.dwFlag & RM_FLAG_BONE_MESH)
            for node in raw_nodes
        ) or not any(node.PolygonTable for node in raw_nodes)
        collection, rig, objects, ordered, parents, world, warnings = build_geometry(
            context, model.stem, model, raw_nodes, skeletal_nodes, use_rig, self.loader,
        )
        for warning in dict.fromkeys(warnings):
            self.log(f"MODEL WARNING {model}: {warning}")
        for target, data in visibility_tracks(raw_nodes, {}, rig, objects):
            target["raiderz_visibility"] = json.dumps(data, separators=(",", ":"))
        if write_model:
            destination.parent.mkdir(parents=True, exist_ok=True)
            export_fbx(context, destination, list(collection.objects), collection, include_animation=False)
            self.written += 1
            self.log(f"OK {model.relative_to(self.source)}")
        else:
            self.skipped += 1
            self.log(f"SKIP {destination.relative_to(self.output)}")
        for path, target in clips:
            if not self.overwrite and target.is_file():
                self.skipped_clips += 1
                continue
            before = snapshot()
            try:
                clip = read_clip(path)
                for node, channel in clip.nodes.items():
                    if clip.kind == 1 and channel.VertexTable and node not in objects:
                        self.log(f"CLIP WARNING {path}: vertex track has no ELU mesh ({node})")
                take = build_take(target.stem, raw_nodes, clip, rig, objects, ordered, parents, world)
                collection["raiderz_animated"] = True
                collection["raiderz_frame_end"] = take.end
                target.parent.mkdir(parents=True, exist_ok=True)
                # Vertex animation needs the mesh and morph targets in the animation FBX.
                export_objects = [rig] if clip.kind == 2 else list(collection.objects)
                with export_take(take, rig, export_objects):
                    export_fbx(context, target, export_objects, collection, embed_textures=clip.kind == 1)
                self.animations += 1
                self.log(f"ANI OK {target.relative_to(self.output)}")
            except Exception as error:
                self.log(f"CLIP ERROR {path}: {error}")
            finally:
                if rig and rig.animation_data:
                    rig.animation_data_clear()
                for obj in objects.values():
                    if obj.data.shape_keys:
                        obj.shape_key_clear()
                discard_new_data(before)

    def step(self, context):
        model = self.models[self.index]
        self.index += 1
        destination = (self.output / model.relative_to(self.source)).with_suffix(".fbx")
        key = str(destination).casefold()
        if key in self.destinations:
            self.failed += 1
            self.log(f"MODEL ERROR {model}: duplicate FBX output path {destination}")
            return
        self.destinations.add(key)
        before = None
        try:
            animation_folder = destination.with_name(destination.stem + "_animations")
            paths = model_clips(model, self.asset_root, self.load_listed, self.log, self.find_shared_clip)
            plans = list(clip_destinations(paths, animation_folder))
            write_model = self.overwrite or not destination.is_file()
            if not write_model and all(target.is_file() for _, target in plans):
                self.skipped += 1
                self.skipped_clips += len(plans)
                self.log(f"SKIP {destination.relative_to(self.output)}")
                return
            before = snapshot()
            with preserve_context(context):
                self.convert(context, model, destination, plans, write_model)
        except Exception as error:
            self.failed += 1
            self.log(f"MODEL ERROR {model}: {type(error).__name__}: {error}")
        finally:
            if before is not None:
                self.loader.images.clear()
                discard_new_data(before)

    def summary(self):
        return (f"{self.index}/{len(self.models)} models · {self.written} exported · {self.skipped} skipped · "
                f"{self.failed} failed · {self.animations} animations exported · "
                f"{self.skipped_clips} animations skipped · {self.clip_issues} clip issues")


class RAIDERZ_OT_batch(bpy.types.Operator):
    bl_idname = "export_scene.raiderz_batch"
    bl_label = "Batch Convert RaiderZ Folder"
    bl_description = "Export a RaiderZ folder and its animations to FBX. Press Esc to stop between models"

    source_dir: StringProperty(name="Source Folder", subtype="DIR_PATH")
    export_dir: StringProperty(
        name="FBX Output Folder", subtype="DIR_PATH",
        description="Defaults to an FBX folder inside the source folder",
    )
    asset_root: StringProperty(name="RaiderZ Data Folder", subtype="DIR_PATH")
    recursive: BoolProperty(name="Include Subfolders", default=True)
    load_listed: BoolProperty(name="Include Clips Listed in XML", default=True)
    load_textures: BoolProperty(name="Embed Textures", default=True)
    overwrite: BoolProperty(
        name="Replace Existing FBX Files", default=False,
        description="Leave disabled to resume a batch by skipping FBX files already on disk",
    )

    _active = None
    _timer = None

    @classmethod
    def poll(cls, context):
        return cls._active is None and context.scene is not None and context.mode == "OBJECT"

    @classmethod
    def stop_active(cls):
        if cls._active is not None:
            cls._active.finish(cancelled=True)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=500)

    def draw(self, context):
        for prop in ("source_dir", "export_dir", "asset_root", "recursive", "load_listed", "load_textures", "overwrite"):
            self.layout.prop(self, prop)

    def execute(self, context):
        try:
            if not self.source_dir:
                raise ValueError("Choose a RaiderZ source folder")
            source = absolute_path(self.source_dir)
            output = absolute_path(self.export_dir) if self.export_dir else (source / "FBX").resolve()
            if not source.is_dir():
                raise ValueError("The source folder does not exist")
            if source == output or output in source.parents:
                raise ValueError("The output folder must not be the source folder or one of its parents")
            root = absolute_path(self.asset_root) if self.asset_root else next(
                (parent for parent in (source, source / "Data", *source.parents) if (parent / "Texture").is_dir()),
                source,
            )
            if not root.is_dir():
                raise ValueError("The RaiderZ Data folder does not exist")
            self._batch = Batch(source, output, root, self.recursive, self.load_listed, self.load_textures, self.overwrite)
        except (OSError, ValueError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}

        self._wm = context.window_manager
        self._workspace = context.workspace
        self._scene = context.scene
        self._view_layer = context.view_layer
        type(self)._active = self
        self._wm.progress_begin(0, len(self._batch.models))
        if bpy.app.background or not context.window:
            return self.run_sync(context)
        self._timer = self._wm.event_timer_add(0.01, window=context.window)
        self._wm.modal_handler_add(self)
        self.update_progress()
        return {"RUNNING_MODAL"}

    def run_sync(self, context):
        try:
            while self._batch.index < len(self._batch.models):
                self._batch.step(context)
                self.update_progress()
        except Exception as error:
            return self.finish(error=error)
        return self.finish()

    def update_progress(self):
        self._wm.progress_update(self._batch.index)
        if not bpy.app.background and self._workspace:
            self._workspace.status_text_set(f"RaiderZ · {self._batch.summary()} · Esc to stop")

    def modal(self, context, event):
        if type(self)._active is not self:
            return {"CANCELLED"}
        if event.type == "ESC":
            return self.finish(cancelled=True)
        if event.type != "TIMER":
            return {"PASS_THROUGH"}
        if context.scene != self._scene or context.view_layer != self._view_layer or context.mode != "OBJECT":
            return self.finish(cancelled=True)
        try:
            self._batch.step(context)
            self.update_progress()
        except Exception as error:
            return self.finish(error=error)
        if self._batch.index == len(self._batch.models):
            return self.finish()
        return {"RUNNING_MODAL"}

    def cancel(self, context):
        if type(self)._active is self:
            self.finish(cancelled=True)

    def finish(self, cancelled=False, error=None):
        type(self)._active = None
        if self._timer:
            self._wm.event_timer_remove(self._timer)
            self._timer = None
        self._wm.progress_end()
        if not bpy.app.background and self._workspace:
            self._workspace.status_text_set(None)
        status = "STOPPED" if cancelled else "ERROR" if error else "DONE"
        message = f"{status} | {self._batch.summary()}"
        if error:
            message += f" | {error}"
        try:
            self._batch.log(message)
        except OSError as log_error:
            self.report({"ERROR"}, f"Cannot write log: {log_error}")
            return {"CANCELLED"}
        level = "WARNING" if error or self._batch.failed or self._batch.clip_issues else "INFO"
        self.report({level}, f"{message}. Log: {self._batch.log_path}")
        return {"CANCELLED"} if cancelled or error else {"FINISHED"}
