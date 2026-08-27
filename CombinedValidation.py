bl_info = {
    "name": "All-in-One Validation (Arrays & Market QTO)",
    "author": "Artur Kuzminykh",
    "version": (1, 0, 0),
    "blender": (2, 80, 0),
    "location": "3D View > Sidebar > RBManager > All-in-One Validation",
    "description": "Runs both array-length validation and Market QTO validation in one go, coloring fails red and writing one CSV.",
    "category": "3D View",
}

import bpy
import re
import os
import csv
import bmesh

# If you have BlenderBIM/Bonsai
try:
    from bonsai.bim.ifc import IfcStore
    import ifcopenshell
    import ifcopenshell.util.element
    import bonsai.tool as tool
except ImportError:
    pass

# =========================
# 1) ARRAY-WIRE/RED LOGIC
# =========================

def get_ifc_entity(obj):
    """Retrieve the IFC entity from an object (BlenderBIM / Bonsai)."""
    if not hasattr(obj, "BIMObjectProperties"):
        return None
    bim_props = obj.BIMObjectProperties
    if not hasattr(bim_props, "ifc_definition_id"):
        return None
    entity_id = bim_props.ifc_definition_id
    if not entity_id:
        return None

    try:
        ifc_file = IfcStore.get_file()
    except:
        ifc_file = None

    if not ifc_file:
        return None

    return ifc_file.by_id(entity_id)

def validate_arrays_wire_red_in_memory():
    """
    Reproduces the exact logic from the first script (array-length check),
    but instead of immediately coloring objects, we store pass/fail info.
    
    Returns:
       fail_dict: {obj.name: set_of_fail_reasons}
         If set_of_fail_reasons is empty => it passed the array check.
    """
    # The three properties to compare
    props_to_check = ["MatQtoPerRefUnit", "MatComposition", "WasteCode"]

    def split_val(s):
        # Split by comma or semicolon, ignoring empties
        return [x.strip() for x in re.split(r"[;,]", s.strip()) if x.strip()]

    # Attempt IFC file retrieval
    try:
        ifc_file = IfcStore.get_file()
    except:
        ifc_file = None

    fail_dict = {}

    if not ifc_file:
        # No IFC => we can't validate anything
        return fail_dict  # i.e. everything is "passing" by default

    # Find all objects that have IFC data
    ifc_objects = [obj for obj in bpy.data.objects if get_ifc_entity(obj)]
    if not ifc_objects:
        # No IFC-backed objects => all pass by default
        return fail_dict

    for obj in ifc_objects:
        entity = get_ifc_entity(obj)
        if not entity:
            continue

        fail_dict[obj.name] = set()  # Start with empty set of fail reasons

        # Attempt to retrieve the relevant psets
        try:
            psets = ifcopenshell.util.element.get_psets(entity)
        except:
            psets = {}
        pset_recycle = psets.get("CDWMgmt_Pset", {})

        if not pset_recycle:
            # If the object doesn't have the pset, treat as all empty => pass
            continue

        # Split each property into an array
        arrays = []
        for prop_name in props_to_check:
            raw_val = pset_recycle.get(prop_name, "")
            arrays.append(split_val(raw_val))

        lengths = [len(a) for a in arrays]

        # pass if all array lengths match (including zero)
        if len(set(lengths)) != 1:
            # failing => array mismatch
            fail_dict[obj.name].add("Array length mismatch")

    return fail_dict


# =========================
# 2) MARKET QTO + CSV LOGIC
# =========================

length_candidates = ["Length", "NetLength", "ProjectionLength"]
area_candidates   = ["Area", "NetArea", "ProjectedArea"]
volume_candidates = ["Volume", "NetVolume", "GrossVolume"]

def get_property_value(data, property_name, default_value=None):
    for key, value in data.items():
        if isinstance(value, dict):
            val = get_property_value(value, property_name, default_value)
            if val is not None:
                return val
        elif key == property_name:
            return value
    return default_value

def ensure_list_length(lst, target_length, default_value):
    if len(lst) < target_length:
        lst += [default_value] * (target_length - len(lst))
    return lst

def get_length_conversion_factor(model):
    factor = 1.0
    units = model.by_type('IfcUnitAssignment')
    if units:
        for unit in units[0].Units:
            if unit.is_a('IfcSIUnit') and unit.UnitType == 'LENGTHUNIT':
                if unit.Name == 'METRE':
                    factor = 0.001
                elif unit.Name == 'MILLIMETRE':
                    factor = 1.0
                elif unit.Name == 'CENTIMETRE':
                    factor = 0.1
                break
    return factor

