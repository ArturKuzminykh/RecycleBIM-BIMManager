#takes into account the reinforcement calculation, logic of material mixing, tested on full model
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
import bonsai.tool as tool
import mysql.connector
import datetime
import ast
import ifcopenshell
import ifcopenshell.util.element
import bmesh
from bonsai.bim.ifc import IfcStore

# ========================================================
# Helper Functions (Common)
# ========================================================

def get_pset_object(element, pset_name):
    if hasattr(element, "IsDefinedBy"):
        for rel in element.IsDefinedBy:
            if rel.is_a("IfcRelDefinesByProperties"):
                pset = rel.RelatingPropertyDefinition
                if pset.is_a("IfcPropertySet") and pset.Name == pset_name:
                    return pset
    return None

def get_property_value(data, property_name, default_value=None):
    for key, value in data.items():
        if isinstance(value, dict):
            val = get_property_value(value, property_name, default_value)
            if val is not None:
                return val
        elif key == property_name:
            return value
    return default_value

# ========================================================
# Project Data and Database Functions (Project & Components)
# ========================================================

def get_org_data(ifc):
    organizations = ifc.by_type("IfcOrganization")
    for o in organizations:
        if "revit" in o.Name.lower():
            continue
        return o.Name
    return None

def get_site_data(ifc):
    sites = ifc.by_type("IfcSite")
    for s in sites:
        lat = getattr(s, "RefLatitude", None)
        lon = getattr(s, "RefLongitude", None)
        if lat is not None and lon is not None:
            return lat, lon
    return None, None

def get_project_guid(ifc):
    projects = ifc.by_type("IfcProject")
    if projects:
        return projects[0].GlobalId
    return None

def convert_compound_angle_to_float(val):
    if isinstance(val, str) and val.startswith('('):
        try:
            val = ast.literal_eval(val)
        except Exception as e:
            print(f"Error converting angle string: {e}")
            return None
    if isinstance(val, (tuple, list)) and len(val) >= 3:
        try:
            degrees = float(val[0])
            minutes = float(val[1])
            seconds = float(val[2])
            fraction = float(val[3]) if len(val) > 3 else 0
            return degrees + minutes/60.0 + (seconds + fraction/1e6)/3600.0
        except Exception as e:
            print(f"Error converting angle tuple: {e}")
            return None
    try:
        return float(val)
    except Exception as e:
        print(f"Error converting value to float: {e}")
        return None

def update_db_with_mysql(data):
    try:
        connection = mysql.connector.connect(
            host='localhost',
            user='root',
            password='qazxswedc',
            database='rbmanager'
        )
        cursor = connection.cursor()
        sql = """
        INSERT INTO wastemanager_project 
        (demolition_operator_name, operator_email, location_latitude, location_longitude, 
         model_reference_number, type_of_building, year_of_construction, available_documentation, 
         demolition_start_date, estimated_end_date)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE 
            demolition_operator_name = VALUES(demolition_operator_name),
            operator_email = VALUES(operator_email),
            location_latitude = VALUES(location_latitude),
            location_longitude = VALUES(location_longitude),
            type_of_building = VALUES(type_of_building),
            year_of_construction = VALUES(year_of_construction),
            available_documentation = VALUES(available_documentation),
            demolition_start_date = VALUES(demolition_start_date),
            estimated_end_date = VALUES(estimated_end_date)
        """
        def parse_date(datestr):
            try:
                return datetime.datetime.strptime(datestr, "%Y-%m-%d").date() if datestr else None
            except ValueError:
                return None

        demolition_date = parse_date(data.get("demolition_start", ""))
        estimated_date = parse_date(data.get("estimated_end", ""))
        
        lat = convert_compound_angle_to_float(data.get("latitude"))
        lon = convert_compound_angle_to_float(data.get("longitude"))
        
        values = (
            data.get("org"),
            data.get("email"),
            lat,
            lon,
            data.get("model_id"),
            data.get("construction_type"),
            data.get("year_of_construction"),
            data.get("documentation_link"),
            demolition_date,
            estimated_date
        )
        
        cursor.execute(sql, values)
        connection.commit()
        print("Project values being inserted:", values)
        cursor.close()
        connection.close()
        return True
    except mysql.connector.Error as err:
        print(f"Error updating project data: {err}")
        return False

def fetch_db_with_mysql(model_id):
    try:
        connection = mysql.connector.connect(
            host='localhost',
            user='root',
            password='qazxswedc',
            database='rbmanager'
        )
        cursor = connection.cursor()
        sql = """
        SELECT demolition_operator_name, operator_email, location_latitude, location_longitude, 
               type_of_building, year_of_construction, available_documentation, demolition_start_date, estimated_end_date
        FROM wastemanager_project
        WHERE model_reference_number = %s
        """
        cursor.execute(sql, (model_id,))
        row = cursor.fetchone()
        cursor.close()
        connection.close()
        if row:
            (org, email, lat, lon, construction_type, year_of_construction, doc_link, demolition_start_date, estimated_end_date) = row
            return {
                "org": org,
                "email": email,
                "latitude": lat,
                "longitude": lon,
                "construction_type": construction_type,
                "year_of_construction": year_of_construction,
                "documentation_link": doc_link,
                "demolition_start": demolition_start_date,
                "estimated_end": estimated_end_date,
            }
        else:
            return None
    except mysql.connector.Error as err:
        print(f"Error fetching project SQL data: {err}")
        return None

# ========================================================
# Building Component Functions
# ========================================================

def get_property_from_product(product, property_name, default_value=None):
    import ifcopenshell.util.element as elem_util
    props = elem_util.get_psets(product)
    value = get_property_value(props, property_name)
    if value is None and product.is_a("IfcBuildingElementPart"):
        if hasattr(product, "Decomposes") and product.Decomposes:
            parent = product.Decomposes[0].RelatingObject
            parent_props = elem_util.get_psets(parent)
            value = get_property_value(parent_props, property_name)
    return value if value is not None else default_value

def get_first_available_property_with_parent(product, property_names, default=None):
    for name in property_names:
         val = get_property_from_product(product, name)
         if val is not None:
             return val
    return default

def calc_dissassembly_potential(product):
    conn_type = get_property_from_product(product, "TypeOfConnection")
    conn_access = get_property_from_product(product, "TypeOfAccessibility")
    indep = get_property_from_product(product, "TypeOfIndependency")
    form_containment = get_property_from_product(product, "TypeOfFormContainment")
    if conn_type is not None and conn_access is not None and indep is not None and form_containment is not None:
        try:
            conn_disassembly = 4 / ((1/float(conn_access)) + (1/float(conn_type)) + (1/float(indep)) + (1/float(form_containment)))
        except (ValueError, ZeroDivisionError):
            conn_disassembly = 0
    else:
        conn_disassembly = 0
    return conn_disassembly

length_candidates = ["Length", "NetLength", "ProjectionLength"]
area_candidates   = ["Area", "NetArea", "ProjectedArea"]
volume_candidates = ["Volume", "NetVolume", "GrossVolume"]

def get_recycleBIM_identification(product, model):
    for rel in model.get_inverse(product):
        if rel.is_a("IfcRelAssociatesClassification"):
            classification = rel.RelatingClassification
            if classification.is_a("IfcClassificationReference") and "RecycleBIM" in str(classification.ReferencedSource):
                return classification.Identification
    return None

