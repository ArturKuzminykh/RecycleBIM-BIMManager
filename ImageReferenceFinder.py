bl_info = {
    "name": "RecyckeBIM Manager",
    "author": "Artur Kuzminykh",
    "version": (0, 0, 4),
    "blender": (2, 80, 0),
    "location": "3D View > Sidebar > RBManager",
    "description": "Combined addon for managing IFC data",
    "category": "Development",
}

import bpy
import ifcopenshell
import os
from PIL import Image  # Ensure Pillow is installed
import bonsai.tool as tool


class IFC_OT_OpenImage(bpy.types.Operator):
    """Open image referenced in the selected object"""
    bl_idname = "ifc.open_image"
    bl_label = "Open Image"

    def execute(self, context):
        image_folder_path = context.scene.ifc_image_folder  # Get folder path from the scene
        selected_objects = bpy.context.selected_objects

        if selected_objects:
            for obj in selected_objects:
                entity = self.get_entity(obj)
                if entity:
                    # Check for the ImageRef property
                    image_ref = self.get_property_value(ifcopenshell.util.element.get_psets(entity), "ImageRef", None)
                    if image_ref:
                        image_path = os.path.join(image_folder_path, image_ref)
                        self.open_image(image_path)
        
        return {'FINISHED'}

    def get_entity(self, obj):
        """Retrieve the IFC entity associated with a Blender object."""
        return tool.Ifc.get_entity(obj)

    def get_property_value(self, data, property_name, default_value=None):
        """Recursively search for a property value in nested dictionaries."""
        stack = [data]
        while stack:
            current = stack.pop()
            if isinstance(current, dict):
                for key, value in current.items():
                    if key == property_name:
                        return value
                    if isinstance(value, dict):
                        stack.append(value)
        return default_value

    def open_image(self, image_path):
        """Open an image file and display it."""
        if os.path.exists(image_path):
            img = Image.open(image_path)
            img.show()
        else:
            self.report({'WARNING'}, f"Image not found: {image_path}")


class IFC_PT_ImagePanel(bpy.types.Panel):
    """Creates a Panel in the Object properties window"""
    bl_label = "Image Reference Finder"
    bl_idname = "IFC_PT_image_panel"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'RBManager'

    def draw(self, context):
        layout = self.layout

        # Folder path input
        layout.prop(context.scene, "ifc_image_folder", text="Image Folder")

        # Button to open images
        layout.operator(IFC_OT_OpenImage.bl_idname, text="Open Image")


def register():
    bpy.utils.register_class(IFC_PT_ImagePanel)
    bpy.utils.register_class(IFC_OT_OpenImage)
    
    bpy.types.Scene.ifc_image_folder = bpy.props.StringProperty(
        name="Image Folder",
        description="Path to the folder containing images",
        default=""
    )

def unregister():
    bpy.utils.unregister_class(IFC_PT_ImagePanel)
    bpy.utils.unregister_class(IFC_OT_OpenImage)
    del bpy.types.Scene.ifc_image_folder


if __name__ == "__main__":
    register()