def get_first_available_property(props, property_names, default=None):
    for name in property_names:
        val = get_property_value(props, name)
        if val is not None:
            return val
    return default

def parse_material_data_dryrun():
    """
    This function reproduces your parse_and_insert_material_data code EXACTLY
    but does NOT do any MySQL insertion. It just returns 'mat_data'.
    """
    try:
        model = IfcStore.get_file()
    except:
        model = None
    if not model:
        return []

    products = model.by_type('IfcBuildingElement')
    mat_data = []

    for product in products:
        product_guid = product.GlobalId
        product_type = product.ObjectType or product.is_a()
        elem_props = ifcopenshell.util.element.get_psets(product)

        mp_status = get_property_value(elem_props, "MPStatus", "Pending approval")
        can_be_decomposed = get_property_value(elem_props, "CanBeDecomposed")
        avail_from = get_property_value(elem_props, "MPAvailableFrom")
        avail_until = get_property_value(elem_props, "MPAvailableUntil")

        mat_composition = get_property_value(elem_props, "MatComposition")
        waste_code = get_property_value(elem_props, "WasteCode")
        can_be_recycled = get_property_value(elem_props, "CanBeRecycled")
        quantity_per_reference_unit = get_property_value(elem_props, "MatQtoPerRefUnit")
        quantification_reference_unit = get_property_value(elem_props, "QtoRefUnit")
        mat_declared_unit = get_property_value(elem_props, "MatDeclaredUnit")

        # Compute product_quantity from QtoRefUnit logic
        product_quantity = 1.0
        if quantification_reference_unit:
            qto = quantification_reference_unit.lower()
            if qto == "1m":
                length_value = get_first_available_property(elem_props, length_candidates)
                try:
                    if product.is_a("IfcBeam"):
                        product_quantity = float(length_value) / 1000.0 if length_value else 0.0
                    else:
                        product_quantity = float(length_value) * get_length_conversion_factor(model) if length_value else 0.0
                except:
                    product_quantity = 0.0
            elif qto == "1m2":
                area_value = get_first_available_property(elem_props, area_candidates)
                try:
                    product_quantity = float(area_value) if area_value else 0.0
                except:
                    product_quantity = 0.0
            elif qto == "1m3":
                volume_value = get_first_available_property(elem_props, volume_candidates)
                try:
                    product_quantity = float(volume_value) if volume_value else 0.0
                except:
                    product_quantity = 0.0
            else:
                product_quantity = 1.0

        # is the product "mixed" or "decomposed"?
        if (can_be_decomposed is None or str(can_be_decomposed).lower() in ["true","yes","1"]):
            # not "mixed"
            mats_are_mixed = False
            if mat_composition:
                # Possibly multiple materials
                if ";" in mat_composition or "," in mat_composition:
                    materials = [s.strip() for s in mat_composition.replace(",", ";").split(";")]
                    wcodes = [s.strip() for s in (waste_code or "").replace(",", ";").split(";")] if waste_code else ["" for _ in materials]
                    quantities_perunit = [s.strip() for s in (quantity_per_reference_unit or "").replace(",", ";").split(";")] if quantity_per_reference_unit else ["1" for _ in materials]
                    recyclables = [s.strip() for s in (can_be_recycled or "").replace(",", ";").split(";")] if can_be_recycled else ["False" for _ in materials]
                    declared_units = [s.strip() for s in (mat_declared_unit or "").replace(",", ";").split(";")] if mat_declared_unit else ["kg" for _ in materials]

                    wcodes = ensure_list_length(wcodes, len(materials), "")
                    quantities_perunit = ensure_list_length(quantities_perunit, len(materials), "1")
                    recyclables = ensure_list_length(recyclables, len(materials), "False")
                    declared_units = ensure_list_length(declared_units, len(materials), "kg")

                    for i, mat_name in enumerate(materials):
                        try:
                            qty_per_unit = float(quantities_perunit[i])
                        except:
                            qty_per_unit = 1.0
                        record = {
                            "guid_ind": f"{product_guid}_{i+1}",
                            "waste_code": wcodes[i],
                            "declared_unit": declared_units[i],
                            "mat_quantity": round(product_quantity * qty_per_unit, 2),
                            "is_recyclable": str(recyclables[i]).lower() in ["true","yes","1"],
                            "available_from": avail_from,
                            "available_until": avail_until,
                            "is_decomposed": not mats_are_mixed,
                            "product_guid": product_guid,
                            "material_name": mat_name,
                            "product_type": product_type,
                            "product_ref_unit": quantification_reference_unit or "1pcs",
                            "quantity_per_product_ref_unit": qty_per_unit,
                            "product_quantity": round(product_quantity, 2),
                            "price_per_declared_unit": 0.00,
                            "status": mp_status
                        }
                        mat_data.append(record)
                else:
                    # single material
                    try:
                        qty_per_unit = float(quantity_per_reference_unit) if quantity_per_reference_unit else 1.0
                    except:
                        qty_per_unit = 1.0
                    record = {
                        "guid_ind": f"{product_guid}_1",
                        "waste_code": waste_code or "",
                        "declared_unit": mat_declared_unit or "kg",
                        "mat_quantity": round(product_quantity * qty_per_unit, 2),
                        "is_recyclable": str(can_be_recycled).lower() in ["true","yes","1"] if can_be_recycled else False,
                        "available_from": avail_from,
                        "available_until": avail_until,
                        "is_decomposed": not mats_are_mixed,
                        "product_guid": product_guid,
                        "material_name": mat_composition.strip(),
                        "product_type": product_type,
                        "product_ref_unit": quantification_reference_unit or "1pcs",
                        "quantity_per_product_ref_unit": qty_per_unit,
                        "product_quantity": round(product_quantity, 2),
                        "price_per_declared_unit": 0.00,
                        "status": mp_status
                    }
                    mat_data.append(record)
            else:
                # no mat_composition => ...
                pass
        else:
            # mats_are_mixed = True => ...
            pass

    return mat_data