def get_other_classification_identification(product, model):
    for rel in model.get_inverse(product):
        if rel.is_a("IfcRelAssociatesClassification"):
            classification = rel.RelatingClassification
            if classification.is_a("IfcClassificationReference") and "Recycle" not in str(classification.ReferencedSource):
                return classification.Identification

def insert_components_to_mysql(bc_data):
    try:
        connection = mysql.connector.connect(
            host='localhost',
            user='root',
            password='qazxswedc',
            database='rbmanager'
        )
        cursor = connection.cursor()
        sql = """
        INSERT INTO wastemanager_buildingcomponent
        (guid, mp_category, classification, description, can_be_reused, image_reference, market_declared_unit, product_quantity, has_potential_danger, detachability_coefficient, available_from, available_until, object_class, type_name, model_reference_number, price_per_market_declared_unit, performance_data, status, fast_sale)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE
            mp_category = VALUES(mp_category),
            classification = VALUES(classification),
            description = VALUES(description),
            can_be_reused = VALUES(can_be_reused),
            image_reference = VALUES(image_reference),
            market_declared_unit = VALUES(market_declared_unit),
            product_quantity = VALUES(product_quantity),
            has_potential_danger = VALUES(has_potential_danger),
            detachability_coefficient = VALUES(detachability_coefficient),
            available_from = VALUES(available_from),
            available_until = VALUES(available_until),
            object_class = VALUES(object_class),
            type_name = VALUES(type_name),
            model_reference_number = VALUES(model_reference_number),
            price_per_market_declared_unit = VALUES(price_per_market_declared_unit),
            performance_data = VALUES(performance_data),
            status = VALUES(status),
            fast_sale = VALUES(fast_sale)
        """
        count = 0
        for comp in bc_data:
            performance_data = comp.get("PerformanceData")
            values = (
            comp.get("guid"),
            comp.get("mp_category") or "",
            comp.get("classification") or "",
            comp.get("description") or "",  # new field
            1 if comp.get("canBeReused") else 0,
            comp.get("imageReference") or "",
            comp.get("marketDeclaredUnit") or "",
            comp.get("ProductQuantity") or 0,
            1 if comp.get("hasPotentialDanger") else 0,
            comp.get("detachabilityCoefficient") if comp.get("detachabilityCoefficient") is not None else None,
            comp.get("MPAvailableFrom") or None,
            comp.get("MPAvailableUntil") or None,
            comp.get("objectClass") or "",
            comp.get("type_name") or "",
            comp.get("modelReference") or "",
            comp.get("MPPrice") or 0.00,
            performance_data,
            comp.get("status") or "Pending approval",
            1 if comp.get("fast_sale") else 0
        )
            cursor.execute(sql, values)
            count += 1
        connection.commit()
        print("Inserted/Updated", count, "components.")
        cursor.close()
        connection.close()
        return True
    except mysql.connector.Error as err:
        print("Error inserting components:", err)
        return False

# ========================================================
# Material Data Functions
# ========================================================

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

def get_material_density(material, property_name="MassDensity"):
    for pset in getattr(material, "HasProperties", []):
        if pset.is_a("IfcMaterialProperties"):
            for prop in pset.Properties:
                if prop.Name == property_name:
                    return prop.NominalValue.wrappedValue
    return 0

def get_material_property(material, property_name):
    for pset in getattr(material, "HasProperties", []):
        if pset.is_a("IfcMaterialProperties"):
            for prop in pset.Properties:
                if prop.Name == property_name:
                    return prop.NominalValue.wrappedValue
    return None

def get_first_available_property(props, property_names, default=None):
    for name in property_names:
        val = get_property_value(props, name)
        if val is not None:
            return val
    return default

def build_global_id_lookup():
    lookup = {}
    for obj in bpy.data.objects:
        entity = tool.Ifc.get_entity(obj)
        if entity is not None:
            lookup[entity.GlobalId] = obj
    return lookup

global_id_lookup = build_global_id_lookup()

def find_blender_object_for_ifc(product):
    guid = product.GlobalId
    return global_id_lookup.get(guid)

def get_volume(obj):
    if not obj or obj.type != 'MESH':
        return 0.0
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    volume = bm.calc_volume()
    bm.free()
    return volume

def get_combined_code(codes, is_decomposable):
    """
    Function to determine the resulting EWC code based on input codes and decomposability.

    Parameters:
    codes (list of str): List of EWC codes.
    is_decomposable (bool): Flag indicating if the product can be decomposed.

    Returns:
    str: Resulting EWC code.
    """
    dangerous_codes = {"17_01_06", "17_02_04", "17_03_01", "17_03_03", "17_04_09", "17_04_10",
                       "17_05_03", "17_05_05", "17_05_07", "17_06_01", "17_06_03", "17_06_05",
                       "17_08_01", "17_09_01", "17_09_02", "17_09_03"}
    non_dangerous_metals = {"17_04_01", "17_04_02", "17_04_05"}
    codes_17_01 = {"17_01_01", "17_01_02", "17_01_03"}
    codes_17_02 = {"17_02_01", "17_02_02", "17_02_03"}

    code_set = set(codes)

    # If any dangerous substance is present
    if code_set.intersection(dangerous_codes):
        return "17_09_04"
    # Check for combinations of 17_01_01-03
    if code_set.issubset(codes_17_01):
        return "17_01_07"
    # Check for combinations of 17_02_01-03
    if code_set.issubset(codes_17_02):
        return "17_09_04"
    # Check for non-dangerous metals
    if code_set.issubset(non_dangerous_metals):
        return "17_04_07"
    # Check for presence of any dangerous metals
    if "17_04_09" in code_set:
        return "17_04_09"
    # Check for any combination of non-dangerous materials (excluding specific codes)
    if not code_set.intersection({"17_09_01", "17_09_02"}):
        return "17_09_04"
    # If decomposable, return individual codes as a comma-separated string
    if is_decomposable:
        return '; '.join(codes)
    # Default return if no specific rule matched
    return "17_09_04"

