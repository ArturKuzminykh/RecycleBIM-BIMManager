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
from bpy.props import StringProperty, IntProperty, CollectionProperty, BoolProperty, FloatProperty
from bpy.types import Panel, Operator, PropertyGroup, UIList
import threading
import json
from datetime import datetime

# Attempt to import requests and handle ImportError gracefully
try:
    import requests
except ImportError:
    requests = None

try:
    from bonsai.bim.ifc import IfcStore
    import ifcopenshell
    import ifcopenshell.api
    import ifcopenshell.util.element
except ImportError:
    pass



# ---------------------------------------------------------------------
# Helper Functions for IFC Interaction (Will be defined inside operators)
# ---------------------------------------------------------------------

# ---------------------------------------------------------------------
# Helper Functions for BSDD Property Fetcher
# ---------------------------------------------------------------------

def get_properties_in_dictionary(dictionary_uri, offset=0, limit=100, language_code="en"):
    """
    Retrieves a list of properties from the bSDD dictionary endpoint.
    Returns a Python list of property dictionaries.
    """
    url = "https://api.bsdd.buildingsmart.org/api/Dictionary/v1/Properties"
    params = {
        "Uri": dictionary_uri,
        "SearchText": "",
        "Offset": offset,
        "Limit": limit,
        "languageCode": language_code
    }

    try:
        response = requests.get(url, params=params)
        response.raise_for_status()
        data = response.json()

        # The list of properties is often in data["properties"]
        properties_list = data.get("properties", [])
        return properties_list

    except requests.exceptions.RequestException as err:
        print(f"Request error when fetching properties: {err}")
        return []

def get_property_details(property_uri, include_classes=False, language_code="en"):
    """
    Retrieves detailed information about a single property from the
    bSDD /api/Property/v4 endpoint, using property_uri.
    Returns a Python dict with the JSON response.
    """
    url = "https://api.bsdd.buildingsmart.org/api/Property/v4"
    params = {
        "uri": property_uri,
        "includeClasses": str(include_classes).lower(),  # "true"/"false"
        "languageCode": language_code
    }

    try:
        headers = {"Accept": "application/json"}
        response = requests.get(url, params=params, headers=headers)
        response.raise_for_status()
        return response.json()
    except requests.exceptions.RequestException as err:
        print(f"Request error when fetching details for {property_uri}: {err}")
        return {}

# ---------------------------------------------------------------------
# PropertyGroup to Store Each Property Detail
# ---------------------------------------------------------------------

class BSDDProperty(PropertyGroup):
    index: IntProperty(name="Index")
    uri: StringProperty(name="URI")
    code: StringProperty(name="Code")
    name: StringProperty(name="Name")
    definition: StringProperty(name="Definition")
    dataType: StringProperty(name="Data Type")
    propertyValueKind: StringProperty(name="Property Value Kind")
    example: StringProperty(name="Example")
    units: StringProperty(name="Units", default="")
    qudtCodes: StringProperty(name="QUDT Codes", default="")
    allowedValues: StringProperty(name="Allowed Values", default="")

# ---------------------------------------------------------------------
# Operator to Fetch Properties
# ---------------------------------------------------------------------

