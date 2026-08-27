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
import ifcopenshell.geom as geom
import mysql.connector

# Bonsai / BlenderBIM imports (adjust if needed)
import bonsai
from bonsai.bim.ifc import IfcStore
import bonsai.tool as tool

# --------------------------------------------------------------------------
# Utility Functions
# --------------------------------------------------------------------------
def get_ifc_guid_totals_from_db():
    """
    Connects to MySQL and returns a dict {GUID: total_quantity}
    from the wastemanager_orderbuildingcomponent table.

    We sum the 'quantity' for each building_component_id
    (which corresponds to the BuildingComponent GUID).
    """
    conn = mysql.connector.connect(
        host='localhost',
        user='root',
        password='qazxswedc',
        database='rbmanager'
    )
    cursor = conn.cursor()
    query = """
        SELECT building_component_id, SUM(quantity) AS total_quantity
        FROM wastemanager_orderbuildingcomponent
        GROUP BY building_component_id
    """
    cursor.execute(query)
    rows = cursor.fetchall()
    conn.close()

    guid_totals = {}
    for row in rows:
        guid = str(row[0])
        total = int(row[1])
        guid_totals[guid] = total

    return guid_totals


def build_global_id_lookup():
    """
    Build a dictionary mapping IFC GlobalIds to Blender objects.
    Only objects that originated from the IFC get mapped.
    """
    lookup = {}
    for obj in bpy.data.objects:
        entity = tool.Ifc.get_entity(obj)
        if entity is not None:
            global_id = entity.GlobalId
            lookup[global_id] = obj
    return lookup


def color_object(obj, color=(1, 0, 0, 1)):
    """
    Applies or updates a simple material on the given object with the specified RGBA color.
    """
    if not obj.data.materials:
        mat = bpy.data.materials.new(name="ColorMaterial")
        obj.data.materials.append(mat)
    else:
        mat = obj.data.materials[0]

    mat.use_nodes = True
    nodes = mat.node_tree.nodes

    principled_bsdf = None
    for node in nodes:
        if node.type == 'BSDF_PRINCIPLED':
            principled_bsdf = node
            break

    if principled_bsdf:
        principled_bsdf.inputs[0].default_value = color  # (R, G, B, A)


def run_coloring_script():
    """
    Colors or wireframes each IFC object based on how many were ordered.
    """
    # Get the IFC model (assumes loaded in Bonsai/BlenderBIM)
    ifc_file = IfcStore.get_file()
    if not ifc_file:
        print("No IFC file loaded. Please load an IFC model first.")
        return

    # Get the {GlobalId: total_quantity} from the SQL database
    guid_totals = get_ifc_guid_totals_from_db()

    # Build the Blender-object lookup
    global_id_lookup = build_global_id_lookup()

    # Color or wireframe each IFC product based on total ordered quantity
    for product in ifc_file.by_type("IfcProduct"):
        global_id = product.GlobalId
        obj = global_id_lookup.get(global_id)
        if not obj:
            continue

        total_quantity = guid_totals.get(global_id, 0)

        if total_quantity > 3:
            # More than 3 units ordered -> color red
            color_object(obj, (1, 0, 0, 1))
            obj.hide_set(False)
            obj.display_type = 'SOLID'
        elif total_quantity > 1:
            # 2-3 units ordered -> color yellow
            color_object(obj, (1, 1, 0, 1))
            obj.hide_set(False)
            obj.display_type = 'SOLID'
        elif total_quantity == 1:
            # 1 unit ordered -> color green
            color_object(obj, (0, 1, 0, 1))
            obj.hide_set(False)
            obj.display_type = 'SOLID'
        else:
            # Not ordered -> wireframe
            obj.hide_set(False)
            obj.display_type = 'WIRE'


def reset_display():
    """
    Resets all IFC objects to a default 'SOLID' display and gray color.
    """
    default_color = (0.8, 0.8, 0.8, 1.0)
    for obj in bpy.data.objects:
        entity = tool.Ifc.get_entity(obj)
        if entity is not None:
            obj.hide_set(False)
            obj.display_type = 'SOLID'
            # Check if the object has data and materials
            if hasattr(obj, "data") and obj.data is not None and hasattr(obj.data, "materials") and obj.data.materials:
                mat = obj.data.materials[0]
                if mat is not None:
                    mat.use_nodes = True
                    nodes = mat.node_tree.nodes
                    principled_bsdf = None
                    for node in nodes:
                        if node.type == 'BSDF_PRINCIPLED':
                            principled_bsdf = node
                            break
                    if principled_bsdf:
                        principled_bsdf.inputs[0].default_value = default_color


# --------------------------------------------------------------------------
# Operators
# --------------------------------------------------------------------------
class RBMANAGER_OT_RunColorScript(bpy.types.Operator):
    """Run the script that colors/wireframes IFC objects based on orders."""
    bl_idname = "rbmanager.run_color_script"
    bl_label = "Color/Wire IFC"

    def execute(self, context):
        run_coloring_script()
        return {'FINISHED'}


class RBMANAGER_OT_ResetAll(bpy.types.Operator):
    """Reset display for all IFC objects."""
    bl_idname = "rbmanager.reset_all"
    bl_label = "Reset Display"

    def execute(self, context):
        reset_display()
        return {'FINISHED'}


# --------------------------------------------------------------------------
# Panel
# --------------------------------------------------------------------------
class RBMANAGER_PT_BIM4Market(bpy.types.Panel):
    """Panel in the 3D View > Sidebar > RBManager tab"""
    bl_label = "BIM4Market"
    bl_idname = "RBMANAGER_PT_BIM4Market"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "RBManager"

    def draw(self, context):
        layout = self.layout
        layout.operator("rbmanager.run_color_script", text="Color/Wire IFC")
        layout.operator("rbmanager.reset_all", text="Reset Display")


# --------------------------------------------------------------------------
# Registration
# --------------------------------------------------------------------------
classes = (
    RBMANAGER_OT_RunColorScript,
    RBMANAGER_OT_ResetAll,
    RBMANAGER_PT_BIM4Market,
)

def register():
    for cls in classes:
        bpy.utils.register_class(cls)

def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)

if __name__ == "__main__":
    register()