def parse_and_insert_material_data():
    model = IfcStore.get_file()
    if not model:
        print("No IFC file loaded.")
        return

    global global_id_lookup
    global_id_lookup = build_global_id_lookup()

    products = model.by_type('IfcBuildingElement')
    mat_data = []
    for product in products:
        product_guid = product.GlobalId
        product_type = product.ObjectType or product.is_a()
        elem_props = ifcopenshell.util.element.get_psets(product)
        # Fetch MPStatus from IFC for materials (default "Available")
        mp_status = get_property_value(elem_props, "MPStatus", "Pending approval")
        can_be_decomposed = get_property_value(elem_props, "CanBeDecomposed")
        avail_from = get_property_value(elem_props, "MPAvailableFrom")
        avail_until = get_property_value(elem_props, "MPAvailableUntil")
        
        if (can_be_decomposed is not None and (can_be_decomposed is True or str(can_be_decomposed).lower() in ["true", "yes", "1"])) or can_be_decomposed is None:
            mat_composition = get_property_value(elem_props, "MatComposition")
            mats_are_mixed = False
            waste_code = get_property_value(elem_props, "WasteCode")
            can_be_recycled = get_property_value(elem_props, "CanBeRecycled")
            quantity_per_reference_unit = get_property_value(elem_props, "MatQtoPerRefUnit")
            quantification_reference_unit = get_property_value(elem_props, "QtoRefUnit")
            mat_declared_unit = get_property_value(elem_props, "MatDeclaredUnit")
            
            if mat_composition:
                if ";" in mat_composition or "," in mat_composition:
                    materials = [s.strip() for s in mat_composition.replace(",", ";").split(";")]
                    waste_codes = ([s.strip() for s in waste_code.replace(",", ";").split(";")]
                                   if waste_code else ["" for _ in materials])
                    quantities_perunit = ([s.strip() for s in quantity_per_reference_unit.replace(",", ";").split(";")]
                                          if quantity_per_reference_unit else ["1" for _ in materials])
                    recyclables = ([s.strip() for s in can_be_recycled.replace(",", ";").split(";")]
                                   if can_be_recycled else ["False" for _ in materials])
                    declared_units = ([s.strip() for s in mat_declared_unit.replace(",", ";").split(";")]
                                      if mat_declared_unit else ["kg" for _ in materials])
                    waste_codes = ensure_list_length(waste_codes, len(materials), waste_codes[0] if waste_codes else "")
                    quantities_perunit = ensure_list_length(quantities_perunit, len(materials), "1")
                    recyclables = ensure_list_length(recyclables, len(materials), recyclables[0] if recyclables else "False")
                    declared_units = ensure_list_length(declared_units, len(materials), "kg")
                    mpmat_price_val = get_property_value(elem_props, "MPMatPrice")
                    if mpmat_price_val:
                        if ";" in str(mpmat_price_val) or "," in str(mpmat_price_val):
                            mpmat_prices = [s.strip() for s in str(mpmat_price_val).replace(",", ";").split(";")]
                        else:
                            mpmat_prices = [mpmat_price_val]
                    else:
                        mpmat_prices = ["0.00"] * len(materials)
                    mpmat_prices = ensure_list_length(mpmat_prices, len(materials), mpmat_prices[0] if mpmat_prices else "0.00")

                else:
                    materials = [mat_composition]
                    waste_codes = [waste_code if waste_code else ""]
                    quantities_perunit = [quantity_per_reference_unit if quantity_per_reference_unit else "1"]
                    recyclables = [can_be_recycled if can_be_recycled else "False"]
                    declared_units = [mat_declared_unit if mat_declared_unit else "kg"]
                    mpmat_price_val = get_property_value(elem_props, "MPMatPrice")
                    if not mpmat_price_val:
                        mpmat_price_val = "0.00"
                    mpmat_prices = [mpmat_price_val]
                quant_unit = quantification_reference_unit if quantification_reference_unit else "1pcs"
                if quant_unit == "1pcs":
                    pr_quantity = 1.0
                elif quant_unit == "1m":
                    length_value = get_first_available_property(elem_props, length_candidates)
                    try:
                        if product.is_a("IfcBeam"):
                            # For beams, the length is stored in mm, so convert to metres
                            pr_quantity = float(length_value) / 1000.0
                        else:
                            pr_quantity = float(length_value) * get_length_conversion_factor(model) if length_value else 0.0
                    except:
                        pr_quantity = 0.0

                elif quant_unit == "1m2":
                    area_value = get_first_available_property(elem_props, area_candidates)
                    try:
                        pr_quantity = float(area_value) if area_value else 0.0
                    except:
                        pr_quantity = 0.0
                elif quant_unit == "1m3":
                    volume_value = get_first_available_property(elem_props, volume_candidates)
                    try:
                        pr_quantity = float(volume_value) if volume_value else 0.0
                    except:
                        pr_quantity = 0.0
                else:
                    pr_quantity = 1.0

                for i in range(len(materials)):
                    try:
                        qty_per_unit = float(quantities_perunit[i])
                    except:
                        qty_per_unit = 1.0
                    guid_ind = f"{product_guid}_{i+1}"
                    record = {
                        "guid_ind": guid_ind,
                        "waste_code": waste_codes[i],
                        "declared_unit": declared_units[i],
                        "mat_quantity": round(pr_quantity * qty_per_unit, 2),
                        "is_recyclable": True if str(recyclables[i]).lower() in ["true", "yes", "1"] else False,
                        "available_from": avail_from,
                        "available_until": avail_until,
                        "is_decomposed": not mats_are_mixed,
                        "product_guid": product_guid,
                        "material_name": materials[i],
                        "product_type": product_type,
                        "product_ref_unit": quant_unit,
                        "quantity_per_product_ref_unit": qty_per_unit,
                        "product_quantity": round(pr_quantity, 2),
                        "price_per_declared_unit": 0.00,
                        "status": mp_status
                    }
                    mat_data.append(record)
            else:
                if product.IsDecomposedBy and product.IsDecomposedBy[0].RelatedObjects:
                    # First, collect all waste codes from the parts (ignoring parts with placeholder names)
                    parts_waste_codes = []
                    for part in product.IsDecomposedBy[0].RelatedObjects:
                        try:
                            mat_rel = part.HasAssociations[0].RelatingMaterial if part.HasAssociations else None
                            mat_name = mat_rel.Name if mat_rel else "NoMaterial"
                            if mat_name.startswith("GM") or mat_name in ("NoMaterial", "Unnamed"):
                                continue
                            code = get_material_property(mat_rel, "WasteCode") or ""
                            if code:
                                parts_waste_codes.append(code)
                        except Exception as e:
                            print(f"Error processing part {part.GlobalId}: {e}")
                    
                    # Compute the combined waste code from the parts' waste codes.
                    combined_code = get_combined_code(parts_waste_codes, is_decomposable=False)
                    
                    # Now iterate over the parts and create records that use the combined waste code.
                    for idx, part in enumerate(product.IsDecomposedBy[0].RelatedObjects, start=1):
                        try:
                            blender_obj = find_blender_object_for_ifc(part)
                            mat_rel = part.HasAssociations[0].RelatingMaterial if part.HasAssociations else None
                            mat_name = mat_rel.Name if mat_rel else "NoMaterial"
                            if mat_name.startswith("GM") or mat_name in ("NoMaterial", "Unnamed"):
                                continue
                            mat_density = get_material_density(mat_rel) if mat_rel else 0
                            mat_volume = get_volume(blender_obj) if blender_obj else 0
                            mat_mass = round(mat_density * mat_volume, 2)
                            guid_ind = f"{product_guid}_{idx}"
                            record = {
                                "guid_ind": guid_ind,
                                "waste_code": combined_code,
                                "declared_unit": "kg",
                                "mat_quantity": mat_mass,
                                "is_recyclable": True if str(get_material_property(mat_rel, "CanBeRecycled")).lower() in ["true", "yes", "1"] else False,
                                "available_from": avail_from,
                                "available_until": avail_until,
                                "is_decomposed": not mats_are_mixed,
                                "product_guid": product_guid,
                                "material_name": mat_name,
                                "product_type": product_type,
                                "product_ref_unit": "m3",
                                "quantity_per_product_ref_unit": mat_density,
                                "product_quantity": mat_volume,
                                "price_per_declared_unit": 0.00,
                                "status": mp_status
                            }
                            mat_data.append(record)
                            
                            # --- New Reinforcement Material Check for Decomposed Parts ---
                            reinforcement = get_material_property(mat_rel, "ReinforcementVolumeRatio")
                            if reinforcement is not None:
                                try:
                                    reinforcement_value = float(reinforcement)
                                except Exception as e:
                                    reinforcement_value = 0
                                if reinforcement_value > 0:
                                    guid_ind_rein = f"{product_guid}_{idx}_rein"
                                    reinforcement_record = {
                                        "guid_ind": guid_ind_rein,
                                        "waste_code": "17_04_05",
                                        "declared_unit": "kg",
                                        "mat_quantity": round(reinforcement_value * mat_volume, 2),
                                        "is_recyclable": True,
                                        "available_from": avail_from,
                                        "available_until": avail_until,
                                        "is_decomposed": not mats_are_mixed,
                                        "product_guid": product_guid,
                                        "material_name": "Reinforcement steel (auto)",
                                        "product_type": product_type,
                                        "product_ref_unit": "m3",
                                        "quantity_per_product_ref_unit": reinforcement_value,
                                        "product_quantity": mat_volume,
                                        "price_per_declared_unit": 0.00,
                                        "status": mp_status
                                    }
                                    mat_data.append(reinforcement_record)
                        except Exception as e:
                            print(f"Error processing part {part.GlobalId}: {e}")

                # Processing non-decomposed products without a material composition (existing logic)
                else:
                    try:
                        blender_obj = find_blender_object_for_ifc(product)
                        mat_rel = product.HasAssociations[0].RelatingMaterial if product.HasAssociations else None
                        mat_name = mat_rel.Name if mat_rel else "NoMaterial"
                        mat_density = get_material_density(mat_rel) if mat_rel else 0
                        mat_volume = get_volume(blender_obj) if blender_obj else 0
                        mat_mass = round(mat_density * mat_volume, 2)
                        guid_ind = f"{product_guid}_1"
                        record = {
                            "guid_ind": guid_ind,
                            "waste_code": get_material_property(mat_rel, "WasteCode") or "",
                            "declared_unit": "kg",
                            "mat_quantity": mat_mass,
                            "is_recyclable": True if str(get_material_property(mat_rel, "CanBeRecycled")).lower() in ["true", "yes", "1"] else False,
                            "available_from": avail_from,
                            "available_until": avail_until,
                            "is_decomposed": not mats_are_mixed,
                            "product_guid": product_guid,
                            "material_name": mat_name,
                            "product_type": product_type,
                            "product_ref_unit": "m3",
                            "quantity_per_product_ref_unit": mat_density,
                            "product_quantity": mat_volume,
                            "price_per_declared_unit": 0.00,
                            "status": mp_status
                        }
                        mat_data.append(record)
                        
                        # --- New Reinforcement Material Check for Non-Decomposed Product ---
                        reinforcement = get_material_property(mat_rel, "ReinforcementVolumeRatio")
                        if reinforcement is not None:
                            try:
                                reinforcement_value = float(reinforcement)
                            except Exception as e:
                                reinforcement_value = 0
                            if reinforcement_value > 0:
                                guid_ind_rein = f"{product_guid}_2"
                                reinforcement_record = {
                                    "guid_ind": guid_ind_rein,
                                    "waste_code": "17_04_05",
                                    "declared_unit": "kg",
                                    "mat_quantity": round(reinforcement_value * mat_volume, 2),
                                    "is_recyclable": True,
                                    "available_from": avail_from,
                                    "available_until": avail_until,
                                    "is_decomposed": not mats_are_mixed,
                                    "product_guid": product_guid,
                                    "material_name": "Reinforcement steel (auto)",
                                    "product_type": product_type,
                                    "product_ref_unit": "m3",
                                    "quantity_per_product_ref_unit": reinforcement_value,
                                    "product_quantity": mat_volume,
                                    "price_per_declared_unit": 0.00,
                                    "status": mp_status
                                }
                                mat_data.append(reinforcement_record)
                    except Exception as e:
                        print(f"Error processing element {product.GlobalId}: {e}")
                        
        else:
            mat_composition = get_property_value(elem_props, "MatComposition")
            mats_are_mixed = True
            # Also fetch MPStatus for this branch
            mp_status = get_property_value(elem_props, "MPStatus", "Pending approval")
            if mat_composition:
                if ";" in mat_composition or "," in mat_composition:
                    materials = [s.strip() for s in mat_composition.replace(",", ";").split(";")]
                    waste_codes = ([s.strip() for s in waste_code.replace(",", ";").split(";")]
                                if waste_code else ["" for _ in materials])
                    quantities_perunit = ([s.strip() for s in quantity_per_reference_unit.replace(",", ";").split(";")]
                                        if quantity_per_reference_unit else ["1" for _ in materials])
                    recyclables = ([s.strip() for s in can_be_recycled.replace(",", ";").split(";")]
                                if can_be_recycled else ["False" for _ in materials])
                    declared_units = ([s.strip() for s in mat_declared_unit.replace(",", ";").split(";")]
                                    if mat_declared_unit else ["kg" for _ in materials])
                    waste_codes = ensure_list_length(waste_codes, len(materials), waste_codes[0] if waste_codes else "")
                    quantities_perunit = ensure_list_length(quantities_perunit, len(materials), "1")
                    recyclables = ensure_list_length(recyclables, len(materials), recyclables[0] if recyclables else "False")
                    declared_units = ensure_list_length(declared_units, len(materials), "kg")
                else:
                    materials = [mat_composition]
                    waste_codes = [waste_code if waste_code else ""]
                    quantities_perunit = [quantity_per_reference_unit if quantity_per_reference_unit else "1"]
                    recyclables = [can_be_recycled if can_be_recycled else "False"]
                    declared_units = [mat_declared_unit if mat_declared_unit else "kg"]
                
                # Compute the combined waste code if more than one material is present.
                # Note: Here we pass is_decomposable as False so that the function returns the combined code.
                if len(materials) > 1:
                    combined_code = get_combined_code(waste_codes, is_decomposable=False)
                else:
                    combined_code = waste_codes[0] if waste_codes else ""
                
                quant_unit = quantification_reference_unit if quantification_reference_unit else "1pcs"
                if quant_unit == "1pcs":
                    pr_quantity = 1.0
                elif quant_unit == "1m":
                    length_value = get_first_available_property(elem_props, length_candidates)
                    try:
                        pr_quantity = float(length_value) * get_length_conversion_factor(model) if length_value else 0.0
                    except:
                        pr_quantity = 0.0
                elif quant_unit == "1m2":
                    area_value = get_first_available_property(elem_props, area_candidates)
                    try:
                        pr_quantity = float(area_value) if area_value else 0.0
                    except:
                        pr_quantity = 0.0
                elif quant_unit == "1m3":
                    volume_value = get_first_available_property(elem_props, volume_candidates)
                    try:
                        pr_quantity = float(volume_value) if volume_value else 0.0
                    except:
                        pr_quantity = 0.0
                else:
                    pr_quantity = 1.0

                for i in range(len(materials)):
                    try:
                        qty_per_unit = float(quantities_perunit[i])
                    except:
                        qty_per_unit = 1.0
                    guid_ind = f"{product_guid}_{i+1}"
                    record = {
                        "guid_ind": guid_ind,
                        # Instead of individual waste code, assign the combined code
                        "waste_code": combined_code,
                        "declared_unit": declared_units[i],
                        "mat_quantity": round(pr_quantity * qty_per_unit, 2),
                        "is_recyclable": True if str(recyclables[i]).lower() in ["true", "yes", "1"] else False,
                        "available_from": avail_from,
                        "available_until": avail_until,
                        "is_decomposed": not mats_are_mixed,
                        "product_guid": product_guid,
                        "material_name": materials[i],
                        "product_type": product_type,
                        "product_ref_unit": quant_unit,
                        "quantity_per_product_ref_unit": qty_per_unit,
                        "product_quantity": round(pr_quantity, 2),
                        "price_per_declared_unit": 0.00,
                        "status": mp_status
                    }
                    mat_data.append(record)

            # Processing decomposed products in a mixed materials scenario
            elif product.IsDecomposedBy and product.IsDecomposedBy[0].RelatedObjects:
                # First, collect all waste codes from the parts (ignoring parts with placeholder names)
                parts_waste_codes = []
                for part in product.IsDecomposedBy[0].RelatedObjects:
                    try:
                        mat_rel = part.HasAssociations[0].RelatingMaterial if part.HasAssociations else None
                        mat_name = mat_rel.Name if mat_rel else "NoMaterial"
                        if mat_name in ("NoMaterial", "GM", "Unnamed"):
                            continue
                        code = get_material_property(mat_rel, "WasteCode") or ""
                        if code:
                            parts_waste_codes.append(code)
                    except Exception as e:
                        print(f"Error processing part {part.GlobalId}: {e}")
                
                combined_code = get_combined_code(parts_waste_codes, is_decomposable=False)
                
                for idx, part in enumerate(product.IsDecomposedBy[0].RelatedObjects, start=1):
                    try:
                        blender_obj = find_blender_object_for_ifc(part)
                        mat_rel = part.HasAssociations[0].RelatingMaterial if part.HasAssociations else None
                        mat_name = mat_rel.Name if mat_rel else "NoMaterial"
                        if mat_name in ("NoMaterial", "GM", "Unnamed"):
                            continue
                        mat_density = get_material_density(mat_rel) if mat_rel else 0
                        mat_volume = get_volume(blender_obj) if blender_obj else 0
                        mat_mass = round(mat_density * mat_volume, 2)
                        guid_ind = f"{product_guid}_{idx}"
                        record = {
                            "guid_ind": guid_ind,
                            "waste_code": combined_code,
                            "declared_unit": "kg",
                            "mat_quantity": mat_mass,
                            "is_recyclable": True if str(get_material_property(mat_rel, "CanBeRecycled")).lower() in ["true", "yes", "1"] else False,
                            "available_from": avail_from,
                            "available_until": avail_until,
                            "is_decomposed": not mats_are_mixed,
                            "product_guid": product_guid,
                            "material_name": mat_name,
                            "product_type": product_type,
                            "product_ref_unit": "m3",
                            "quantity_per_product_ref_unit": mat_density,
                            "product_quantity": mat_volume,
                            "price_per_declared_unit": 0.00,
                            "status": mp_status
                        }
                        mat_data.append(record)
                        
                        # --- New Reinforcement Material Check for Decomposed Parts in Mixed Scenario ---
                        reinforcement = get_material_property(mat_rel, "ReinforcementVolumeRatio")
                        if reinforcement is not None:
                            try:
                                reinforcement_value = float(reinforcement)
                            except Exception as e:
                                reinforcement_value = 0
                            if reinforcement_value > 0:
                                guid_ind_rein = f"{product_guid}_{idx}_rein"
                                reinforcement_record = {
                                    "guid_ind": guid_ind_rein,
                                    "waste_code": "17_04_05",
                                    "declared_unit": "kg",
                                    "mat_quantity": round(reinforcement_value * mat_volume, 2),
                                    "is_recyclable": True,
                                    "available_from": avail_from,
                                    "available_until": avail_until,
                                    "is_decomposed": not mats_are_mixed,
                                    "product_guid": product_guid,
                                    "material_name": "Reinforcement steel (auto)",
                                    "product_type": product_type,
                                    "product_ref_unit": "m3",
                                    "quantity_per_product_ref_unit": reinforcement_value,
                                    "product_quantity": mat_volume,
                                    "price_per_declared_unit": 0.00,
                                    "status": mp_status
                                }
                                mat_data.append(reinforcement_record)
                    except Exception as e:
                        print(f"Error processing part {part.GlobalId}: {e}")

            # Processing non-decomposed products in mixed materials scenario
            else:
                try:
                    blender_obj = find_blender_object_for_ifc(product)
                    mat_rel = product.HasAssociations[0].RelatingMaterial if product.HasAssociations else None
                    mat_name = mat_rel.Name if mat_rel else "NoMaterial"
                    mat_density = get_material_density(mat_rel) if mat_rel else 0
                    mat_volume = get_volume(blender_obj) if blender_obj else 0
                    mat_mass = round(mat_density * mat_volume, 2)
                    guid_ind = f"{product_guid}_1"
                    record = {
                        "guid_ind": guid_ind,
                        "waste_code": get_material_property(mat_rel, "WasteCode") or "",
                        "declared_unit": "kg",
                        "mat_quantity": mat_mass,
                        "is_recyclable": True if str(get_material_property(mat_rel, "CanBeRecycled")).lower() in ["true", "yes", "1"] else False,
                        "available_from": avail_from,
                        "available_until": avail_until,
                        "is_decomposed": not mats_are_mixed,
                        "product_guid": product_guid,
                        "material_name": mat_name,
                        "product_type": product_type,
                        "product_ref_unit": "m3",
                        "quantity_per_product_ref_unit": mat_density,
                        "product_quantity": mat_volume,
                        "price_per_declared_unit": 0.00,
                        "status": mp_status
                    }
                    mat_data.append(record)
                    
                    # --- New Reinforcement Material Check for Non-Decomposed in Mixed Scenario ---
                    reinforcement = get_material_property(mat_rel, "ReinforcementVolumeRatio")
                    if reinforcement is not None:
                        try:
                            reinforcement_value = float(reinforcement)
                        except Exception as e:
                            reinforcement_value = 0
                        if reinforcement_value > 0:
                            guid_ind_rein = f"{product_guid}_2"
                            reinforcement_record = {
                                "guid_ind": guid_ind_rein,
                                "waste_code": "17_04_05",
                                "declared_unit": "kg",
                                "mat_quantity": round(reinforcement_value * mat_volume, 2),
                                "is_recyclable": True,
                                "available_from": avail_from,
                                "available_until": avail_until,
                                "is_decomposed": not mats_are_mixed,
                                "product_guid": product_guid,
                                "material_name": "Reinforcement steel (auto)",
                                "product_type": product_type,
                                "product_ref_unit": "m3",
                                "quantity_per_product_ref_unit": reinforcement_value,
                                "product_quantity": mat_volume,
                                "price_per_declared_unit": 0.00,
                                "status": mp_status
                            }
                            mat_data.append(reinforcement_record)
                except Exception as e:
                    print(f"Error processing element {product.GlobalId}: {e}")
                        
    try:
        conn = mysql.connector.connect(
            host='localhost',
            user='root',
            password='qazxswedc',
            database='rbmanager'
        )
        cursor = conn.cursor()
        fieldnames = [
            "guid_ind", "waste_code", "declared_unit", "mat_quantity", "is_recyclable",
            "available_from", "available_until", "is_decomposed", "product_guid",
            "material_name", "product_type", "product_ref_unit", "quantity_per_product_ref_unit",
            "product_quantity", "price_per_declared_unit", "status"
        ]
        placeholders = ', '.join(['%s'] * len(fieldnames))
        insert_query = f"""INSERT INTO wastemanager_buildingmaterial
            ({', '.join(fieldnames)})
            VALUES ({placeholders})
            ON DUPLICATE KEY UPDATE
                waste_code = VALUES(waste_code),
                declared_unit = VALUES(declared_unit),
                mat_quantity = VALUES(mat_quantity),
                is_recyclable = VALUES(is_recyclable),
                available_from = VALUES(available_from),
                available_until = VALUES(available_until),
                is_decomposed = VALUES(is_decomposed),
                product_guid = VALUES(product_guid),
                material_name = VALUES(material_name),
                product_type = VALUES(product_type),
                product_ref_unit = VALUES(product_ref_unit),
                quantity_per_product_ref_unit = VALUES(quantity_per_product_ref_unit),
                product_quantity = VALUES(product_quantity),
                price_per_declared_unit = VALUES(price_per_declared_unit),
                status = VALUES(status)
        """
        for record in mat_data:
            values = [record[field] for field in fieldnames]
            cursor.execute(insert_query, values)
        conn.commit()
        print("Material data successfully inserted into MySQL database.")
    except Exception as e:
        print("Error inserting material data:", e)
    finally:
        cursor.close()
        conn.close()