class FETCH_BSDD_PROPERTIES_OT_fetch(Operator):
    bl_idname = "bsdd.fetch_properties"
    bl_label = "Fetch Properties"
    bl_description = "Fetch properties from the specified bSDD dictionary URI"

    def execute(self, context):
        if not requests:
            self.report({'ERROR'}, "The 'requests' library is not installed. Please install it to use this addon.")
            return {'CANCELLED'}
        dictionary_uri = context.scene.bsdd_dictionary_uri
        if not dictionary_uri:
            self.report({'ERROR'}, "Please provide a valid Dictionary URI.")
            return {'CANCELLED'}
        # Start fetching in a separate thread
        thread = threading.Thread(target=self.fetch_properties, args=(context, dictionary_uri))
        thread.start()
        self.report({'INFO'}, "Started fetching properties...")
        return {'FINISHED'}

    def fetch_properties(self, context, dictionary_uri):
        properties = get_properties_in_dictionary(dictionary_uri)
        all_properties_details = []

        for idx, prop in enumerate(properties, start=1):
            prop_uri = prop.get("uri")
            prop_name = prop.get("name", "Unknown name")

            if prop_uri:
                details = get_property_details(prop_uri, include_classes=False, language_code="en")

                # Extract relevant fields
                property_detail = {
                    "index": idx,
                    "uri": prop_uri,
                    "code": details.get("code", "N/A"),
                    "name": details.get("name", "N/A"),
                    "definition": details.get("definition", "N/A"),
                    "dataType": details.get("dataType", "N/A"),
                    "propertyValueKind": details.get("propertyValueKind", "N/A"),
                    "example": details.get("example", "N/A"),
                    "units": ", ".join(details.get("units", [])),
                }

                # Handle qudtCodes and allowedValues as strings for display
                qudtCodes = details.get("qudtCodes", [])
                allowedValues = details.get("allowedValues", [])
                property_detail["qudtCodes"] = ", ".join(qudtCodes) if qudtCodes else "N/A"
                if allowedValues:
                    allowed_values_str = "; ".join([f"{val.get('value', 'N/A')}: {val.get('description', '')}" for val in allowedValues])
                else:
                    allowed_values_str = "N/A"
                property_detail["allowedValues"] = allowed_values_str

                all_properties_details.append(property_detail)
            else:
                print(f"Property at index {idx} has no 'uri'. Skipping detailed query.")

        # Update the collection in the main thread using bpy.app.timers
        def update_properties():
            # Clear existing properties
            context.scene.bsdd_properties_collection.clear()
            # Populate with new properties
            for prop in all_properties_details:
                item = context.scene.bsdd_properties_collection.add()
                item.index = prop["index"]
                item.uri = prop["uri"]
                item.code = prop["code"]
                item.name = prop["name"]
                item.definition = prop["definition"]
                item.dataType = prop["dataType"]
                item.propertyValueKind = prop["propertyValueKind"]
                item.example = prop["example"]
                item.units = prop["units"]
                item.qudtCodes = prop["qudtCodes"]
                item.allowedValues = prop["allowedValues"]
            return None  # Returning None to remove the timer

        bpy.app.timers.register(update_properties)
        # Optionally, print the JSON output to the console
        output = {
            "dictionaryUri": dictionary_uri,
            "retrievedAt": datetime.utcnow().isoformat() + "Z",
            "properties": all_properties_details
        }
        print(json.dumps(output, indent=4))

# ---------------------------------------------------------------------
# Operator to Show Property Details (Prints to Console)
# ---------------------------------------------------------------------

class SHOW_PROPERTY_DETAILS_OT_show(Operator):
    bl_idname = "bsdd.show_property_details"
    bl_label = "Show Property Details"
    bl_description = "Show detailed information about the selected property in the console"

    def execute(self, context):
        index = context.scene.bsdd_properties_index
        if index < 0 or index >= len(context.scene.bsdd_properties_collection):
            self.report({'WARNING'}, "No property selected.")
            return {'CANCELLED'}
        
        prop = context.scene.bsdd_properties_collection[index]
        details = (
            f"Code: {prop.code}\n"
            f"Name: {prop.name}\n"
            f"Definition: {prop.definition}\n"
            f"Data Type: {prop.dataType}\n"
            f"Property Value Kind: {prop.propertyValueKind}\n"
            f"Example: {prop.example}\n"
            f"Units: {prop.units}\n"
            f"QUDT Codes: {prop.qudtCodes}\n"
            f"Allowed Values: {prop.allowedValues}"
        )
        # Print details to Blender's console
        print(details)
        self.report({'INFO'}, "Property details have been printed to the console.")
        return {'FINISHED'}

# ---------------------------------------------------------------------
# Operator to Assign Property to Selected Objects
# ---------------------------------------------------------------------


def get_ifc_entity(obj):
    """
    Retrieve the IFC entity associated with a Blender object 
    (assuming BlenderBIM/Bonsai property).
    """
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

