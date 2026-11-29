# RaiderZ ELU and ANI

Extensión para Blender que importa modelos ELU y animaciones ANI de RaiderZ y permite convertirlos a FBX.

**Compatibilidad.** El manifiesto declara Blender 5.2 como versión mínima. El addon se probó en Blender 5.3.

## Créditos y licencia

Gracias a [Rahul Shekhawat](https://github.com/rahulshekhawat), autor de [blender-elu-ani-importer](https://github.com/rahulshekhawat/blender-elu-ani-importer). Los lectores ELU y ANI de la carpeta vendor se adaptaron de su proyecto.

**Versión modificada, 29 de noviembre de 2026.** Esta adaptación incorpora la integración como extensión de Blender, menús de importación y exportación, y conversión directa a FBX.

Esta versión del addon se distribuye bajo la GNU General Public License, versión 3. El texto completo está en [LICENSE](LICENSE).

## Instalar

En Blender, abre **Edit → Preferences → Add-ons**. En el menú de la esquina superior
derecha, elige **Install from Disk…**, selecciona el ZIP intacto y activa **RaiderZ ELU and ANI**.

## Usar

- **File → Import → RaiderZ Model / Animation (.elu, .ani)**. Selecciona un ELU. Por
  defecto se carga el ANI del mismo nombre que esté al lado. También puedes seleccionar
  varios archivos o elegir **ELU for Selected ANI** para emparejar un modelo con un ANI
  que tenga otro nombre.
- **File → Export → RaiderZ Asset (.fbx)**. Con un objeto de una colección RaiderZ
  activo, exporta la colección con la malla, el rig y su acción. Puedes exportar una
  selección en su lugar. Las texturas se incrustan de forma predeterminada.
- **File → Export → Convert RaiderZ Files to FBX (.elu, .ani)**. Elige los archivos
  de origen y pulsa **Convert to FBX** en el selector. De forma predeterminada escribe
  un FBX por archivo o clip en la carpeta `FBX` junto a los archivos de origen. Puedes
  elegir otro destino y marcar **Keep Imported Objects** para conservarlos en la escena.

**RaiderZ Data Folder** indica una ruta como `C:\RaiderZ\Data` cuando las texturas
o los clips estén fuera del directorio del ELU. Si el modelo está dentro del datadump,
la extensión intenta detectar la carpeta `Texture`. Para archivos con
`.elu.animation.xml`, **Load All Listed Clips** importa o convierte cada clip listado
por separado. El ajuste **Set Timeline to Clip** adapta el rango y los FPS de la escena.

Los clips esqueléticos y los clips de vértices usan 30 FPS. Los segundos se convierten
en shape keys. Los ANI esqueléticos sin ELU asociado se abren como rig y los ANI de
vértices sin ELU conservan los puntos animados. Los datos de visibilidad se incluyen
en el FBX, aunque la importación de ese canal depende del programa que lo lea.

La extensión usa las versiones ELU y ANI que admite el lector original. Los efectos
de escena y las partículas del motor de RaiderZ quedan fuera de la conversión FBX.



---

# RaiderZ ELU and ANI — English

A Blender extension that imports RaiderZ ELU models and ANI animations and converts them to FBX.

**Compatibility.** The manifest specifies Blender 5.2 as the minimum version. The add-on was tested in Blender 5.3.

## Credits and license

Thanks to [Rahul Shekhawat](https://github.com/rahulshekhawat), author of [blender-elu-ani-importer](https://github.com/rahulshekhawat/blender-elu-ani-importer). The ELU and ANI readers in the vendor directory were adapted from his project.

**Modified version, November 29, 2026.** This adaptation packages the importer as a Blender extension and adds import and export menus and direct FBX conversion.

This version of the add-on is distributed under the GNU General Public License, version 3. See [LICENSE](LICENSE) for the full text.

## Installation

In Blender, open **Edit → Preferences → Add-ons**. Open the menu in the upper-right corner, select **Install from Disk…**, choose the ZIP without extracting it, and enable **RaiderZ ELU and ANI**.

## Usage

- **File → Import → RaiderZ Model / Animation (.elu, .ani)**. Select an ELU file. By default, the add-on loads an ANI file with the same name from the same folder. You can also select multiple files or use **ELU for Selected ANI** to pair a model with an ANI file that has a different name.
- **File → Export → RaiderZ Asset (.fbx)**. With an object from a RaiderZ collection active, export the collection with its mesh, rig, and action. You can also export the selected objects. Textures are embedded by default.
- **File → Export → Convert RaiderZ Files to FBX (.elu, .ani)**. Choose the source files and click **Convert to FBX** in the file browser. By default, the add-on writes one FBX per source file or clip to an `FBX` folder beside the source files. You can choose another destination and enable **Keep Imported Objects** to keep the imported objects in the scene.

Use **RaiderZ Data Folder** to point to a folder such as `C:\RaiderZ\Data` when the textures or clips are outside the ELU file's folder. If the model is inside the game data dump, the extension tries to find the `Texture` folder. For files with `.elu.animation.xml`, **Load All Listed Clips** imports or converts each listed clip separately. **Set Timeline to Clip** adjusts the scene's frame range and frame rate to match the clip.

Skeletal and vertex animation clips run at 30 FPS. Vertex animation clips are converted to shape keys. Skeletal ANI files without an associated ELU open as a rig, and vertex ANI files without an ELU retain their animated points. The FBX includes visibility data, and support for importing that channel depends on the application that reads it.

The extension supports the ELU and ANI format versions handled by the original reader. RaiderZ engine scene effects and particles are outside the scope of FBX conversion.