# ========================================================
# Global Variables for Project Data Storage
# ========================================================

stored_email = None
stored_org = None
stored_latitude = None
stored_longitude = None
stored_model_id = None
stored_construction_type = None
stored_year_of_construction = None
stored_documentation_link = None
stored_demolition_start = None
stored_estimated_end = None

# ========================================================
# Operators: Project & Components
# ========================================================

class RB_OT_FetchIFCData(bpy.types.Operator):
    bl_idname = "rbmanager.fetch_ifc_data"
    bl_label = "Fetch IFC Data"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        ifc = tool.Ifc.get()
        org = get_org_data(ifc)
        if org is None:
            self.report({'WARNING'}, "No valid organization found in IFC.")
        else:
            context.scene.rbmanager_org_name = org
        
        lat, lon = get_site_data(ifc)
        if lat is None or lon is None:
            self.report({'WARNING'}, "No valid IfcSite coordinates found in IFC.")
        else:
            context.scene.rbmanager_latitude = str(lat)
            context.scene.rbmanager_longitude = str(lon)
        
        model_id = get_project_guid(ifc)
        if model_id is None:
            self.report({'WARNING'}, "No valid IfcProject found in IFC.")
        else:
            context.scene.rbmanager_model_id = model_id
        
        self.report({'INFO'}, f"Fetched IFC Data: Org='{org}', Lat='{lat}', Lon='{lon}', Model ID='{model_id}'")
        return {'FINISHED'}