def entity_has_pset(entity, pset_name):
    """Check if the given IFC entity has a pset with name pset_name."""
    if not entity:
        return False
    # Use util.element.get_psets to fetch all psets (by name) for this entity
    psets = ifcopenshell.util.element.get_psets(entity)
    return pset_name in psets

def find_pset_entity(product, pset_name):
    """
    Return the IfcPropertySet entity with the given 'pset_name' 
    from the product's 'IsDefinedBy' relationships, or None if not found.
    """
    if not product:
        return None

    if not hasattr(product, "IsDefinedBy"):
        return None

    for rel in product.IsDefinedBy:
        if rel.is_a("IfcRelDefinesByProperties"):
            pdef = rel.RelatingPropertyDefinition
            if pdef.is_a("IfcPropertySet") and pdef.Name == pset_name:
                return pdef
    return None

def get_or_create_pset(ifc_file, product, pset_name):
    """
    Create or retrieve an IfcPropertySet named pset_name on the product.

    1. Attempt to create via pset.add_pset(...).
    2. If it already exists (exception raised), retrieve it.
    3. Return the resulting pset entity or None if creation failed.
    """
    pset_ent = None

    # 1) Try creating pset
    try:
        pset_ent = ifcopenshell.api.run(
            "pset.add_pset",
            ifc_file,
            product=product,
            name=pset_name
        )
    except:
        # 2) If pset already exists or creation fails, try to find it
        pset_ent = find_pset_entity(product, pset_name)

    return pset_ent

class ASSIGN_BSDD_PROPERTY_OT_assign(bpy.types.Operator):
    bl_idname = "bsdd.assign_property"
    bl_label = "Assign Property"
    bl_description = "Assign the selected bSDD property and its value to the selected objects"

    def execute(self, context):
        scene = context.scene

        # Get selected property index
        selected_index = scene.bsdd_properties_index
        if selected_index < 0 or selected_index >= len(scene.bsdd_properties_collection):
            self.report({'ERROR'}, "No property selected.")
            return {'CANCELLED'}

        # Retrieve the selected property
        selected_property = scene.bsdd_properties_collection[selected_index]

        # Get the value based on dataType
        data_type = selected_property.dataType.lower()
        if data_type == "string":
            value = scene.bsdd_property_value_str
        elif data_type == "boolean":
            value = scene.bsdd_property_value_bool
        elif data_type in ["real", "number", "float"]:
            value = scene.bsdd_property_value_float
        elif data_type == "integer":
            value = scene.bsdd_property_value_int
        else:
            value = scene.bsdd_property_value_str  # Fallback to string

        # Get the Property Set name
        property_set_name = scene.bsdd_property_set_name.strip()
        if not property_set_name:
            self.report({'ERROR'}, "Property Set Name cannot be empty.")
            return {'CANCELLED'}
        

        ifc_file = IfcStore.get_file()
        if not ifc_file:
            self.report({'ERROR'}, "No IFC file is loaded.")
            return {'CANCELLED'}

        active_obj = context.active_object
        if not active_obj:
            self.report({'WARNING'}, "No active object selected.")
            return {'CANCELLED'}

        reference_entity = get_ifc_entity(active_obj)
        if not reference_entity:
            self.report({'INFO'}, "Active object is not IFC-backed.")
            return {'CANCELLED'}

        reference_object_type = reference_entity.ObjectType
        if not reference_object_type:
            self.report({'INFO'}, 
                        "Active entity has no ObjectType. Nothing to filter by.")
            return {'CANCELLED'}

        objects_with_entity = [
            obj for obj in bpy.data.objects if get_ifc_entity(obj)
        ]
        matching_entities = []
        for obj in objects_with_entity:
            ent = get_ifc_entity(obj)
            if entity_has_pset(ent, "CDWMgmt_Pset") and ent.ObjectType == reference_object_type:
                matching_entities.append(ent)

        if not matching_entities:
            self.report({'INFO'}, 
                        f"No entities found with pset 'CDWMgmt_Pset' and ObjectType='{reference_object_type}'.")
            return {'CANCELLED'}
        


        # Get selected objects
        active_obj = context.active_object
        if not active_obj:
            self.report({'WARNING'}, "No active object selected.")
            return {'CANCELLED'}

        reference_entity = get_ifc_entity(active_obj)
        if not reference_entity:
            self.report({'INFO'}, "Active object is not IFC-backed.")
            return {'CANCELLED'}

        reference_object_type = reference_entity.ObjectType
        if not reference_object_type:
            self.report({'INFO'}, 
                        "Active entity has no ObjectType. Nothing to filter by.")
            return {'CANCELLED'}
        
        bjects_with_entity = [
            obj for obj in bpy.data.objects if get_ifc_entity(obj)
        ]
        matching_entities = []
        for obj in objects_with_entity:
            ent = get_ifc_entity(obj)
            if entity_has_pset(ent, "CDWMgmt_Pset") and ent.ObjectType == reference_object_type:
                matching_entities.append(ent)

        if not matching_entities:
            self.report({'INFO'}, 
                        f"No entities found with pset 'CDWMgmt_Pset' and ObjectType='{reference_object_type}'.")
            return {'CANCELLED'}

        enriched_count = 0
        for ent in matching_entities:
            pset_ent = get_or_create_pset(ifc_file, ent, property_set_name)
            if not pset_ent:
                self.report({'ERROR'}, f"Couldn't create/retrieve 'MP_Data' for {ent.GlobalId}")
                continue

            try:
                ifcopenshell.api.run(
                    "pset.edit_pset",
                    ifc_file,
                    pset=pset_ent,
                    properties={selected_property.code: value}
                )
                enriched_count += 1
            except Exception as e:
                self.report({'ERROR'}, f"Failed to set MP_Category on {ent.GlobalId}: {e}")

        

        # Helper Functions (Defined Inside the Operator)
    

        if enriched_count == 0:
            self.report({'WARNING'}, "No properties were assigned.")
        else:
            self.report({'INFO'}, f"Assigned property '{selected_property.name}' to {enriched_count} object(s) in Property Set '{property_set_name}'.")

        return {'FINISHED'}