def validate_market_full_logic_in_memory():
    """
    Reproduces the logic from the second script’s Operator,
    but instead of coloring objects or writing CSV, we collect
    pass/fail reasons into a dict keyed by GlobalId.
    """
    all_records = parse_material_data_dryrun()
    from collections import defaultdict
    fail_info = defaultdict(set)  # guid => set of reasons

    if not all_records:
        return fail_info  # empty => no failures (or no IFC)

    # Evaluate each record
    product_fail = defaultdict(bool)

    for rec in all_records:
        guid = rec.get("product_guid", "")
        p_qty = rec.get("product_quantity", 0.0)
        m_qty = rec.get("mat_quantity", 0.0)
        w_code = (rec.get("waste_code", "") or "").strip().upper()
        mat_name = (rec.get("material_name", "") or "").strip().upper()

        if p_qty <= 0:
            product_fail[guid] = True
            fail_info[guid].add("product_quantity <= 0")

        if m_qty == 0:
            product_fail[guid] = True
            fail_info[guid].add("mat_quantity == 0")

        if (not w_code) or (w_code == "NOCODE"):
            product_fail[guid] = True
            fail_info[guid].add("waste_code empty or NOCODE")

        if (not mat_name) or (mat_name == "NOMATERIAL"):
            product_fail[guid] = True
            fail_info[guid].add("material_name empty or NoMaterial")

    return fail_info


# =========================
# 3) COMBINED OPERATOR
# =========================