class RB_OT_StoreData(bpy.types.Operator):
    bl_idname = "rbmanager.store_data"
    bl_label = "Store Data"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        global stored_email, stored_org, stored_latitude, stored_longitude, stored_model_id
        global stored_construction_type, stored_year_of_construction, stored_documentation_link
        global stored_demolition_start, stored_estimated_end
        
        email = context.scene.rbmanager_email.strip()
        org_name = context.scene.rbmanager_org_name.strip()
        latitude = context.scene.rbmanager_latitude.strip()
        longitude = context.scene.rbmanager_longitude.strip()
        model_id = context.scene.rbmanager_model_id.strip()
        construction_type = context.scene.rbmanager_construction_type
        year_of_construction = context.scene.rbmanager_year_of_construction
        documentation_link = context.scene.rbmanager_documentation_link.strip()
        demolition_start = context.scene.rbmanager_demolition_start.strip()
        estimated_end = context.scene.rbmanager_estimated_end.strip()
        
        if not email:
            self.report({'WARNING'}, "No email provided!")
            return {'CANCELLED'}
        if not org_name:
            self.report({'WARNING'}, "No organization data available!")
            return {'CANCELLED'}
        if not model_id:
            self.report({'WARNING'}, "No project Model ID available!")
            return {'CANCELLED'}
        
        stored_email = email
        stored_org = org_name
        stored_latitude = latitude
        stored_longitude = longitude
        stored_model_id = model_id
        stored_construction_type = construction_type
        stored_year_of_construction = year_of_construction
        stored_documentation_link = documentation_link
        stored_demolition_start = demolition_start
        stored_estimated_end = estimated_end
        
        self.report({'INFO'}, "Project data stored.")
        return {'FINISHED'}