# ---------------------------------------------------------------------
# UIList to Display Properties
# ---------------------------------------------------------------------

class UI_UL_BSDDProperties_list(UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        if self.layout_type in {'DEFAULT', 'COMPACT'}:
            layout.label(text=f"{item.index}. {item.name}")
        elif self.layout_type == 'GRID':
            layout.alignment = 'CENTER'
            layout.label(text=str(item.index))

# ---------------------------------------------------------------------
# Panel to Display and Interact with the Addon
# ---------------------------------------------------------------------

class BSDDProperties_PT_panel(Panel):
    bl_label = "bSDD Enrichment"
    bl_idname = "BSDD_PROPERTIES_PT_panel"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'RBManager'

    def draw(self, context):
        layout = self.layout
        scene = context.scene

        # Input field for dictionary_uri
        layout.prop(scene, "bsdd_dictionary_uri", text="Dictionary URI")

        # Button to fetch properties
        layout.operator("bsdd.fetch_properties", text="Fetch Properties")

        # Separator
        layout.separator()

        # Display fetched properties
        layout.label(text="Fetched Properties:")

        # Create a UIList
        row = layout.row()
        row.template_list("UI_UL_BSDDProperties_list", "", scene, "bsdd_properties_collection", scene, "bsdd_properties_index", rows=5)

        # Column for buttons related to the list
        col = row.column(align=True)
        col.operator("bsdd.show_property_details", text="Show Details")

        # Display selected property details in the panel
        if 0 <= scene.bsdd_properties_index < len(scene.bsdd_properties_collection):
            selected_prop = scene.bsdd_properties_collection[scene.bsdd_properties_index]
            layout.separator()
            box = layout.box()
            box.label(text="Property Details:", icon='INFO')  # 'INFO' is a valid icon

            # Display each attribute as a label (Read-Only)
            box.label(text=f"Code: {selected_prop.code}")
            box.label(text=f"Name: {selected_prop.name}")
            box.label(text=f"Definition: {selected_prop.definition}")
            box.label(text=f"Data Type: {selected_prop.dataType}")
            box.label(text=f"Property Value Kind: {selected_prop.propertyValueKind}")
            box.label(text=f"Example: {selected_prop.example}")
            box.label(text=f"Units: {selected_prop.units}")
            box.label(text=f"QUDT Codes: {selected_prop.qudtCodes}")
            box.label(text=f"Allowed Values: {selected_prop.allowedValues}")

            # Add a separator before the assignment section
            layout.separator()
            layout.label(text="Assign Property to Objects:", icon='CONSTRAINT')  # Corrected icon

            # Input for Property Set Name
            layout.prop(scene, "bsdd_property_set_name", text="Property Set Name")

            # Assign Property Section
            data_type = selected_prop.dataType.lower()
            layout.label(text=f"Enter Value for '{selected_prop.name}':")

            if data_type == "string":
                layout.prop(scene, "bsdd_property_value_str", text="")
            elif data_type == "boolean":
                layout.prop(scene, "bsdd_property_value_bool", text="")
            elif data_type in ["real", "number", "float"]:
                layout.prop(scene, "bsdd_property_value_float", text="")
            elif data_type == "integer":
                layout.prop(scene, "bsdd_property_value_int", text="")
            else:
                # For other data types, use a generic StringProperty
                layout.prop(scene, "bsdd_property_value_str", text="")

            # Assign Button
            layout.operator("bsdd.assign_property", text="Assign Property")

# ---------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------

classes = (
    BSDDProperty,
    FETCH_BSDD_PROPERTIES_OT_fetch,
    SHOW_PROPERTY_DETAILS_OT_show,
    ASSIGN_BSDD_PROPERTY_OT_assign,  # Updated operator
    UI_UL_BSDDProperties_list,
    BSDDProperties_PT_panel,
)

def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    
    # Add a collection property to store fetched properties
    bpy.types.Scene.bsdd_properties_collection = CollectionProperty(type=BSDDProperty)
    bpy.types.Scene.bsdd_properties_index = IntProperty(name="Index", default=-1)

    # Add a property for dictionary_uri with corrected subtype
    bpy.types.Scene.bsdd_dictionary_uri = StringProperty(
        name="Dictionary URI",
        description="URI of the bSDD dictionary to fetch properties from",
        default="https://identifier.buildingsmart.org/uri/recyclebim/recyclebim/0.2",
        subtype='NONE'  # Corrected subtype
    )

    # Add properties for user input based on dataType
    bpy.types.Scene.bsdd_property_value_str = StringProperty(
        name="Property Value",
        description="Value to assign to the selected property",
        default="",
        subtype='NONE'
    )
    bpy.types.Scene.bsdd_property_value_bool = BoolProperty(
        name="Property Value",
        description="Value to assign to the selected property",
        default=False
    )
    bpy.types.Scene.bsdd_property_value_float = FloatProperty(
        name="Property Value",
        description="Value to assign to the selected property",
        default=0.0
    )
    bpy.types.Scene.bsdd_property_value_int = IntProperty(
        name="Property Value",
        description="Value to assign to the selected property",
        default=0
    )
    
    # Register the new Property Set Name
    bpy.types.Scene.bsdd_property_set_name = StringProperty(
        name="Property Set Name",
        description="Name of the Property Set to assign the property to",
        default="CustomProperties",
        subtype='NONE'
    )

def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    
    del bpy.types.Scene.bsdd_properties_collection
    del bpy.types.Scene.bsdd_properties_index
    del bpy.types.Scene.bsdd_dictionary_uri
    del bpy.types.Scene.bsdd_property_value_str
    del bpy.types.Scene.bsdd_property_value_bool
    del bpy.types.Scene.bsdd_property_value_float
    del bpy.types.Scene.bsdd_property_value_int
    del bpy.types.Scene.bsdd_property_set_name

if __name__ == "__main__":
    register()