class IFC_OT_ValidateAllInOne(bpy.types.Operator):
    """
    Runs both validation checks in one pass:
      1) Array-wire/red (length mismatch)  
      2) Market QTO logic (4 conditions)  
    Any object failing either => Red. Otherwise => Wire/white.  
    Writes one CSV with fail reasons from both checks.
    """
    bl_idname = "ifc.validate_all_in_one"
    bl_label = "Validate All (Arrays + Market QTO)"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        # 1) Array length check
        array_fail_dict = validate_arrays_wire_red_in_memory()
        #    array_fail_dict: {obj.name: set_of_fail_reasons}

        # 2) Market QTO check
        market_fail_dict = validate_market_full_logic_in_memory()
        #    market_fail_dict: {guid: set_of_fail_reasons}

        # We now unify the pass/fail and color the objects
        # For coloring, we need to map: 
        #   - array_fail is keyed by obj.name
        #   - market_fail is keyed by GUID
        # We'll store the final reasons in a structure keyed by object for easy CSV output.

        from collections import defaultdict
        final_fail_info = defaultdict(set)  # object_name => set_of_fail_reasons

        # 2.1) Build a map from GUID => object
        guid_to_obj = {}
        for obj in bpy.data.objects:
            try:
                ent = tool.Ifc.get_entity(obj)
                if ent:
                    guid_to_obj[ent.GlobalId] = obj
            except:
                pass

        # 2.2) Mark the array-fail reasons first
        for obj_name, reasons in array_fail_dict.items():
            if reasons:
                final_fail_info[obj_name].update(reasons)

        # 2.3) Mark the QTO-fail reasons
        #      We'll convert guid => obj.name if possible, then add them.
        for guid, reasons in market_fail_dict.items():
            obj = guid_to_obj.get(guid)
            if obj:
                final_fail_info[obj.name].update(reasons)
            # If there's an IFC product that doesn't have a corresponding Blender object,
            # we skip it. Typically all IFC products do have objects though.

        # 2.4) Color objects
        num_fail = 0
        num_pass = 0
        visited_obj_names = set()

        for guid, obj in guid_to_obj.items():
            visited_obj_names.add(obj.name)
            if final_fail_info[obj.name]:
                # fail => red
                obj.display_type = 'SOLID'
                obj.color = (1.0, 0.0, 0.0, 1.0)
                num_fail += 1
            else:
                # pass => wire white
                obj.display_type = 'WIRE'
                obj.color = (1.0, 1.0, 1.0, 1.0)
                num_pass += 1

        # If there's an object that has array-fail in final_fail_info but we didn't see it in guid_to_obj
        # (maybe some object with IFC but not recognized?), color that too:
        for obj_name, reasons in final_fail_info.items():
            if obj_name not in visited_obj_names:
                obj = bpy.data.objects.get(obj_name)
                if obj and reasons:
                    obj.display_type = 'SOLID'
                    obj.color = (1.0, 0.0, 0.0, 1.0)
                    num_fail += 1

        # All others remain as-is. (Or you could color them wire, if you prefer.)

        # 3) Write one CSV
        self.write_fail_csv(final_fail_info)

        self.report({'INFO'}, f"All validations done. Passed={num_pass}, Failed={num_fail}. CSV written.")
        return {'FINISHED'}

    def write_fail_csv(self, final_fail_info):
        folder = bpy.path.abspath("//")
        csv_path = os.path.join(folder, "CombinedValidation_FailReport.csv")

        # Gather failing rows
        rows = []
        for obj_name, reasons in final_fail_info.items():
            if reasons:
                row_reasons = "; ".join(sorted(reasons))
                rows.append((obj_name, row_reasons))

        if not rows:
            # If no fails, still write an empty file with headers:
            rows = []

        try:
            with open(csv_path, "w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerow(["ObjectName", "Fail Reasons"])
                for row in rows:
                    writer.writerow(row)
            print(f"[Validation] Wrote combined fail report to {csv_path}")
        except Exception as e:
            print(f"[Validation] Error writing CSV: {e}")


# =========================
# 4) RESET OPERATOR + PANEL
# =========================

class IFC_OT_ResetAllInOne(bpy.types.Operator):
    """
    Resets display_type to SOLID and color to white for all IFC objects.
    """
    bl_idname = "ifc.reset_all_in_one"
    bl_label = "Reset All-In-One Validation"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        count_reset = 0
        for obj in bpy.data.objects:
            try:
                ent = tool.Ifc.get_entity(obj)
                if ent:
                    obj.display_type = 'SOLID'
                    obj.color = (1.0, 1.0, 1.0, 1.0)
                    count_reset += 1
            except:
                pass

        self.report({'INFO'}, f"Reset {count_reset} IFC objects to solid/white.")
        return {'FINISHED'}


class IFC_PT_AllInOnePanel(bpy.types.Panel):
    """Single Panel in RBManager for the combined validations"""
    bl_label = "All-in-One Validation"
    bl_idname = "IFC_PT_AllInOnePanel"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "RBManager"

    def draw(self, context):
        layout = self.layout
        layout.label(text="Run both validations at once:")
        layout.operator(IFC_OT_ValidateAllInOne.bl_idname, text="Validate All")
        layout.separator()
        layout.operator(IFC_OT_ResetAllInOne.bl_idname, text="Reset")


# =============
# REGISTER
# =============

classes = (
    IFC_OT_ValidateAllInOne,
    IFC_OT_ResetAllInOne,
    IFC_PT_AllInOnePanel,
)

def register():
    for cls in classes:
        bpy.utils.register_class(cls)

def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)

if __name__ == "__main__":
    register()