class RB_OT_UpdateDB(bpy.types.Operator):
    bl_idname = "rbmanager.update_db"
    bl_label = "Update DB"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        global stored_email, stored_org, stored_latitude, stored_longitude, stored_model_id
        global stored_construction_type, stored_year_of_construction, stored_documentation_link
        global stored_demolition_start, stored_estimated_end
        
        if not stored_email or not stored_org or not stored_model_id:
            self.report({'WARNING'}, "Essential project data missing. Please fetch and store project data first.")
            return {'CANCELLED'}
        
        data = {
            "email": stored_email,
            "org": stored_org,
            "latitude": stored_latitude,
            "longitude": stored_longitude,
            "model_id": stored_model_id,
            "construction_type": stored_construction_type,
            "year_of_construction": stored_year_of_construction,
            "documentation_link": stored_documentation_link,
            "demolition_start": stored_demolition_start,
            "estimated_end": stored_estimated_end,
        }
        
        if update_db_with_mysql(data):
            self.report({'INFO'}, "Project database updated successfully.")
            return {'FINISHED'}
        else:
            self.report({'ERROR'}, "Project database update failed.")
            return {'CANCELLED'}

class RB_OT_FetchSQLData(bpy.types.Operator):
    bl_idname = "rbmanager.fetch_sql_data"
    bl_label = "Fetch SQL Data"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        model_id = context.scene.rbmanager_model_id.strip()
        if not model_id:
            self.report({'WARNING'}, "No Model ID provided.")
            return {'CANCELLED'}
        
        record = fetch_db_with_mysql(model_id)
        if record is None:
            self.report({'WARNING'}, f"No record found for Model ID: {model_id}")
            return {'CANCELLED'}
        
        print("Fetched SQL record:", record)
        
        context.scene.rbmanager_org_name = record.get("org") or ""
        context.scene.rbmanager_email = record.get("email") or ""
        context.scene.rbmanager_latitude = str(record.get("latitude")) if record.get("latitude") is not None else ""
        context.scene.rbmanager_longitude = str(record.get("longitude")) if record.get("longitude") is not None else ""
        context.scene.rbmanager_construction_type = record.get("construction_type") or "RESIDENTIAL"
        context.scene.rbmanager_year_of_construction = record.get("year_of_construction") or 0
        context.scene.rbmanager_documentation_link = record.get("documentation_link") or ""
        if record.get("demolition_start"):
            context.scene.rbmanager_demolition_start = record.get("demolition_start").strftime("%Y-%m-%d")
        else:
            context.scene.rbmanager_demolition_start = ""
        if record.get("estimated_end"):
            context.scene.rbmanager_estimated_end = record.get("estimated_end").strftime("%Y-%m-%d")
        else:
            context.scene.rbmanager_estimated_end = ""
        
        self.report({'INFO'}, "Project SQL data fetched and updated in Blender.")
        return {'FINISHED'}

