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
import random

# Bonsai / BlenderBIM import
try:
    from bonsai.bim.ifc import IfcStore
    import ifcopenshell
    import ifcopenshell.util.element
except ImportError:
    # If you don't have BlenderBIM / Bonsai, you'll need to adapt or comment these out
    pass

# -------------------------------------------------------------------------
# CONFIGURATION
# -------------------------------------------------------------------------
DEFAULT_GREY_COLOR = (0.7, 0.7, 0.7, 1.0)

# -------------------------------------------------------------------------
# HELPER FUNCTIONS
# -------------------------------------------------------------------------
def get_ifc_entity(obj):
    """Retrieve the IFC entity associated with a Blender object."""
    if not hasattr(obj, "BIMObjectProperties"):
        return None

    bim_props = obj.BIMObjectProperties
    if not hasattr(bim_props, "ifc_definition_id"):
        return None

    entity_id = bim_props.ifc_definition_id
    if not entity_id:
        return None

    ifc_file = IfcStore.get_file()
    if not ifc_file:
        return None

    return ifc_file.by_id(entity_id)

def generate_random_color():
    """Random RGBA."""
    return (random.random(), random.random(), random.random(), 1.0)

# -------------------------------------------------------------------------
# LEGEND PROPERTY GROUP (WITH LIVE COLOR UPDATE)
# -------------------------------------------------------------------------
def update_object_color(self, context):
    """
    When the user changes the color swatch in the legend,
    update the display color of objects that share the same group key.
    """
    for obj in bpy.data.objects:
        if "ifc_color_key" in obj and obj["ifc_color_key"] == self.material_name:
            obj.color = self.color

class IFCColorLegendProperty(bpy.types.PropertyGroup):
    """
    Each legend entry holds:
      - a 'label' for display,
      - a 'material_name' used here as the group key,
      - a color with an update callback to refresh the object color.
    """
    label: bpy.props.StringProperty(name="Label")
    material_name: bpy.props.StringProperty(name="Group Key", default="")
    color: bpy.props.FloatVectorProperty(
        name="Color",
        subtype='COLOR',
        size=4,
        default=(1.0, 1.0, 1.0, 1.0),
        min=0.0,
        max=1.0,
        update=update_object_color  # triggers callback on color change
    )

# -------------------------------------------------------------------------
# COLORIZE BY IFC PROPERTY
# -------------------------------------------------------------------------
def get_property_value(pset_dict, property_name, default_value=None):
    """
    Recursively search for a property value in nested dicts.
    (like what ifcopenshell.util.element.get_psets returns)
    """
    stack = [pset_dict]
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            for key, value in current.items():
                if key == property_name:
                    return value
                if isinstance(value, dict):
                    stack.append(value)
    return default_value

class IFC_OT_ColorizeByProperty(bpy.types.Operator):
    """Colorize objects by an IFC property, with a color legend."""
    bl_idname = "ifc.colorize_by_property"
    bl_label = "Colorize by IFC Property"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        prop_name = context.scene.ifc_color_property.strip()
        if not prop_name:
            self.report({'WARNING'}, "No IFC property name specified.")
            return {'CANCELLED'}

        objects_with_entity = [obj for obj in bpy.data.objects if get_ifc_entity(obj)]
        if not objects_with_entity:
            self.report({'INFO'}, "No IFC-backed objects found in the scene.")
            return {'CANCELLED'}

        # Clear old legend
        context.scene.ifc_color_legend.clear()

        # Group objects by property value
        grouped_objects = {}
        for obj in objects_with_entity:
            entity = get_ifc_entity(obj)
            try:
                psets = ifcopenshell.util.element.get_psets(entity)
            except:
                psets = {}
            prop_value = get_property_value(psets, prop_name, None)

            if not prop_value:
                prop_value_key = "__NONE__"
            else:
                prop_value_key = str(prop_value)

            grouped_objects.setdefault(prop_value_key, []).append(obj)

        # Apply display color and build legend
        for value_key, obj_list in grouped_objects.items():
            if value_key == "__NONE__":
                color = DEFAULT_GREY_COLOR
                legend_label = f"(None/{prop_name} Missing)"
            else:
                color = generate_random_color()
                legend_label = value_key

            # Instead of swapping materials, assign a temporary display color
            for obj in obj_list:
                if obj.type == 'MESH':
                    obj.color = color
                    obj["ifc_color_key"] = value_key

            legend_entry = context.scene.ifc_color_legend.add()
            legend_entry.label = legend_label
            legend_entry.material_name = value_key  # use value_key as group identifier
            legend_entry.color = color

        self.report({'INFO'}, f"Colored objects by property '{prop_name}'. (Grey for missing.)")
        return {'FINISHED'}

# -------------------------------------------------------------------------
# COLORIZE BY IFC MATERIAL
# -------------------------------------------------------------------------
def extract_ifc_material_name(entity):
    """
    Retrieve a material name via ifcopenshell.util.element.get_material.
    Skip IfcMaterialConstituentSet. For composites/layers, concatenate names.
    """
    try:
        mat_data = ifcopenshell.util.element.get_material(entity)
    except:
        mat_data = None
    if not mat_data:
        return None

    if hasattr(mat_data, "is_a"):
        if mat_data.is_a("IfcMaterialConstituentSet"):
            return None

    if hasattr(mat_data, "Name") and mat_data.Name:
        return mat_data.Name

    if isinstance(mat_data, dict):
        if "Materials" in mat_data and isinstance(mat_data["Materials"], list):
            names = []
            for m_sub in mat_data["Materials"]:
                m_sub_name = None
                if isinstance(m_sub, dict):
                    m_sub_name = m_sub.get("Name")
                elif hasattr(m_sub, "Name"):
                    m_sub_name = m_sub.Name
                if m_sub_name:
                    names.append(m_sub_name)
            if names:
                return " + ".join(names)
        if "Name" in mat_data and mat_data["Name"]:
            return mat_data["Name"]

    return str(mat_data)

