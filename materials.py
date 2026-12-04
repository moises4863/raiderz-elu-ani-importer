# SPDX-License-Identifier: GPL-3.0-or-later
"""Load RaiderZ material declarations and pack portable textures."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

import bpy
import numpy as np

from .formats import sibling


class MaterialLoader:
    def __init__(self, asset_root, load_textures):
        self.asset_root = asset_root
        self.load_textures = load_textures
        self.texture_indices = {}
        self.images = {}

    def find_texture(self, model, name):
        relative = Path(name.replace("\\", "/"))
        options = (relative, Path(relative.name), Path(relative.name + ".dds"))
        for path in options:
            local = sibling(model.parent / path)
            if local:
                return local
        roots = [self.asset_root] if self.asset_root else list(model.parents)
        texture_root = next((root / "Texture" for root in roots if (root / "Texture").is_dir()), None)
        if not texture_root and self.asset_root and self.asset_root.name.casefold() == "texture":
            texture_root = self.asset_root
        if not texture_root:
            return None
        index = self.texture_indices.get(texture_root)
        if index is None:
            index = {}
            files = sorted(texture_root.rglob("*"), key=lambda p: (p.parent.name.casefold() != "character", str(p).casefold()))
            for path in files:
                if path.is_file():
                    index.setdefault(path.name.casefold(), path)
            self.texture_indices[texture_root] = index
        return next((index[path.name.casefold()] for path in options if path.name.casefold() in index), None)

    def image(self, path, data_map):
        key = (path, data_map)
        image = self.images.get(key)
        if image is not None and bpy.data.images.get(image.name) == image:
            return image
        cs = "Non-Color" if data_map else "sRGB"
        image = bpy.data.images.load(str(path), check_existing=False)
        image.colorspace_settings.name = cs
        if path.suffix.casefold() == ".dds":
            try:
                width, height = image.size
                if width < 1 or height < 1 or len(image.pixels) != width * height * 4:
                    raise ValueError("DDS image could not be decoded")
                rgba = np.empty(width * height * 4, dtype=np.float32)
                image.pixels.foreach_get(rgba)
                name_hash = sha256(str(path).encode()).hexdigest()[:8]
                name = f"{path.name.removesuffix(path.suffix)}_{name_hash}.png"
                with TemporaryDirectory(prefix="raiderz_textures_") as tmp:
                    png = Path(tmp) / name
                    generated = bpy.data.images.new(name, width, height, alpha=True)
                    try:
                        generated.colorspace_settings.name = cs
                        generated.pixels.foreach_set(rgba)
                        generated.file_format = "PNG"
                        generated.filepath_raw = str(png)
                        generated.save()
                        packed = bpy.data.images.load(str(png))
                        packed.colorspace_settings.name = cs
                        packed.pack()
                        packed.filepath = "//" + name
                    finally:
                        bpy.data.images.remove(generated)
            finally:
                bpy.data.images.remove(image)
            image = packed
        else:
            image.pack()
        self.images[key] = image
        return image

    def load(self, model, warnings):
        xml = sibling(model.with_suffix(model.suffix + ".xml"))
        if not xml:
            return []
        try:
            root = ElementTree.parse(xml)
        except ElementTree.ParseError as error:
            data = xml.read_bytes()
            repaired = data.replace(b'"unreducible=', b'" unreducible=')
            if data == repaired:
                warnings.append(f"Material XML could not be read: {xml.name}: {error}")
                return []
            try:
                root = ElementTree.fromstring(repaired)
            except ElementTree.ParseError as repair_error:
                warnings.append(f"Material XML could not be read: {xml.name}: {repair_error}")
                return []
            warnings.append(f"Repaired missing whitespace in material XML: {xml.name}")
        materials = []
        for element in root.findall("./MATERIALLIST/MATERIAL"):
            material = bpy.data.materials.new(element.get("name", "RaiderZ"))
            if material.node_tree is None:
                material.use_nodes = True
            nodes = material.node_tree.nodes
            links = material.node_tree.links
            shader = next(node for node in nodes if node.type == "BSDF_PRINCIPLED")
            color = element.findtext("DIFFUSE", "").split()
            if len(color) == 3:
                shader.inputs["Base Color"].default_value = (*[min(1, max(0, float(v)/255)) for v in color], 1)
            if self.load_textures:
                self.apply_maps(model, element, nodes, links, shader, warnings)
            materials.append(material)
        return materials

    def apply_maps(self, model, element, nodes, links, shader, warnings):
        for tag in ("DIFFUSEMAP", "NORMALMAP", "SELFILLUMINATIONMAP"):
            name = element.findtext(".//" + tag)
            if not name:
                continue
            source = self.find_texture(model, name)
            if not source:
                warnings.append(f"Texture unavailable: {name}")
                continue
            try:
                image = self.image(source, tag != "DIFFUSEMAP")
            except (RuntimeError, ValueError, OSError) as error:
                warnings.append(f"Texture {name}: {error}")
                continue
            node = nodes.new("ShaderNodeTexImage")
            node.label = tag
            node.image = image
            if tag == "DIFFUSEMAP":
                links.new(node.outputs["Color"], shader.inputs["Base Color"])
                if element.find(".//USEOPACITY") is not None or element.find(".//USEALPHATEST") is not None:
                    links.new(node.outputs["Alpha"], shader.inputs["Alpha"])
            elif tag == "NORMALMAP":
                normal = nodes.new("ShaderNodeNormalMap")
                links.new(node.outputs["Color"], normal.inputs["Color"])
                links.new(normal.outputs["Normal"], shader.inputs["Normal"])
            else:
                scale = element.findtext("SELFILLUSIONSCALE", "1")
                shader.inputs["Emission Color"].default_value = (1, 1, 1, 1)
                shader.inputs["Emission Strength"].default_value = max(0, float(scale))
                links.new(node.outputs["Color"], shader.inputs["Emission Color"])