class RB_OT_InsertComponents(bpy.types.Operator):
    bl_idname = "rbmanager.insert_components"
    bl_label = "Insert Components"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        model_ref = context.scene.rbmanager_model_id.strip()
        if not model_ref:
            self.report({'WARNING'}, "Project Model ID not found. Please fetch project data first.")
            return {'CANCELLED'}
        
        model = IfcStore.get_file()
        if model is None:
            self.report({'WARNING'}, "No IFC file loaded.")
            return {'CANCELLED'}
        
        products = model.by_type('IfcBuildingElement') + model.by_type('IfcBuildingElementPart')
        bc_data = []
        import ifcopenshell.util.element as elem_util
        
        for product in products:
            guid = product.GlobalId
            object_class = product.is_a()
            type_name = product.ObjectType or ""
            model_reference = model_ref

            mpcategory = get_recycleBIM_identification(product, model)
            classification = get_other_classification_identification(product, model)
            
            has_potential_danger = get_property_from_product(product, "HasPotentialDanger")
            can_be_reused = get_property_from_product(product, "CanBeReused")
            image_reference = get_property_from_product(product, "ImageRef")
            market_declared_unit = get_property_from_product(product, "MarketDeclaredUnit")
            detachability_coefficient = calc_dissassembly_potential(product)
            
            mp_price = get_property_from_product(product, "MPPrice", 0.0)
            mp_available_from = get_property_from_product(product, "MPAvailableFrom")
            mp_available_until = get_property_from_product(product, "MPAvailableUntil")
            mp_status = get_property_from_product(product, "MPStatus", "Pending approval")
            mp_fast_sale = get_property_from_product(product, "MPFastSale", False)
            mp_description = get_property_from_product(product, "MPDescription", "")
            
            if market_declared_unit is not None:
                if market_declared_unit == "1pcs":
                    product_qto = 1
                elif market_declared_unit == "1m":
                    length_val = get_first_available_property_with_parent(product, length_candidates, default=0)
                    try:
                        product_qto = float(length_val)
                    except (ValueError, TypeError):
                        product_qto = 0
                elif market_declared_unit == "1m2":
                    area_val = get_first_available_property_with_parent(product, area_candidates, default=0)
                    try:
                        product_qto = float(area_val)
                    except (ValueError, TypeError):
                        product_qto = 0
                elif market_declared_unit == "1m3":
                    volume_val = get_first_available_property_with_parent(product, volume_candidates, default=0)
                    try:
                        product_qto = float(volume_val)
                    except (ValueError, TypeError):
                        product_qto = 0
                else:
                    product_qto = 0
            else:
                product_qto = 0
            
            performance_data = '{"Prop1": "Label1", "Prop2": "Label2", "Prop3": "Label3"}'
            
            bc_dict = {
                "guid": guid,
                "modelReference": model_reference,
                "objectClass": object_class,
                "mp_category": mpcategory,
                "type_name": type_name,
                "classification": classification,
                "hasPotentialDanger": bool(has_potential_danger),
                "canBeReused": bool(can_be_reused),
                "detachabilityCoefficient": detachability_coefficient,
                "imageReference": image_reference,
                "marketDeclaredUnit": market_declared_unit,
                "ProductQuantity": product_qto,
                "PerformanceData": performance_data,
                "MPPrice": mp_price,
                "MPAvailableFrom": mp_available_from,
                "MPAvailableUntil": mp_available_until,
                "status": mp_status,
                "fast_sale": bool(mp_fast_sale),
                "description": mp_description
            }
            bc_data.append(bc_dict)
        
        # Group IfcBeam elements with identical properties (apart from GUID) and sum their quantities.
        grouped_data = {}
        non_grouped_data = []
        
        for comp in bc_data:
            if comp["objectClass"] == "IfcBeam":
                # Create a grouping key based on the properties you consider identical.
                group_key = (
                    comp["mp_category"],
                    comp["type_name"],
                    comp["classification"],
                    comp["marketDeclaredUnit"],
                    comp["hasPotentialDanger"],
                    comp["canBeReused"],
                    comp["detachabilityCoefficient"],
                    comp["MPAvailableFrom"],
                    comp["MPAvailableUntil"],
                    comp["MPPrice"],
                    comp["status"],
                    comp["fast_sale"],
                    comp["description"],
                    comp["PerformanceData"]
                )
                if group_key in grouped_data:
                    grouped_data[group_key]["ProductQuantity"] += comp["ProductQuantity"]
                else:
                    grouped_data[group_key] = comp.copy()
            else:
                non_grouped_data.append(comp)
        
        final_bc_data = non_grouped_data + list(grouped_data.values())
        
        if insert_components_to_mysql(final_bc_data):
            self.report({'INFO'}, f"Inserted/Updated {len(final_bc_data)} building components into SQL.")
            return {'FINISHED'}
        else:
            self.report({'ERROR'}, "Failed to insert/update building components.")
            return {'CANCELLED'}