class IFC_OT_ColorizeByIfcMaterial(bpy.types.Operator):
    """Colorize objects by their associated IfcMaterial, with a legend."""
    bl_idname = "ifc.colorize_by_ifc_material"
    bl_label = "Colorize by IFC Material"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        objects_with_entity = [obj for obj in bpy.data.objects if get_ifc_entity(obj)]
        if not objects_with_entity:
            self.report({'INFO'}, "No IFC-backed objects found in the scene.")
            return {'CANCELLED'}

        context.scene.ifc_color_legend.clear()

        # Group objects by material name
        grouped_objects = {}
        for obj in objects_with_entity:
            entity = get_ifc_entity(obj)
            mat_name = extract_ifc_material_name(entity)
            if not mat_name:
                mat_name = "NoMaterial"
            grouped_objects.setdefault(mat_name, []).append(obj)

        for group_key, obj_list in grouped_objects.items():
            if group_key == "NoMaterial":
                color = DEFAULT_GREY_COLOR
            else:
                color = generate_random_color()

            for obj in obj_list:
                if obj.type == 'MESH':
                    obj.color = color
                    obj["ifc_color_key"] = group_key

            legend_entry = context.scene.ifc_color_legend.add()
            legend_entry.label = group_key
            legend_entry.material_name = group_key
            legend_entry.color = color

        self.report({'INFO'}, "Colorized objects by IFC Material (legend updated).")
        return {'FINISHED'}

# -------------------------------------------------------------------------
# RESET OPERATOR
# -------------------------------------------------------------------------
class IFC_OT_ResetIFCColors(bpy.types.Operator):
    """
    Reset display colors of either all mesh objects or just IFC objects.
    Clears the legend afterward.
    """
    bl_idname = "ifc.reset_ifc_colors"
    bl_label = "Reset IFC Colors"
    bl_options = {'REGISTER', 'UNDO'}

    reset_all: bpy.props.BoolProperty(
        name="Reset All Meshes",
        description="If True, reset display colors for all mesh objects. If False, only IFC-backed objects.",
        default=False
    )

    def execute(self, context):
        if self.reset_all:
            target_objects = [obj for obj in bpy.data.objects if obj.type == 'MESH']
        else:
            target_objects = [obj for obj in bpy.data.objects 
                              if obj.type == 'MESH' and get_ifc_entity(obj)]

        for obj in target_objects:
            obj.color = (1.0, 1.0, 1.0, 1.0)
            if "ifc_color_key" in obj:
                del obj["ifc_color_key"]

        context.scene.ifc_color_legend.clear()

        msg = "Reset display colors for "
        msg += "ALL objects." if self.reset_all else "IFC objects."
        self.report({'INFO'}, msg)
        return {'FINISHED'}

# -------------------------------------------------------------------------
# SINGLE PANEL FOR ALL
# -------------------------------------------------------------------------
class IFC_PT_IFCColorToolsPanel(bpy.types.Panel):
    """All IFC Colorization tools in one place."""
    bl_label = "Property & Materials Coloriser"
    bl_idname = "IFC_PT_ifc_color_tools"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'RBManager'  # Panel now under the RBManager tab

    def draw(self, context):
        layout = self.layout
        scn = context.scene

        # --- Colorize by IFC Material ---
        box_mat = layout.box()
        box_mat.label(text="Colorize by IFC Material:")
        box_mat.operator(IFC_OT_ColorizeByIfcMaterial.bl_idname, text="Colorize")

        # --- Colorize by IFC Property ---
        box_prop = layout.box()
        box_prop.label(text="Colorize by IFC Property:")
        row = box_prop.row(align=True)
        row.prop(scn, "ifc_color_property", text="Property Name")
        box_prop.operator(IFC_OT_ColorizeByProperty.bl_idname, text="Colorize")

        # --- Reset Colors ---
        box_reset = layout.box()
        box_reset.label(text="Reset Display Colors:")
        row = box_reset.row()
        op = row.operator(IFC_OT_ResetIFCColors.bl_idname, text="Reset IFC Objects")
        op.reset_all = False
        row = box_reset.row()
        op = row.operator(IFC_OT_ResetIFCColors.bl_idname, text="Reset All Objects")
        op.reset_all = True

        # --- Legend ---
        layout.label(text="Color Legend:")
        if not scn.ifc_color_legend:
            layout.label(text="(No legend. Try colorizing first.)", icon='INFO')
        else:
            col = layout.column(align=True)
            for entry in scn.ifc_color_legend:
                row = col.row(align=True)
                row.prop(entry, "color", text="")
                row.label(text=entry.label)

# -------------------------------------------------------------------------
# REGISTRATION
# -------------------------------------------------------------------------
classes = (
    IFCColorLegendProperty,
    IFC_OT_ColorizeByProperty,
    IFC_OT_ColorizeByIfcMaterial,
    IFC_OT_ResetIFCColors,
    IFC_PT_IFCColorToolsPanel,
)

def register():
    for cls in classes:
        bpy.utils.register_class(cls)

    bpy.types.Scene.ifc_color_property = bpy.props.StringProperty(
        name="IFC Property",
        description="Enter the IFC property name to colorize by",
        default="MatComposition"
    )

    bpy.types.Scene.ifc_color_legend = bpy.props.CollectionProperty(
        type=IFCColorLegendProperty
    )

def unregister():
    del bpy.types.Scene.ifc_color_legend
    del bpy.types.Scene.ifc_color_property

    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)

if __name__ == "__main__":
    register()
