# Fusion 360 API Configuration

# Base URL für den Fusion 360 Server
BASE_URL = "http://localhost:5000"

# API Endpoints
ENDPOINTS = {
    "holes": f"{BASE_URL}/holes",
    "destroy": f"{BASE_URL}/destroy",
    "witzenmann": f"{BASE_URL}/Witzenmann",
    "spline": f"{BASE_URL}/spline",
    "sweep": f"{BASE_URL}/sweep",
    "undo": f"{BASE_URL}/undo",
    "list_entities": f"{BASE_URL}/list_entities",
    "count_parameters": f"{BASE_URL}/count_parameters",
    "list_parameters": f"{BASE_URL}/list_parameters",
    "export_step": f"{BASE_URL}/Export_STEP",
    "export_stl": f"{BASE_URL}/Export_STL",
    "screenshot": f"{BASE_URL}/screenshot",
    "fillet_edges": f"{BASE_URL}/fillet_edges",
    "change_parameter": f"{BASE_URL}/set_parameter",
    "draw_cylinder": f"{BASE_URL}/draw_cylinder",
    "draw_box": f"{BASE_URL}/Box",
    "shell_body": f"{BASE_URL}/shell_body",
    "draw_lines": f"{BASE_URL}/draw_lines",
    "extrude": f"{BASE_URL}/extrude_last_sketch",
    "extrude_thin": f"{BASE_URL}/extrude_thin",
    "cut_extrude": f"{BASE_URL}/cut_extrude",
    "revolve": f"{BASE_URL}/revolve",
    "draw_arc": f"{BASE_URL}/arc",
    "draw_one_line": f"{BASE_URL}/draw_one_line",
    "circular_pattern": f"{BASE_URL}/circular_pattern",
    "ellipsie": f"{BASE_URL}/ellipsis",
    "draw2Dcircle": f"{BASE_URL}/create_circle",
    "loft": f"{BASE_URL}/loft",
    "test_connection": f"{BASE_URL}/test_connection",
    "draw_sphere": f"{BASE_URL}/sphere",
    "threaded": f"{BASE_URL}/threaded",
    "delete_everything": f"{BASE_URL}/delete_everything",
    "boolean_operation": f"{BASE_URL}/boolean_operation",
    "draw_2d_rectangle": f"{BASE_URL}/draw_2d_rectangle",
    "rectangular_pattern": f"{BASE_URL}/rectangular_pattern",
    "draw_text": f"{BASE_URL}/draw_text",
    "move_body": f"{BASE_URL}/move_body",
    "add_constraint": f"{BASE_URL}/add_constraint",
    "update_dimension": f"{BASE_URL}/update_dimension",
    "delete_constraint": f"{BASE_URL}/delete_constraint",
    # Entity editing endpoints (using entity tokens)
    "move_body_by_token": f"{BASE_URL}/move_body_by_token",
    "delete_body_by_token": f"{BASE_URL}/delete_body_by_token",
    "delete_entity_by_token": f"{BASE_URL}/delete_entity_by_token",
    "edit_extrude_distance": f"{BASE_URL}/edit_extrude_distance",
    "get_body_info": f"{BASE_URL}/get_body_info",
    "get_feature_info": f"{BASE_URL}/get_feature_info",
    "set_body_visibility": f"{BASE_URL}/set_body_visibility",
}

# Request Headers
HEADERS = {"Content-Type": "application/json"}

# Timeouts (in Sekunden)
REQUEST_TIMEOUT = 30