class RB_OT_UpdateComponentsData(bpy.types.Operator):
    bl_idname = "rbmanager.update_components_data"
    bl_label = "Update Components Data"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        model_ref = context.scene.rbmanager_model_id.strip()
        if not model_ref:
            self.report({'WARNING'}, "No project Model ID found.")
            return {'CANCELLED'}
        
        model = IfcStore.get_file()
        if model is None:
            self.report({'WARNING'}, "No IFC file loaded.")
            return {'CANCELLED'}
        
        try:
            connection = mysql.connector.connect(
                host='localhost',
                user='root',
                password='qazxswedc',
                database='rbmanager'
            )
            cursor = connection.cursor()
            
            sql = """
            SELECT guid, available_from, available_until, price_per_market_declared_unit, fast_sale, description
            FROM wastemanager_buildingcomponent
            WHERE model_reference_number = %s
            """

            cursor.execute(sql, (model_ref,))
            records = cursor.fetchall()
            cursor.close()
            connection.close()
        except mysql.connector.Error as err:
            self.report({'ERROR'}, f"Error fetching SQL data: {err}")
            return {'CANCELLED'}

        from ifcopenshell.util import element as elem_util
        from ifcopenshell.api import run
        updated_count = 0
        for rec in records:
            guid, available_from, available_until, mp_price, fast_sale, description = rec
            try:
                element = model.by_guid(guid)
            except RuntimeError:
                print(f"Element with GUID {guid} not found in IFC. Skipping update.")
                continue

            pset_obj = get_pset_object(element, "CDWMgmt_Pset")
            if not pset_obj:
                print(f"CDWMgmt_Pset not found for element {guid}. Skipping update.")
                continue

            current_pset = elem_util.get_psets(element).get("CDWMgmt_Pset", {})
            new_properties = {}
            if "MPPrice" in current_pset:
                new_properties["MPPrice"] = mp_price
            if "MPAvailableFrom" in current_pset:
                new_properties["MPAvailableFrom"] = available_from if available_from else ""
            if "MPAvailableUntil" in current_pset:
                new_properties["MPAvailableUntil"] = available_until if available_until else ""
            if "MPFastSale" in current_pset:
                new_properties["MPFastSale"] = fast_sale
            # NEW: Update MPDescription if present in the IFC property set
            if "MPDescription" in current_pset:
                new_properties["MPDescription"] = description

            if new_properties:
                try:
                    run("pset.edit_pset", model, pset=pset_obj, properties=new_properties)
                    updated_count += 1
                    print(f"Updated element {guid} with {new_properties}")
                except Exception as e:
                    print(f"Error updating properties for element {guid}: {e}")
            else:
                print(f"No matching market properties found in CDWMgmt_Pset for element {guid}.")


        self.report({'INFO'}, f"Updated {updated_count} components from SQL data.")
        return {'FINISHED'}


# ========================================================
# Operator: Material Data Insertion
# ========================================================

class RB_OT_InsertMaterialData(bpy.types.Operator):
    bl_idname = "rbmanager.insert_material_data"
    bl_label = "Insert Material Data"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        parse_and_insert_material_data()
        self.report({'INFO'}, "Material data parsing and insertion complete.")
        return {'FINISHED'}

# ========================================================
# Single Combined Panel under the Tab "RBManager2market"
# ========================================================

class RB_PT_ManagerPanel(bpy.types.Panel):
    bl_label = "BIM2Market"
    bl_idname = "RB_PT_manager_panel"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'RBManager'  # Common tab name

    def draw(self, context):
        layout = self.layout
        scn = context.scene

        # Project Data Section
        layout.label(text="Project Data:")
        layout.prop(scn, "rbmanager_email", text="Email")
        layout.prop(scn, "rbmanager_org_name", text="Organization")
        layout.prop(scn, "rbmanager_latitude", text="Latitude")
        layout.prop(scn, "rbmanager_longitude", text="Longitude")
        layout.prop(scn, "rbmanager_model_id", text="Model ID")
        layout.prop(scn, "rbmanager_construction_type", text="Type")
        layout.prop(scn, "rbmanager_year_of_construction", text="Year Built")
        layout.prop(scn, "rbmanager_documentation_link", text="Documentation Link")
        layout.prop(scn, "rbmanager_demolition_start", text="Demolition Start")
        layout.prop(scn, "rbmanager_estimated_end", text="Estimated End")
        
        layout.separator()
        row = layout.row()
        row.operator(RB_OT_FetchIFCData.bl_idname, text="Fetch IFC Data")
        row.operator(RB_OT_StoreData.bl_idname, text="Store Data")
        row.operator(RB_OT_UpdateDB.bl_idname, text="Update DB")
        row.operator(RB_OT_FetchSQLData.bl_idname, text="Fetch SQL Data")
        
        layout.separator()
        # Building Components Section
        layout.label(text="Building Components:")
        row = layout.row(align=True)
        row.operator(RB_OT_InsertComponents.bl_idname, text="Insert Components")
        row.operator(RB_OT_UpdateComponentsData.bl_idname, text="Update Components Data")
        
        layout.separator()
        # Material Data Section
        layout.label(text="Material Data:")
        layout.operator(RB_OT_InsertMaterialData.bl_idname, text="Insert Material Data")

# ========================================================
# Registration
# ========================================================

classes = (
    RB_OT_FetchIFCData,
    RB_OT_StoreData,
    RB_OT_UpdateDB,
    RB_OT_FetchSQLData,
    RB_OT_InsertComponents,
    RB_OT_UpdateComponentsData,
    RB_OT_InsertMaterialData,
    RB_PT_ManagerPanel,
)

def register():
    for cls in classes:
        bpy.utils.register_class(cls)
        
    bpy.types.Scene.rbmanager_email = bpy.props.StringProperty(
        name="Email",
        description="Enter your email address"
    )
    bpy.types.Scene.rbmanager_org_name = bpy.props.StringProperty(
        name="Organization",
        description="Fetched organization name from IFC"
    )
    bpy.types.Scene.rbmanager_latitude = bpy.props.StringProperty(
        name="Latitude",
        description="Fetched RefLatitude from IfcSite"
    )
    bpy.types.Scene.rbmanager_longitude = bpy.props.StringProperty(
        name="Longitude",
        description="Fetched RefLongitude from IfcSite"
    )
    bpy.types.Scene.rbmanager_model_id = bpy.props.StringProperty(
        name="ModelID",
        description="Fetched Model ID (IfcProject GlobalId) from IFC"
    )
    bpy.types.Scene.rbmanager_construction_type = bpy.props.EnumProperty(
        name="TypeOfConstruction",
        description="Select the type of construction",
        items=[
            ("RESIDENTIAL", "Residential", "Residential construction"),
            ("COMMERCIAL", "Commercial", "Commercial construction"),
            ("INDUSTRIAL", "Industrial", "Industrial construction"),
            ("PUBLIC", "Public", "Public construction"),
            ("INFRASTRUCTURAL", "Infrastructural", "Infrastructural construction"),
            ("HISTORICAL", "Historical", "Historical construction"),
            ("MIXED_USE", "Mixed-use", "Mixed-use construction")
        ],
        default="RESIDENTIAL"
    )
    bpy.types.Scene.rbmanager_year_of_construction = bpy.props.IntProperty(
        name="Year Built",
        description="Year of construction",
        default=1996,
        min=0
    )
    bpy.types.Scene.rbmanager_documentation_link = bpy.props.StringProperty(
        name="Documentation Link",
        description="URL to documentation"
    )
    bpy.types.Scene.rbmanager_demolition_start = bpy.props.StringProperty(
        name="Demolition Start YYYY-MM-DD",
        description="Demolition start date (YYYY-MM-DD)"
    )
    bpy.types.Scene.rbmanager_estimated_end = bpy.props.StringProperty(
        name="Estimated End YYYY-MM-DD",
        description="Estimated end date (YYYY-MM-DD)"
    )

def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
        
    del bpy.types.Scene.rbmanager_email
    del bpy.types.Scene.rbmanager_org_name
    del bpy.types.Scene.rbmanager_latitude
    del bpy.types.Scene.rbmanager_longitude
    del bpy.types.Scene.rbmanager_model_id
    del bpy.types.Scene.rbmanager_construction_type
    del bpy.types.Scene.rbmanager_year_of_construction
    del bpy.types.Scene.rbmanager_documentation_link
    del bpy.types.Scene.rbmanager_demolition_start
    del bpy.types.Scene.rbmanager_estimated_end

if __name__ == "__main__":
    register()
