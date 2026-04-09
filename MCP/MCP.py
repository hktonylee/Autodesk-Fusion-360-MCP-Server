import adsk.core, adsk.fusion, traceback
from http.server import HTTPServer, BaseHTTPRequestHandler
from http import HTTPStatus
import threading
import json
import time
import queue
from pathlib import Path
import math
import os
from .config import SERVER_HOST, SERVER_PORT, SHOW_STARTUP_MESSAGES

ModelParameterSnapshot = []
httpd = None
task_queue = queue.Queue()  # Queue for thread-safe actions
response_dict = {}  # Dictionary to store task responses by task_id
response_lock = threading.Lock()  # Lock for thread-safe access to response_dict
task_id_counter = 0  # Counter for generating unique task IDs
last_error = None  # Stores last error message from Fusion-side handlers
last_error_lock = threading.Lock()  # Lock for thread-safe access to last_error
original_message_box = None  # Wrapped UI messageBox reference

# Event Handler Variables
app = None
ui = None
design = None
handlers = []
stopFlag = None
myCustomEvent = "MCPTaskEvent"
customEvent = None


def set_task_response(task_id, success, message, error=None, entity_data=None):
    """Store task response in the response dictionary

    Args:
        task_id: Unique identifier for the task
        success: Whether the task succeeded
        message: Response message
        error: Error details if failed
        entity_data: Dict containing entity info (entityToken, name, bodies, etc.)
    """
    global response_dict, response_lock
    with response_lock:
        response_dict[task_id] = {
            "success": success,
            "message": message,
            "error": error,
            "completed": True,
            "entity_data": entity_data,
        }


def record_last_error(message):
    """Record the last error message so it can be returned to the client."""
    global last_error, last_error_lock
    with last_error_lock:
        last_error = message


def clear_last_error():
    """Clear any recorded error before starting a new task."""
    global last_error, last_error_lock
    with last_error_lock:
        last_error = None


def get_last_error():
    """Retrieve the last recorded error."""
    global last_error, last_error_lock
    with last_error_lock:
        return last_error


def wrap_message_box(ui):
    """Wrap ui.messageBox to capture error messages from Fusion-side handlers."""
    global original_message_box
    if ui is None or original_message_box is not None:
        return

    original_message_box = ui.messageBox

    def message_box_wrapper(message, *args, **kwargs):
        if isinstance(message, str):
            normalized = message.strip()
            if normalized.startswith("Failed") or normalized.startswith("Error"):
                record_last_error(message)
                # Suppress error message boxes; errors are returned via MCP response.
                return None
        return original_message_box(message, *args, **kwargs)

    ui.messageBox = message_box_wrapper


def get_task_response(task_id, timeout=5.0):
    """Wait for and retrieve task response"""
    global response_dict, response_lock
    start_time = time.time()
    while time.time() - start_time < timeout:
        with response_lock:
            if task_id in response_dict and response_dict[task_id].get("completed"):
                response = response_dict.pop(task_id)
                return response
        time.sleep(0.05)  # Small sleep to avoid busy waiting
    return {
        "success": False,
        "message": "Task timeout",
        "error": "Task did not complete within timeout period",
    }


def generate_task_id():
    """Generate a unique task ID"""
    global task_id_counter
    task_id_counter += 1
    return task_id_counter


# Event Handler Class
class TaskEventHandler(adsk.core.CustomEventHandler):
    """
    Custom Event Handler for processing tasks from the queue
    This is used, because Fusion 360 API is not thread-safe
    """

    def __init__(self):
        super().__init__()

    def notify(self, args):
        global task_queue, ModelParameterSnapshot, design, ui
        try:
            if design:
                # Update parameter snapshot
                ModelParameterSnapshot = get_model_parameters(design)

                # Process task queue
                while not task_queue.empty():
                    try:
                        task = task_queue.get_nowait()
                        self.process_task(task)
                    except queue.Empty:
                        break
                    except Exception as e:
                        # If task has an ID, report the error
                        if len(task) > 0 and isinstance(task[-1], int):
                            task_id = task[-1]
                            set_task_response(
                                task_id,
                                False,
                                f"Task error: {str(e)}",
                                traceback.format_exc(),
                            )
                        continue

        except Exception as e:
            pass

    def process_task(self, task):
        """Processes a single task"""
        global design, ui

        # Extract task_id (always the last element)
        task_id = task[-1] if len(task) > 0 and isinstance(task[-1], int) else None
        task_name = task[0] if len(task) > 0 else "unknown"
        entity_data = None  # Will store entity info from functions that return it

        try:
            clear_last_error()
            if task[0] == "set_parameter":
                set_parameter(design, ui, task[1], task[2])
            elif task[0] == "draw_box":
                entity_data = draw_Box(
                    design,
                    ui,
                    task[1],
                    task[2],
                    task[3],
                    task[4],
                    task[5],
                    task[6],
                    task[7],
                    task[8] if len(task) > 8 else None,  # target_face
                )
            elif task[0] == "draw_witzenmann":
                draw_Witzenmann(design, ui, task[1], task[2])
            elif task[0] == "export_stl":
                export_as_STL(design, ui, task[1])
            elif task[0] == "fillet_edges":
                fillet_edges(design, ui, task[1])
            elif task[0] == "export_step":
                export_as_STEP(design, ui, task[1])
            elif task[0] == "draw_cylinder":
                entity_data = draw_cylinder(
                    design,
                    ui,
                    task[1],
                    task[2],
                    task[3],
                    task[4],
                    task[5],
                    task[6],
                    task[7] if len(task) > 7 else None,  # target_face
                )
            elif task[0] == "shell_body":
                shell_existing_body(design, ui, task[1], task[2])
            elif task[0] == "capture_screenshot":
                entity_data = capture_screenshot(
                    design, ui, task[1], task[2], task[3], task[4]
                )
            elif task[0] == "undo":
                undo(design, ui)
            elif task[0] == "draw_lines":
                draw_lines(design, ui, task[1], task[2])
            elif task[0] == "extrude_last_sketch":
                entity_data = extrude_last_sketch(design, ui, task[1], task[2])
            elif task[0] == "revolve_profile":
                revolve_profile(design, ui, task[1])
            elif task[0] == "arc":
                arc(design, ui, task[1], task[2], task[3], task[4], task[5])
            elif task[0] == "draw_one_line":
                draw_one_line(
                    design,
                    ui,
                    task[1],
                    task[2],
                    task[3],
                    task[4],
                    task[5],
                    task[6],
                    task[7],
                )
            elif task[0] == "holes":
                holes(design, ui, task[1], task[2], task[3], task[4])
            elif task[0] == "circle":
                draw_circle(
                    design,
                    ui,
                    task[1],
                    task[2],
                    task[3],
                    task[4],
                    task[5],
                    task[6] if len(task) > 6 else None,  # target_face
                )
            elif task[0] == "extrude_thin":
                entity_data = extrude_thin(design, ui, task[1], task[2])
            elif task[0] == "select_body":
                select_body(design, ui, task[1])
            elif task[0] == "select_sketch":
                select_sketch(design, ui, task[1])
            elif task[0] == "spline":
                spline(design, ui, task[1], task[2])
            elif task[0] == "sweep":
                entity_data = sweep(design, ui)
            elif task[0] == "cut_extrude":
                cut_extrude(design, ui, task[1])
            elif task[0] == "circular_pattern":
                circular_pattern(design, ui, task[1], task[2], task[3])
            elif task[0] == "offsetplane":
                offsetplane(design, ui, task[1], task[2])
            elif task[0] == "loft":
                entity_data = loft(design, ui, task[1])
            elif task[0] == "ellipsis":
                draw_ellipis(
                    design,
                    ui,
                    task[1],
                    task[2],
                    task[3],
                    task[4],
                    task[5],
                    task[6],
                    task[7],
                    task[8],
                    task[9],
                    task[10],
                )
            elif task[0] == "draw_sphere":
                entity_data = create_sphere(
                    design,
                    ui,
                    task[1],
                    task[2],
                    task[3],
                    task[4],
                    task[5] if len(task) > 5 else None,  # target_face
                )
            elif task[0] == "threaded":
                create_thread(design, ui, task[1], task[2])
            elif task[0] == "delete_everything":
                delete(design, ui)
            elif task[0] == "boolean_operation":
                boolean_operation(design, ui, task[1])
            elif task[0] == "draw_2d_rectangle":
                draw_2d_rect(
                    design,
                    ui,
                    task[1],
                    task[2],
                    task[3],
                    task[4],
                    task[5],
                    task[6],
                    task[7],
                )
            elif task[0] == "rectangular_pattern":
                rect_pattern(
                    design,
                    ui,
                    task[1],
                    task[2],
                    task[3],
                    task[4],
                    task[5],
                    task[6],
                    task[7],
                )
            elif task[0] == "draw_text":
                entity_data = draw_text(
                    design,
                    ui,
                    task[1],
                    task[2],
                    task[3],
                    task[4],
                    task[5],
                    task[6],
                    task[7],
                    task[8],
                    task[9],
                    task[10],
                )
            elif task[0] == "move_body":
                move_last_body(design, ui, task[1], task[2], task[3])
            # Entity editing functions (using entity tokens)
            elif task[0] == "move_body_by_token":
                entity_data = move_body_by_token(
                    design, ui, task[1], task[2], task[3], task[4]
                )
            elif task[0] == "delete_body_by_token":
                entity_data = delete_body_by_token(design, ui, task[1])
            elif task[0] == "delete_entity_by_token":
                entity_data = delete_entity_by_token(design, ui, task[1])
            elif task[0] == "edit_extrude_distance":
                entity_data = edit_extrude_distance(design, ui, task[1], task[2])
            elif task[0] == "get_body_info_by_token":
                entity_data = get_body_info_by_token(design, ui, task[1])
            elif task[0] == "get_feature_info_by_token":
                entity_data = get_feature_info_by_token(design, ui, task[1])
            elif task[0] == "set_body_visibility":
                entity_data = set_body_visibility_by_token(design, ui, task[1], task[2])
            elif task[0] == "list_entities":
                entity_data = list_entities(design, ui)
            elif task[0] == "add_constraint":
                entity_data = add_constraint(design, ui, task[1])
            elif task[0] == "update_dimension":
                entity_data = update_dimension(design, ui, task[1])
            elif task[0] == "delete_constraint":
                entity_data = delete_constraint(design, ui)

            # If any Fusion-side error was recorded via messageBox, return it
            if task_id is not None:
                error_message = get_last_error()
                if error_message:
                    set_task_response(
                        task_id, False, f"{task_name} failed", error=error_message
                    )
                else:
                    set_task_response(
                        task_id,
                        True,
                        f"{task_name} completed successfully",
                        entity_data=entity_data,
                    )

        except Exception as e:
            error_msg = traceback.format_exc()
            if task_id is not None:
                set_task_response(
                    task_id, False, f"{task_name} failed: {str(e)}", error_msg
                )


class TaskThread(threading.Thread):
    def __init__(self, event):
        threading.Thread.__init__(self)
        self.stopped = event

    def run(self):
        # Fire custom event every 200ms for task processing
        while not self.stopped.wait(0.2):
            try:
                app.fireCustomEvent(myCustomEvent, json.dumps({}))
            except:
                break


###Geometry Functions######


def draw_text(
    design,
    ui,
    text,
    thickness,
    x_1,
    y_1,
    z_1,
    x_2,
    y_2,
    z_2,
    extrusion_value,
    plane="XY",
):
    """
    Creates extruded 3D text.

    Returns:
        dict: Entity data with feature and body information, or None on failure
    """
    rootComp = design.rootComponent
    sketches = rootComp.sketches

    if plane == "XY":
        sketch = sketches.add(rootComp.xYConstructionPlane)
    elif plane == "XZ":
        sketch = sketches.add(rootComp.xZConstructionPlane)
    elif plane == "YZ":
        sketch = sketches.add(rootComp.yZConstructionPlane)
    point_1 = adsk.core.Point3D.create(x_1, y_1, z_1)
    point_2 = adsk.core.Point3D.create(x_2, y_2, z_2)

    texts = sketch.sketchTexts
    input = texts.createInput2(f"{text}", thickness)
    input.setAsMultiLine(
        point_1,
        point_2,
        adsk.core.HorizontalAlignments.LeftHorizontalAlignment,
        adsk.core.VerticalAlignments.TopVerticalAlignment,
        0,
    )
    sketchtext = texts.add(input)
    extrudes = rootComp.features.extrudeFeatures

    extInput = extrudes.createInput(
        sketchtext, adsk.fusion.FeatureOperations.NewBodyFeatureOperation
    )
    distance = adsk.core.ValueInput.createByReal(extrusion_value)
    extInput.setDistanceExtent(False, distance)
    extInput.isSolid = True

    # Create the extrusion
    extrudeFeature = extrudes.add(extInput)

    # Collect entity data for the created feature and bodies
    entity_data = {
        "feature_token": extrudeFeature.entityToken,
        "feature_name": extrudeFeature.name,
        "feature_type": "Extrude",
        "bodies": [],
    }
    for i in range(extrudeFeature.bodies.count):
        body = extrudeFeature.bodies.item(i)
        entity_data["bodies"].append(
            {
                "body_token": body.entityToken,
                "body_name": body.name,
                "body_index": rootComp.bRepBodies.count
                - extrudeFeature.bodies.count
                + i,
            }
        )

    return entity_data


def create_sphere(design, ui, radius, x, y, z, target_face=None):
    """
    Creates a sphere by revolving a circle profile.

    Args:
        target_face: Optional dict with body_token/body_index and face_index to draw on existing surface

    Returns:
        dict: Entity data with feature and body information, or None on failure
    """
    rootComp = design.rootComponent
    component: adsk.fusion.Component = design.rootComponent
    # Create a new sketch on the xy plane.
    sketches = rootComp.sketches

    # Check if we should draw on an existing face
    face = get_face_from_target(design, ui, target_face)
    if face:
        sketch = sketches.add(face)
    else:
        xyPlane = rootComp.xYConstructionPlane
        sketch = sketches.add(xyPlane)
    # Draw a circle.
    circles = sketch.sketchCurves.sketchCircles
    circles.addByCenterRadius(adsk.core.Point3D.create(x, y, z), radius)
    # Draw a line to use as the axis of revolution.
    lines = sketch.sketchCurves.sketchLines
    axisLine = lines.addByTwoPoints(
        adsk.core.Point3D.create(x - radius, y, z),
        adsk.core.Point3D.create(x + radius, y, z),
    )

    # Get the profile defined by half of the circle.
    profile = sketch.profiles.item(0)
    # Create an revolution input for a revolution while specifying the profile and that a new component is to be created
    revolves = component.features.revolveFeatures
    revInput = revolves.createInput(
        profile, axisLine, adsk.fusion.FeatureOperations.NewComponentFeatureOperation
    )
    # Define that the extent is an angle of 2*pi to get a sphere
    angle = adsk.core.ValueInput.createByReal(2 * math.pi)
    revInput.setAngleExtent(False, angle)
    # Create the extrusion.
    revolveFeature = revolves.add(revInput)

    # Collect entity data for the created feature and bodies
    entity_data = {
        "feature_token": revolveFeature.entityToken,
        "feature_name": revolveFeature.name,
        "feature_type": "Revolve",
        "bodies": [],
    }
    for i in range(revolveFeature.bodies.count):
        body = revolveFeature.bodies.item(i)
        entity_data["bodies"].append(
            {
                "body_token": body.entityToken,
                "body_name": body.name,
                "body_index": rootComp.bRepBodies.count
                - revolveFeature.bodies.count
                + i,
            }
        )

    return entity_data


def draw_Box(design, ui, height, width, depth, x, y, z, plane=None, target_face=None):
    """
    Draws Box with given dimensions height, width, depth at position (x,y,z)
    z creates an offset construction plane

    Args:
        target_face: Optional dict with body_token/body_index and face_index to draw on existing surface

    Returns:
        dict: Entity data with feature and body information, or None on failure
    """
    rootComp = design.rootComponent
    sketches = rootComp.sketches
    planes = rootComp.constructionPlanes

    # Check if we should draw on an existing face
    face = get_face_from_target(design, ui, target_face)
    if face:
        sketch = sketches.add(face)
    else:
        # Choose base plane based on parameter
        if plane == "XZ":
            basePlane = rootComp.xZConstructionPlane
        elif plane == "YZ":
            basePlane = rootComp.yZConstructionPlane
        else:
            basePlane = rootComp.xYConstructionPlane

        # Create offset plane at z if z != 0
        if z != 0:
            planeInput = planes.createInput()
            offsetValue = adsk.core.ValueInput.createByReal(z)
            planeInput.setByOffset(basePlane, offsetValue)
            offsetPlane = planes.add(planeInput)
            sketch = sketches.add(offsetPlane)
        else:
            sketch = sketches.add(basePlane)

    lines = sketch.sketchCurves.sketchLines
    # addCenterPointRectangle: (center, corner-relative-to-center)
    lines.addCenterPointRectangle(
        adsk.core.Point3D.create(x, y, 0),
        adsk.core.Point3D.create(x + width / 2, y + height / 2, 0),
    )
    prof = sketch.profiles.item(0)
    extrudes = rootComp.features.extrudeFeatures
    extInput = extrudes.createInput(
        prof, adsk.fusion.FeatureOperations.NewBodyFeatureOperation
    )
    distance = adsk.core.ValueInput.createByReal(depth)
    extInput.setDistanceExtent(False, distance)
    extrudeFeature = extrudes.add(extInput)

    # Collect entity data for the created feature and bodies
    entity_data = {
        "feature_token": extrudeFeature.entityToken,
        "feature_name": extrudeFeature.name,
        "feature_type": "Extrude",
        "bodies": [],
    }
    for i in range(extrudeFeature.bodies.count):
        body = extrudeFeature.bodies.item(i)
        entity_data["bodies"].append(
            {
                "body_token": body.entityToken,
                "body_name": body.name,
                "body_index": rootComp.bRepBodies.count
                - extrudeFeature.bodies.count
                + i,
            }
        )

    return entity_data


def draw_ellipis(
    design,
    ui,
    x_center,
    y_center,
    z_center,
    x_major,
    y_major,
    z_major,
    x_through,
    y_through,
    z_through,
    plane="XY",
):
    """
    Draws an ellipse on the specified plane using three points.
    """
    rootComp = design.rootComponent
    sketches = rootComp.sketches
    if plane == "XZ":
        sketch = sketches.add(rootComp.xZConstructionPlane)
    elif plane == "YZ":
        sketch = sketches.add(rootComp.yZConstructionPlane)
    else:
        sketch = sketches.add(rootComp.xYConstructionPlane)
    # Always define the points and create the ellipse
    # Ensure all arguments are floats (Fusion API is strict)
    centerPoint = adsk.core.Point3D.create(
        float(x_center), float(y_center), float(z_center)
    )
    majorAxisPoint = adsk.core.Point3D.create(
        float(x_major), float(y_major), float(z_major)
    )
    throughPoint = adsk.core.Point3D.create(
        float(x_through), float(y_through), float(z_through)
    )
    sketchEllipse = sketch.sketchCurves.sketchEllipses
    ellipse = sketchEllipse.add(centerPoint, majorAxisPoint, throughPoint)


def draw_2d_rect(design, ui, x_1, y_1, z_1, x_2, y_2, z_2, plane="XY"):
    rootComp = design.rootComponent
    sketches = rootComp.sketches
    planes = rootComp.constructionPlanes

    if plane == "XZ":
        baseplane = rootComp.xZConstructionPlane
        if y_1 and y_2 != 0:
            planeInput = planes.createInput()
            offsetValue = adsk.core.ValueInput.createByReal(y_1)
            planeInput.setByOffset(baseplane, offsetValue)
            offsetPlane = planes.add(planeInput)
            sketch = sketches.add(offsetPlane)
        else:
            sketch = sketches.add(baseplane)
    elif plane == "YZ":
        baseplane = rootComp.yZConstructionPlane
        if x_1 and x_2 != 0:
            planeInput = planes.createInput()
            offsetValue = adsk.core.ValueInput.createByReal(x_1)
            planeInput.setByOffset(baseplane, offsetValue)
            offsetPlane = planes.add(planeInput)
            sketch = sketches.add(offsetPlane)
        else:
            sketch = sketches.add(baseplane)
    else:
        baseplane = rootComp.xYConstructionPlane
        if z_1 and z_2 != 0:
            planeInput = planes.createInput()
            offsetValue = adsk.core.ValueInput.createByReal(z_1)
            planeInput.setByOffset(baseplane, offsetValue)
            offsetPlane = planes.add(planeInput)
            sketch = sketches.add(offsetPlane)
        else:
            sketch = sketches.add(baseplane)

    rectangles = sketch.sketchCurves.sketchLines
    point_1 = adsk.core.Point3D.create(x_1, y_1, z_1)
    points_2 = adsk.core.Point3D.create(x_2, y_2, z_2)
    rectangles.addTwoPointRectangle(point_1, points_2)


def draw_circle(design, ui, radius, x, y, z, plane="XY", target_face=None):
    """
    Draws a circle with given radius at position (x,y,z) on the specified plane
    Plane can be "XY", "XZ", or "YZ"
    For XY plane: circle at (x,y) with z offset
    For XZ plane: circle at (x,z) with y offset
    For YZ plane: circle at (y,z) with x offset

    Args:
        target_face: Optional dict with body_token/body_index and face_index to draw on existing surface
    """
    rootComp = design.rootComponent
    sketches = rootComp.sketches
    planes = rootComp.constructionPlanes

    # Check if we should draw on an existing face
    face = get_face_from_target(design, ui, target_face)
    if face:
        sketch = sketches.add(face)
        # When drawing on a face, use x,y as local coordinates on that face
        centerPoint = adsk.core.Point3D.create(x, y, 0)
    else:
        # Determine which plane and coordinates to use
        if plane == "XZ":
            basePlane = rootComp.xZConstructionPlane
            # For XZ plane: x and z are in-plane, y is the offset
            if y != 0:
                planeInput = planes.createInput()
                offsetValue = adsk.core.ValueInput.createByReal(y)
                planeInput.setByOffset(basePlane, offsetValue)
                offsetPlane = planes.add(planeInput)
                sketch = sketches.add(offsetPlane)
            else:
                sketch = sketches.add(basePlane)
            centerPoint = adsk.core.Point3D.create(x, z, 0)

        elif plane == "YZ":
            basePlane = rootComp.yZConstructionPlane
            # For YZ plane: y and z are in-plane, x is the offset
            if x != 0:
                planeInput = planes.createInput()
                offsetValue = adsk.core.ValueInput.createByReal(x)
                planeInput.setByOffset(basePlane, offsetValue)
                offsetPlane = planes.add(planeInput)
                sketch = sketches.add(offsetPlane)
            else:
                sketch = sketches.add(basePlane)
            centerPoint = adsk.core.Point3D.create(y, z, 0)

        else:  # XY plane (default)
            basePlane = rootComp.xYConstructionPlane
            # For XY plane: x and y are in-plane, z is the offset
            if z != 0:
                planeInput = planes.createInput()
                offsetValue = adsk.core.ValueInput.createByReal(z)
                planeInput.setByOffset(basePlane, offsetValue)
                offsetPlane = planes.add(planeInput)
                sketch = sketches.add(offsetPlane)
            else:
                sketch = sketches.add(basePlane)
            centerPoint = adsk.core.Point3D.create(x, y, 0)

    circles = sketch.sketchCurves.sketchCircles
    circles.addByCenterRadius(centerPoint, radius)


def draw_sphere(design, ui, radius, x, y, z):
    rootComp = design.rootComponent
    sketches = rootComp.sketches
    sketch = sketches.add(rootComp.xYConstructionPlane)


# USELESS


def draw_Witzenmann(design, ui, scaling, z):
    """
    Draws Witzenmannlogo
    can be scaled with scaling factor to make it bigger or smaller
    The z Position can be adjusted with z parameter
    """
    rootComp = design.rootComponent
    sketches = rootComp.sketches
    xyPlane = rootComp.xYConstructionPlane
    sketch = sketches.add(xyPlane)

    points1 = [
        (8.283 * scaling, 10.475 * scaling, z),
        (8.283 * scaling, 6.471 * scaling, z),
        (-0.126 * scaling, 6.471 * scaling, z),
        (8.283 * scaling, 2.691 * scaling, z),
        (8.283 * scaling, -1.235 * scaling, z),
        (-0.496 * scaling, -1.246 * scaling, z),
        (8.283 * scaling, -5.715 * scaling, z),
        (8.283 * scaling, -9.996 * scaling, z),
        (-8.862 * scaling, -1.247 * scaling, z),
        (-8.859 * scaling, 2.69 * scaling, z),
        (-0.639 * scaling, 2.69 * scaling, z),
        (-8.859 * scaling, 6.409 * scaling, z),
        (-8.859 * scaling, 10.459 * scaling, z),
    ]
    for i in range(len(points1) - 1):
        start = adsk.core.Point3D.create(points1[i][0], points1[i][1], points1[i][2])
        end = adsk.core.Point3D.create(
            points1[i + 1][0], points1[i + 1][1], points1[i + 1][2]
        )
        sketch.sketchCurves.sketchLines.addByTwoPoints(
            start, end
        )  # Verbindungslinie zeichnen
    sketch.sketchCurves.sketchLines.addByTwoPoints(
        adsk.core.Point3D.create(points1[-1][0], points1[-1][1], points1[-1][2]),
        adsk.core.Point3D.create(points1[0][0], points1[0][1], points1[0][2]),
    )

    points2 = [
        (-3.391 * scaling, -5.989 * scaling, z),
        (5.062 * scaling, -10.141 * scaling, z),
        (-8.859 * scaling, -10.141 * scaling, z),
        (-8.859 * scaling, -5.989 * scaling, z),
    ]
    for i in range(len(points2) - 1):
        start = adsk.core.Point3D.create(points2[i][0], points2[i][1], points2[i][2])
        end = adsk.core.Point3D.create(
            points2[i + 1][0], points2[i + 1][1], points2[i + 1][2]
        )
        sketch.sketchCurves.sketchLines.addByTwoPoints(start, end)
    sketch.sketchCurves.sketchLines.addByTwoPoints(
        adsk.core.Point3D.create(points2[-1][0], points2[-1][1], points2[-1][2]),
        adsk.core.Point3D.create(points2[0][0], points2[0][1], points2[0][2]),
    )

    extrudes = rootComp.features.extrudeFeatures
    distance = adsk.core.ValueInput.createByReal(2.0 * scaling)
    for i in range(sketch.profiles.count):
        prof = sketch.profiles.item(i)
        extrudeInput = extrudes.createInput(
            prof, adsk.fusion.FeatureOperations.NewBodyFeatureOperation
        )
        extrudeInput.setDistanceExtent(False, distance)
        extrudes.add(extrudeInput)


def move_last_body(design, ui, x, y, z):

    rootComp = design.rootComponent
    features = rootComp.features
    sketches = rootComp.sketches
    moveFeats = features.moveFeatures
    body = rootComp.bRepBodies
    bodies = adsk.core.ObjectCollection.create()

    if body.count > 0:
        latest_body = body.item(body.count - 1)
        bodies.add(latest_body)
    else:
        ui.messageBox("No bodies found.")
        return

    vector = adsk.core.Vector3D.create(x, y, z)
    transform = adsk.core.Matrix3D.create()
    transform.translation = vector
    moveFeatureInput = moveFeats.createInput2(bodies)
    moveFeatureInput.defineAsFreeMove(transform)
    moveFeats.add(moveFeatureInput)


def find_entity_by_token(design, token):
    """
    Helper function to find an entity by its entityToken.

    Args:
        design: The active Fusion design
        token: The entityToken string

    Returns:
        The entity if found, None otherwise
    """
    try:
        entities = design.findEntityByToken(token)
        if entities and len(entities) > 0:
            return entities[0]
        return None
    except:
        return None


def get_face_from_target(design, ui, target_face):
    """
    Get a face to use as a sketch plane from target_face specification.

    Args:
        design: The active Fusion design
        ui: The user interface object
        target_face: Dict with either:
            - body_token and face_index: to identify face by body token
            - body_index and face_index: to identify face by body index

    Returns:
        The face object if found, None otherwise
    """
    if target_face is None:
        return None

    rootComp = design.rootComponent
    face_index = target_face.get("face_index", 0)

    # Try to get body by token first
    body_token = target_face.get("body_token")
    if body_token:
        body = find_entity_by_token(design, body_token)
        if body and body.faces.count > face_index:
            return body.faces.item(face_index)

    # Fall back to body index
    body_index = target_face.get("body_index")
    if body_index is not None:
        bodies = rootComp.bRepBodies
        if bodies.count > body_index:
            body = bodies.item(body_index)
            if body.faces.count > face_index:
                return body.faces.item(face_index)

    return None


def move_body_by_token(design, ui, body_token, x, y, z):
    """
    Move a body identified by its entityToken.

    Args:
        design: The active Fusion design
        ui: The user interface object
        body_token: The entityToken of the body to move
        x, y, z: Translation distances

    Returns:
        dict: Entity data with updated body information, or None on failure
    """
    rootComp = design.rootComponent
    features = rootComp.features
    moveFeats = features.moveFeatures

    # Find the body by token
    body = find_entity_by_token(design, body_token)
    if body is None:
        if ui:
            ui.messageBox(f"Body with token not found")
        return None

    bodies = adsk.core.ObjectCollection.create()
    bodies.add(body)

    vector = adsk.core.Vector3D.create(x, y, z)
    transform = adsk.core.Matrix3D.create()
    transform.translation = vector
    moveFeatureInput = moveFeats.createInput2(bodies)
    moveFeatureInput.defineAsFreeMove(transform)
    moveFeature = moveFeats.add(moveFeatureInput)

    # Return updated entity data
    entity_data = {
        "feature_token": moveFeature.entityToken,
        "feature_name": moveFeature.name,
        "feature_type": "Move",
        "moved_body_token": body.entityToken,
        "moved_body_name": body.name,
    }
    return entity_data


def delete_body_by_token(design, ui, body_token):
    """
    Delete a body identified by its entityToken.

    Args:
        design: The active Fusion design
        ui: The user interface object
        body_token: The entityToken of the body to delete

    Returns:
        dict: Status information, or None on failure
    """
    rootComp = design.rootComponent

    # Find the body by token
    body = find_entity_by_token(design, body_token)
    if body is None:
        if ui:
            ui.messageBox(f"Body with token not found")
        return None

    body_name = body.name
    removeFeats = rootComp.features.removeFeatures
    removeFeats.add(body)

    return {"deleted_body_name": body_name, "deleted_body_token": body_token}


def delete_entity_by_token(design, ui, entity_token):
    """
    Delete an entity identified by its entityToken.

    Args:
        design: The active Fusion design
        ui: The user interface object
        entity_token: The entityToken of the entity to delete

    Returns:
        dict: Status information, or None on failure
    """
    rootComp = design.rootComponent
    entity = find_entity_by_token(design, entity_token)
    if entity is None:
        if ui:
            ui.messageBox("Entity with token not found")
        return None

    entity_name = getattr(entity, "name", "")
    entity_type = getattr(entity, "objectType", "")

    if entity_type == adsk.fusion.BRepBody.classType():
        removeFeats = rootComp.features.removeFeatures
        removeFeats.add(entity)
    else:
        entity.deleteMe()

    return {
        "deleted_entity_name": entity_name,
        "deleted_entity_token": entity_token,
        "deleted_entity_type": entity_type,
    }


def edit_extrude_distance(design, ui, feature_token, new_distance):
    """
    Modify the extrusion distance of an extrude feature.

    Args:
        design: The active Fusion design
        ui: The user interface object
        feature_token: The entityToken of the extrude feature
        new_distance: The new distance value (in cm)

    Returns:
        dict: Updated entity data, or None on failure
    """
    rootComp = design.rootComponent

    # Find the feature by token
    feature = find_entity_by_token(design, feature_token)
    if feature is None:
        if ui:
            ui.messageBox(f"Feature with token not found")
        return None

    # Check if it's an extrude feature
    if not hasattr(feature, "extentOne"):
        if ui:
            ui.messageBox("Feature is not an extrude feature")
        return None

    # Get the extent definition and modify it
    extentDef = feature.extentOne
    if hasattr(extentDef, "distance"):
        extentDef.distance.value = new_distance

    # Return updated entity data
    entity_data = {
        "feature_token": feature.entityToken,
        "feature_name": feature.name,
        "feature_type": "Extrude",
        "new_distance": new_distance,
        "bodies": [],
    }
    for i in range(feature.bodies.count):
        body = feature.bodies.item(i)
        entity_data["bodies"].append(
            {"body_token": body.entityToken, "body_name": body.name}
        )

    return entity_data


def get_body_info_by_token(design, ui, body_token):
    """
    Get detailed information about a body by its entityToken.

    Args:
        design: The active Fusion design
        ui: The user interface object
        body_token: The entityToken of the body

    Returns:
        dict: Body information including bounding box, volume, etc.
    """
    # Find the body by token
    body = find_entity_by_token(design, body_token)
    if body is None:
        if ui:
            ui.messageBox(f"Body with token not found")
        return None

    # Get bounding box
    bbox = body.boundingBox
    min_point = bbox.minPoint
    max_point = bbox.maxPoint

    # Calculate volume (in cubic cm)
    volume = 0
    if body.isSolid:
        volume = body.volume

    # Get face and edge counts
    face_count = body.faces.count
    edge_count = body.edges.count

    entity_data = {
        "body_token": body.entityToken,
        "body_name": body.name,
        "is_solid": body.isSolid,
        "is_visible": body.isVisible,
        "volume": volume,
        "face_count": face_count,
        "edge_count": edge_count,
        "bounding_box": {
            "min": {"x": min_point.x, "y": min_point.y, "z": min_point.z},
            "max": {"x": max_point.x, "y": max_point.y, "z": max_point.z},
        },
    }

    return entity_data


def get_feature_info_by_token(design, ui, feature_token):
    """
    Get detailed information about a feature by its entityToken.

    Args:
        design: The active Fusion design
        ui: The user interface object
        feature_token: The entityToken of the feature

    Returns:
        dict: Feature information
    """
    # Find the feature by token
    feature = find_entity_by_token(design, feature_token)
    if feature is None:
        if ui:
            ui.messageBox(f"Feature with token not found")
        return None

    entity_data = {
        "feature_token": feature.entityToken,
        "feature_name": feature.name,
        "is_suppressed": (
            feature.isSuppressed if hasattr(feature, "isSuppressed") else False
        ),
        "bodies": [],
    }

    # Get associated bodies if available
    if hasattr(feature, "bodies"):
        for i in range(feature.bodies.count):
            body = feature.bodies.item(i)
            entity_data["bodies"].append(
                {"body_token": body.entityToken, "body_name": body.name}
            )

    # Get extent info for extrude features
    if hasattr(feature, "extentOne"):
        extentDef = feature.extentOne
        if hasattr(extentDef, "distance"):
            entity_data["distance"] = extentDef.distance.value

    return entity_data


def set_body_visibility_by_token(design, ui, body_token, is_visible):
    """
    Set the visibility of a body by its entityToken.

    Args:
        design: The active Fusion design
        ui: The user interface object
        body_token: The entityToken of the body
        is_visible: Boolean for visibility state

    Returns:
        dict: Status information
    """
    # Find the body by token
    body = find_entity_by_token(design, body_token)
    if body is None:
        if ui:
            ui.messageBox(f"Body with token not found")
        return None

    body.isVisible = is_visible

    return {
        "body_token": body.entityToken,
        "body_name": body.name,
        "is_visible": body.isVisible,
    }


def offsetplane(design, ui, offset, plane="XY"):
    """,
    Creates a new offset sketch which can be selected
    """
    rootComp = design.rootComponent
    sketches = rootComp.sketches
    offset = adsk.core.ValueInput.createByReal(offset)
    ctorPlanes = rootComp.constructionPlanes
    ctorPlaneInput1 = ctorPlanes.createInput()

    if plane == "XY":
        ctorPlaneInput1.setByOffset(rootComp.xYConstructionPlane, offset)
    elif plane == "XZ":
        ctorPlaneInput1.setByOffset(rootComp.xZConstructionPlane, offset)
    elif plane == "YZ":
        ctorPlaneInput1.setByOffset(rootComp.yZConstructionPlane, offset)
    ctorPlanes.add(ctorPlaneInput1)


def create_thread(design, ui, inside, sizes):
    """

    params:
    inside: boolean information if the face is inside or outside
    lengt: length of the thread
    sizes : index of the size in the allsizes list
    """
    rootComp = design.rootComponent
    sketches = rootComp.sketches
    threadFeatures = rootComp.features.threadFeatures

    ui.messageBox("Select a face for threading.")
    face = ui.selectEntity("Select a face for threading", "Faces").entity
    faces = adsk.core.ObjectCollection.create()
    faces.add(face)
    # Get the thread infos

    threadDataQuery = threadFeatures.threadDataQuery
    threadTypes = threadDataQuery.allThreadTypes
    threadType = threadTypes[0]

    allsizes = threadDataQuery.allSizes(threadType)

    # allsizes :
    #'1/4', '5/16', '3/8', '7/16', '1/2', '5/8', '3/4', '7/8', '1', '1 1/8', '1 1/4',
    # '1 3/8', '1 1/2', '1 3/4', '2', '2 1/4', '2 1/2', '2 3/4', '3', '3 1/2', '4', '4 1/2', '5')
    #
    threadSize = allsizes[sizes]

    allDesignations = threadDataQuery.allDesignations(threadType, threadSize)
    threadDesignation = allDesignations[0]

    allClasses = threadDataQuery.allClasses(False, threadType, threadDesignation)
    threadClass = allClasses[0]

    # create the threadInfo according to the query result
    threadInfo = threadFeatures.createThreadInfo(
        inside, threadType, threadDesignation, threadClass
    )

    # get the face the thread will be applied to

    threadInput = threadFeatures.createInput(faces, threadInfo)
    threadInput.isFullLength = True

    # create the final thread
    thread = threadFeatures.add(threadInput)


def _coerce_point(point):
    if isinstance(point, (list, tuple)):
        if len(point) == 2:
            return float(point[0]), float(point[1]), 0.0
        if len(point) == 3:
            return float(point[0]), float(point[1]), float(point[2])
    if isinstance(point, str):
        parts = [p.strip() for p in point.split(",") if p.strip() != ""]
        if len(parts) == 2:
            return float(parts[0]), float(parts[1]), 0.0
        if len(parts) == 3:
            return float(parts[0]), float(parts[1]), float(parts[2])
    raise ValueError("point must be a 2D/3D sequence or 'x,y,z' string")


def spline(design, ui, points, plane="XY"):
    """
    Draws a spline through the given points on the specified plane
    Plane can be "XY", "XZ", or "YZ"
    """
    rootComp = design.rootComponent
    sketches = rootComp.sketches
    if plane == "XY":
        sketch = sketches.add(rootComp.xYConstructionPlane)
    elif plane == "XZ":
        sketch = sketches.add(rootComp.xZConstructionPlane)
    elif plane == "YZ":
        sketch = sketches.add(rootComp.yZConstructionPlane)

    splinePoints = adsk.core.ObjectCollection.create()
    for point in points:
        x, y, z = _coerce_point(point)
        splinePoints.add(adsk.core.Point3D.create(x, y, z))

    sketch.sketchCurves.sketchFittedSplines.add(splinePoints)


def arc(design, ui, point1, point2, points3, plane="XY", connect=False):
    """
    This creates arc between two points on the specified plane
    """
    rootComp = design.rootComponent  # Holen der Rotkomponente
    sketches = rootComp.sketches
    xyPlane = rootComp.xYConstructionPlane
    if plane == "XZ":
        sketch = sketches.add(rootComp.xZConstructionPlane)
    elif plane == "YZ":
        sketch = sketches.add(rootComp.yZConstructionPlane)
    else:
        xyPlane = rootComp.xYConstructionPlane

        sketch = sketches.add(xyPlane)
    start = adsk.core.Point3D.create(point1[0], point1[1], point1[2])
    alongpoint = adsk.core.Point3D.create(point2[0], point2[1], point2[2])
    endpoint = adsk.core.Point3D.create(points3[0], points3[1], points3[2])
    arcs = sketch.sketchCurves.sketchArcs
    arc = arcs.addByThreePoints(start, alongpoint, endpoint)
    if connect:
        startconnect = adsk.core.Point3D.create(start.x, start.y, start.z)
        endconnect = adsk.core.Point3D.create(endpoint.x, endpoint.y, endpoint.z)
        lines = sketch.sketchCurves.sketchLines
        lines.addByTwoPoints(startconnect, endconnect)
        connect = False
    else:
        lines = sketch.sketchCurves.sketchLines


def draw_lines(design, ui, points, Plane="XY"):
    """
    User input: points = [(x1,y1), (x2,y2), ...]
    Plane: "XY", "XZ", "YZ"
    Draws lines between the given points on the specified plane
    Connects the last point to the first point to close the shape
    """
    rootComp = design.rootComponent  # Holen der Rotkomponente
    sketches = rootComp.sketches
    if Plane == "XY":
        xyPlane = rootComp.xYConstructionPlane
        sketch = sketches.add(xyPlane)
    elif Plane == "XZ":
        xZPlane = rootComp.xZConstructionPlane
        sketch = sketches.add(xZPlane)
    elif Plane == "YZ":
        yZPlane = rootComp.yZConstructionPlane
        sketch = sketches.add(yZPlane)
    for i in range(len(points) - 1):
        start = adsk.core.Point3D.create(points[i][0], points[i][1], 0)
        end = adsk.core.Point3D.create(points[i + 1][0], points[i + 1][1], 0)
        sketch.sketchCurves.sketchLines.addByTwoPoints(start, end)
    sketch.sketchCurves.sketchLines.addByTwoPoints(
        adsk.core.Point3D.create(points[-1][0], points[-1][1], 0),
        adsk.core.Point3D.create(points[0][0], points[0][1], 0),  #
    )  # Connects the first and last point


def draw_one_line(design, ui, x1, y1, z1, x2, y2, z2, plane="XY"):
    """
    Draws a single line between two points (x1, y1, z1) and (x2, y2, z2) on the specified plane
    Plane can be "XY", "XZ", or "YZ"
    This function does not add a new sketch it is designed to be used after arc
    This is how we can make half circles and extrude them

    """
    rootComp = design.rootComponent
    sketches = rootComp.sketches
    sketch = sketches.item(sketches.count - 1)

    start = adsk.core.Point3D.create(x1, y1, 0)
    end = adsk.core.Point3D.create(x2, y2, 0)
    sketch.sketchCurves.sketchLines.addByTwoPoints(start, end)


def loft(design, ui, sketchcount):
    """
    Creates a loft between the last 'sketchcount' sketches

    Returns:
        dict: Entity data with feature and body information, or None on failure
    """
    rootComp = design.rootComponent
    sketches = rootComp.sketches
    loftFeatures = rootComp.features.loftFeatures

    loftInput = loftFeatures.createInput(
        adsk.fusion.FeatureOperations.NewBodyFeatureOperation
    )
    loftSectionsObj = loftInput.loftSections

    # Add profiles from the last 'sketchcount' sketches
    for i in range(sketchcount):
        sketch = sketches.item(sketches.count - 1 - i)
        profile = sketch.profiles.item(0)
        loftSectionsObj.add(profile)

    loftInput.isSolid = True
    loftInput.isClosed = False
    loftInput.isTangentEdgesMerged = True

    # Create loft feature
    loftFeature = loftFeatures.add(loftInput)

    # Collect entity data for the created feature and bodies
    entity_data = {
        "feature_token": loftFeature.entityToken,
        "feature_name": loftFeature.name,
        "feature_type": "Loft",
        "bodies": [],
    }
    for i in range(loftFeature.bodies.count):
        body = loftFeature.bodies.item(i)
        entity_data["bodies"].append(
            {
                "body_token": body.entityToken,
                "body_name": body.name,
                "body_index": rootComp.bRepBodies.count - loftFeature.bodies.count + i,
            }
        )

    return entity_data


def boolean_operation(design, ui, op):
    """
    This function performs boolean operations (cut, intersect, join)
    It is important to draw the target body first, then the tool body

    """
    app = adsk.core.Application.get()
    product = app.activeProduct
    design = adsk.fusion.Design.cast(product)
    ui = app.userInterface

    # Get the root component of the active design.
    rootComp = design.rootComponent
    features = rootComp.features
    bodies = rootComp.bRepBodies

    targetBody = bodies.item(0)  # target body has to be the first drawn body
    toolBody = bodies.item(1)  # tool body has to be the second drawn body

    combineFeatures = rootComp.features.combineFeatures
    tools = adsk.core.ObjectCollection.create()
    tools.add(toolBody)
    input: adsk.fusion.CombineFeatureInput = combineFeatures.createInput(
        targetBody, tools
    )
    input.isNewComponent = False
    input.isKeepToolBodies = False
    if op == "cut":
        input.operation = adsk.fusion.FeatureOperations.CutFeatureOperation
    elif op == "intersect":
        input.operation = adsk.fusion.FeatureOperations.IntersectFeatureOperation
    elif op == "join":
        input.operation = adsk.fusion.FeatureOperations.JoinFeatureOperation

    combineFeature = combineFeatures.add(input)


def sweep(design, ui):
    """
    Creates a sweep feature using the last two sketches.

    Returns:
        dict: Entity data with feature and body information, or None on failure
    """
    rootComp = design.rootComponent
    sketches = rootComp.sketches
    sweeps = rootComp.features.sweepFeatures

    profsketch = None
    for i in range(sketches.count - 1, -1, -1):
        sketch = sketches.item(i)
        if sketch.profiles.count > 0:
            profsketch = sketch
            break
    if profsketch is None:
        if ui:
            ui.messageBox("Failed sweep:\nNo sketch with a profile found")
        return None
    prof = profsketch.profiles.item(0)

    pathsketch = None
    for i in range(sketches.count - 1, -1, -1):
        sketch = sketches.item(i)
        if sketch == profsketch:
            continue
        if sketch.sketchCurves.count > 0:
            pathsketch = sketch
            break
    if pathsketch is None:
        if profsketch.sketchCurves.count > 0:
            pathsketch = profsketch
        else:
            if ui:
                ui.messageBox("Failed sweep:\nNo sketch with a path found")
            return None
    # collect all sketch curves in an ObjectCollection
    pathCurves = adsk.core.ObjectCollection.create()
    for i in range(pathsketch.sketchCurves.count):
        pathCurves.add(pathsketch.sketchCurves.item(i))
    if pathCurves.count == 0:
        if ui:
            ui.messageBox("Failed sweep:\nPath sketch has no curves")
        return None

    path = adsk.fusion.Path.create(pathCurves, 0)  # connec
    sweepInput = sweeps.createInput(
        prof, path, adsk.fusion.FeatureOperations.NewBodyFeatureOperation
    )
    sweepFeature = sweeps.add(sweepInput)

    # Collect entity data for the created feature and bodies
    entity_data = {
        "feature_token": sweepFeature.entityToken,
        "feature_name": sweepFeature.name,
        "feature_type": "Sweep",
        "bodies": [],
    }
    for i in range(sweepFeature.bodies.count):
        body = sweepFeature.bodies.item(i)
        entity_data["bodies"].append(
            {
                "body_token": body.entityToken,
                "body_name": body.name,
                "body_index": rootComp.bRepBodies.count - sweepFeature.bodies.count + i,
            }
        )

    return entity_data


def extrude_last_sketch(design, ui, value, taperangle):
    """
    Just extrudes the last sketch by the given value

    Returns:
        dict: Entity data with feature and body information, or None on failure
    """
    rootComp = design.rootComponent
    sketches = rootComp.sketches
    sketch = sketches.item(sketches.count - 1)  # Letzter Sketch
    prof = sketch.profiles.item(0)  # Erstes Profil im Sketch
    extrudes = rootComp.features.extrudeFeatures
    extrudeInput = extrudes.createInput(
        prof, adsk.fusion.FeatureOperations.NewBodyFeatureOperation
    )
    distance = adsk.core.ValueInput.createByReal(value)

    if taperangle != 0:
        taperValue = adsk.core.ValueInput.createByString(f"{taperangle} deg")

        extent_distance = adsk.fusion.DistanceExtentDefinition.create(distance)
        extrudeInput.setOneSideExtent(
            extent_distance,
            adsk.fusion.ExtentDirections.PositiveExtentDirection,
            taperValue,
        )
    else:
        extrudeInput.setDistanceExtent(False, distance)

    extrudeFeature = extrudes.add(extrudeInput)

    # Collect entity data for the created feature and bodies
    entity_data = {
        "feature_token": extrudeFeature.entityToken,
        "feature_name": extrudeFeature.name,
        "feature_type": "Extrude",
        "bodies": [],
    }
    for i in range(extrudeFeature.bodies.count):
        body = extrudeFeature.bodies.item(i)
        entity_data["bodies"].append(
            {
                "body_token": body.entityToken,
                "body_name": body.name,
                "body_index": rootComp.bRepBodies.count
                - extrudeFeature.bodies.count
                + i,
            }
        )

    return entity_data


def shell_existing_body(design, ui, thickness=0.5, faceindex=0):
    """
    Shells the body on a specified face index with given thickness
    """
    rootComp = design.rootComponent
    features = rootComp.features
    body = rootComp.bRepBodies.item(0)

    entities = adsk.core.ObjectCollection.create()
    entities.add(body.faces.item(faceindex))

    shellFeats = features.shellFeatures
    isTangentChain = False
    shellInput = shellFeats.createInput(entities, isTangentChain)

    thicknessVal = adsk.core.ValueInput.createByReal(thickness)
    shellInput.insideThickness = thicknessVal

    shellInput.shellType = adsk.fusion.ShellTypes.SharpOffsetShellType

    # Ausführen
    shellFeats.add(shellInput)


def fillet_edges(design, ui, radius=0.3):
    rootComp = design.rootComponent

    bodies = rootComp.bRepBodies

    edgeCollection = adsk.core.ObjectCollection.create()
    for body_idx in range(bodies.count):
        body = bodies.item(body_idx)
        for edge_idx in range(body.edges.count):
            edge = body.edges.item(edge_idx)
            edgeCollection.add(edge)

    fillets = rootComp.features.filletFeatures
    radiusInput = adsk.core.ValueInput.createByReal(radius)
    filletInput = fillets.createInput()
    filletInput.isRollingBallCorner = True
    edgeSetInput = filletInput.edgeSetInputs.addConstantRadiusEdgeSet(
        edgeCollection, radiusInput, True
    )
    edgeSetInput.continuity = (
        adsk.fusion.SurfaceContinuityTypes.TangentSurfaceContinuityType
    )
    fillets.add(filletInput)


def revolve_profile(design, ui, angle=360):
    """
    This function revolves already existing sketch with drawn lines from the function draw_lines
    around the given axisLine by the specified angle (default is 360 degrees).
    """
    rootComp = design.rootComponent
    ui.messageBox("Select a profile to revolve.")
    profile = ui.selectEntity("Select a profile to revolve.", "Profiles").entity
    ui.messageBox("Select sketch line for axis.")
    axis = ui.selectEntity("Select sketch line for axis.", "SketchLines").entity
    operation = adsk.fusion.FeatureOperations.NewComponentFeatureOperation
    revolveFeatures = rootComp.features.revolveFeatures
    input = revolveFeatures.createInput(profile, axis, operation)
    input.setAngleExtent(
        False, adsk.core.ValueInput.createByString(str(angle) + " deg")
    )
    revolveFeature = revolveFeatures.add(input)


def rect_pattern(
    design,
    ui,
    axis_one,
    axis_two,
    quantity_one,
    quantity_two,
    distance_one,
    distance_two,
    plane="XY",
):
    """
    Creates a rectangular pattern of the last body along the specified axis and plane
    There are two quantity parameters for two directions
    There are also two distance parameters for the spacing in two directions
    params:
    axis: "X", "Y", or "Z" axis for the pattern direction
    quantity_one: Number of instances in the first direction
    quantity_two: Number of instances in the second direction
    distance_one: Spacing between instances in the first direction
    distance_two: Spacing between instances in the second direction
    plane: Construction plane for the pattern ("XY", "XZ", or "YZ")
    """
    rootComp = design.rootComponent
    sketches = rootComp.sketches
    rectFeats = rootComp.features.rectangularPatternFeatures

    quantity_one = adsk.core.ValueInput.createByString(f"{quantity_one}")
    quantity_two = adsk.core.ValueInput.createByString(f"{quantity_two}")
    distance_one = adsk.core.ValueInput.createByString(f"{distance_one}")
    distance_two = adsk.core.ValueInput.createByString(f"{distance_two}")

    bodies = rootComp.bRepBodies
    if bodies.count > 0:
        latest_body = bodies.item(bodies.count - 1)
    else:
        ui.messageBox("No bodies found.")
    inputEntites = adsk.core.ObjectCollection.create()
    inputEntites.add(latest_body)
    baseaxis_one = None
    if axis_one == "Y":
        baseaxis_one = rootComp.yConstructionAxis
    elif axis_one == "X":
        baseaxis_one = rootComp.xConstructionAxis
    elif axis_one == "Z":
        baseaxis_one = rootComp.zConstructionAxis

    baseaxis_two = None
    if axis_two == "Y":
        baseaxis_two = rootComp.yConstructionAxis
    elif axis_two == "X":
        baseaxis_two = rootComp.xConstructionAxis
    elif axis_two == "Z":
        baseaxis_two = rootComp.zConstructionAxis

    rectangularPatternInput = rectFeats.createInput(
        inputEntites,
        baseaxis_one,
        quantity_one,
        distance_one,
        adsk.fusion.PatternDistanceType.SpacingPatternDistanceType,
    )
    # second direction
    rectangularPatternInput.setDirectionTwo(baseaxis_two, quantity_two, distance_two)
    rectangularFeature = rectFeats.add(rectangularPatternInput)


def circular_pattern(design, ui, quantity, axis, plane):
    rootComp = design.rootComponent
    sketches = rootComp.sketches
    circularFeats = rootComp.features.circularPatternFeatures
    bodies = rootComp.bRepBodies

    if bodies.count > 0:
        latest_body = bodies.item(bodies.count - 1)
    else:
        ui.messageBox("No bodies found.")
    inputEntites = adsk.core.ObjectCollection.create()
    inputEntites.add(latest_body)
    if plane == "XY":
        sketch = sketches.add(rootComp.xYConstructionPlane)
    elif plane == "XZ":
        sketch = sketches.add(rootComp.xZConstructionPlane)
    elif plane == "YZ":
        sketch = sketches.add(rootComp.yZConstructionPlane)

    if axis == "Y":
        yAxis = rootComp.yConstructionAxis
        circularFeatInput = circularFeats.createInput(inputEntites, yAxis)
    elif axis == "X":
        xAxis = rootComp.xConstructionAxis
        circularFeatInput = circularFeats.createInput(inputEntites, xAxis)
    elif axis == "Z":
        zAxis = rootComp.zConstructionAxis
        circularFeatInput = circularFeats.createInput(inputEntites, zAxis)

    circularFeatInput.quantity = adsk.core.ValueInput.createByReal((quantity))
    circularFeatInput.totalAngle = adsk.core.ValueInput.createByString("360 deg")
    circularFeatInput.isSymmetric = False
    circularFeats.add(circularFeatInput)


def undo(design, ui):
    app = adsk.core.Application.get()
    ui = app.userInterface

    cmd = ui.commandDefinitions.itemById("UndoCommand")
    cmd.execute()


def delete(design, ui):
    """
    Remove every body and sketch from the design and clear timeline history.
    """
    rootComp = design.rootComponent

    timeline = getattr(design, "timeline", None)
    if timeline:
        for i in range(timeline.count - 1, -1, -1):
            item = timeline.item(i)
            if item:
                entity = item.entity
                if entity and entity.isValid:
                    entity.deleteMe()


def export_as_STEP(design, ui, Name):

    exportMgr = design.exportManager

    directory_name = "Fusion_Exports"
    FilePath = os.path.join(os.path.join(os.environ["USERPROFILE"]), "Desktop")
    Export_dir_path = os.path.join(FilePath, directory_name, Name)
    os.makedirs(Export_dir_path, exist_ok=True)

    stepOptions = exportMgr.createSTEPExportOptions(
        Export_dir_path + f"/{Name}.step"
    )  # Save as Fusion.step in the export directory
    # stepOptions = exportMgr.createSTEPExportOptions(Export_dir_path)

    res = exportMgr.execute(stepOptions)
    if res:
        ui.messageBox(f"Exported STEP to: {Export_dir_path}")
    else:
        ui.messageBox("STEP export failed")


def capture_screenshot(design, ui, name, width, height, directory=None):
    """
    Capture a screenshot of the active viewport.

    Returns:
        dict: Entity data with image path and dimensions, or None on failure
    """
    app = adsk.core.Application.get()
    viewport = app.activeViewport
    if not viewport:
        raise RuntimeError("No active viewport available")

    file_name = name if name.lower().endswith(".png") else f"{name}.png"
    if directory:
        base_dir = directory
    else:
        directory_name = "Fusion_Screenshots"
        desktop_path = os.path.join(os.path.join(os.environ["USERPROFILE"]), "Desktop")
        base_dir = os.path.join(desktop_path, directory_name)

    os.makedirs(base_dir, exist_ok=True)
    file_path = os.path.join(base_dir, file_name)

    if not viewport.saveAsImageFile(file_path, int(width), int(height)):
        raise RuntimeError("Viewport saveAsImageFile returned False")

    return {"image_path": file_path, "width": int(width), "height": int(height)}


def cut_extrude(design, ui, depth):
    rootComp = design.rootComponent
    sketches = rootComp.sketches
    sketch = sketches.item(sketches.count - 1)  # Letzter Sketch
    prof = sketch.profiles.item(0)  # Erstes Profil im Sketch
    extrudes = rootComp.features.extrudeFeatures
    extrudeInput = extrudes.createInput(
        prof, adsk.fusion.FeatureOperations.CutFeatureOperation
    )
    distance = adsk.core.ValueInput.createByReal(depth)
    extrudeInput.setDistanceExtent(False, distance)
    extrudes.add(extrudeInput)


def extrude_thin(design, ui, thickness, distance):
    """
    Creates a thin-walled extrusion from the last sketch.

    Returns:
        dict: Entity data with feature and body information, or None on failure
    """
    rootComp = design.rootComponent
    sketches = rootComp.sketches

    # ui.messageBox('Select a face for the extrusion.')
    # selectedFace = ui.selectEntity('Select a face for the extrusion.', 'Profiles').entity
    selectedFace = sketches.item(sketches.count - 1).profiles.item(0)
    exts = rootComp.features.extrudeFeatures
    extInput = exts.createInput(
        selectedFace, adsk.fusion.FeatureOperations.NewBodyFeatureOperation
    )
    extInput.setThinExtrude(
        adsk.fusion.ThinExtrudeWallLocation.Center,
        adsk.core.ValueInput.createByReal(thickness),
    )

    distanceExtent = adsk.fusion.DistanceExtentDefinition.create(
        adsk.core.ValueInput.createByReal(distance)
    )
    extInput.setOneSideExtent(
        distanceExtent, adsk.fusion.ExtentDirections.PositiveExtentDirection
    )

    extrudeFeature = exts.add(extInput)

    # Collect entity data for the created feature and bodies
    entity_data = {
        "feature_token": extrudeFeature.entityToken,
        "feature_name": extrudeFeature.name,
        "feature_type": "ExtrudeThin",
        "bodies": [],
    }
    for i in range(extrudeFeature.bodies.count):
        body = extrudeFeature.bodies.item(i)
        entity_data["bodies"].append(
            {
                "body_token": body.entityToken,
                "body_name": body.name,
                "body_index": rootComp.bRepBodies.count
                - extrudeFeature.bodies.count
                + i,
            }
        )

    return entity_data


def draw_cylinder(design, ui, radius, height, x, y, z, plane="XY", target_face=None):
    """
    Draws a cylinder with given radius and height at position (x,y,z)

    Args:
        target_face: Optional dict with body_token/body_index and face_index to draw on existing surface

    Returns:
        dict: Entity data with feature and body information, or None on failure
    """
    rootComp = design.rootComponent
    sketches = rootComp.sketches

    # Check if we should draw on an existing face
    face = get_face_from_target(design, ui, target_face)
    if face:
        sketch = sketches.add(face)
    else:
        xyPlane = rootComp.xYConstructionPlane
        if plane == "XZ":
            sketch = sketches.add(rootComp.xZConstructionPlane)
        elif plane == "YZ":
            sketch = sketches.add(rootComp.yZConstructionPlane)
        else:
            sketch = sketches.add(xyPlane)

    center = adsk.core.Point3D.create(x, y, z)
    sketch.sketchCurves.sketchCircles.addByCenterRadius(center, radius)

    prof = sketch.profiles.item(0)
    extrudes = rootComp.features.extrudeFeatures
    extInput = extrudes.createInput(
        prof, adsk.fusion.FeatureOperations.NewBodyFeatureOperation
    )
    distance = adsk.core.ValueInput.createByReal(height)
    extInput.setDistanceExtent(False, distance)
    extrudeFeature = extrudes.add(extInput)

    # Collect entity data for the created feature and bodies
    entity_data = {
        "feature_token": extrudeFeature.entityToken,
        "feature_name": extrudeFeature.name,
        "feature_type": "Extrude",
        "bodies": [],
    }
    for i in range(extrudeFeature.bodies.count):
        body = extrudeFeature.bodies.item(i)
        entity_data["bodies"].append(
            {
                "body_token": body.entityToken,
                "body_name": body.name,
                "body_index": rootComp.bRepBodies.count
                - extrudeFeature.bodies.count
                + i,
            }
        )

    return entity_data


def export_as_STL(design, ui, Name):
    """
    No idea whats happening here
    Copied straight up from API examples
    """

    rootComp = design.rootComponent

    exportMgr = design.exportManager

    stlRootOptions = exportMgr.createSTLExportOptions(rootComp)

    directory_name = "Fusion_Exports"
    FilePath = os.path.join(os.path.join(os.environ["USERPROFILE"]), "Desktop")
    Export_dir_path = os.path.join(FilePath, directory_name, Name)
    os.makedirs(Export_dir_path, exist_ok=True)

    printUtils = stlRootOptions.availablePrintUtilities

    # export the root component to the print utility, instead of a specified file
    for printUtil in printUtils:
        stlRootOptions.sendToPrintUtility = True
        stlRootOptions.printUtility = printUtil

        exportMgr.execute(stlRootOptions)

    # export the occurrence one by one in the root component to a specified file
    allOccu = rootComp.allOccurrences
    for occ in allOccu:
        Name = Export_dir_path + "/" + occ.component.name

        # create stl exportOptions
        stlExportOptions = exportMgr.createSTLExportOptions(occ, Name)
        stlExportOptions.sendToPrintUtility = False

        exportMgr.execute(stlExportOptions)

    # export the body one by one in the design to a specified file
    allBodies = rootComp.bRepBodies
    for body in allBodies:
        Name = Export_dir_path + "/" + body.parentComponent.name + "-" + body.name

        # create stl exportOptions
        stlExportOptions = exportMgr.createSTLExportOptions(body, Name)
        stlExportOptions.sendToPrintUtility = False

        exportMgr.execute(stlExportOptions)

    ui.messageBox(f"Exported STL to: {Export_dir_path}")


def get_model_parameters(design):
    model_params = []
    user_params = design.userParameters
    for param in design.allParameters:
        if all(user_params.item(i) != param for i in range(user_params.count)):
            try:
                wert = str(param.value)
            except Exception:
                wert = ""
            model_params.append(
                {
                    "Name": str(param.name),
                    "Wert": wert,
                    "Unit": str(param.unit),
                    "Expression": str(param.expression) if param.expression else "",
                }
            )
    return model_params


def set_parameter(design, ui, name, value):
    param = design.allParameters.itemByName(name)
    param.expression = value


def _normalize_constraint_type(constraint_type):
    if constraint_type is None:
        return ""
    return str(constraint_type).strip().lower().replace("-", "_").replace(" ", "_")


def _select_entity(ui, prompt, selection_filter):
    selection = ui.selectEntity(prompt, selection_filter)
    if selection is None or selection.entity is None:
        raise ValueError("Selection canceled or invalid.")
    return selection.entity


def _get_sketch_from_entity(entity):
    if hasattr(entity, "parentSketch"):
        return entity.parentSketch
    if hasattr(entity, "sketch"):
        return entity.sketch
    return None


_CONSTRAINT_SPECS = {
    "coincident": {
        "method": "addCoincident",
        "filters": ["SketchEntities", "SketchEntities"],
        "prompts": [
            "Select the first sketch entity for coincident.",
            "Select the second sketch entity for coincident.",
        ],
    },
    "parallel": {
        "method": "addParallel",
        "filters": ["SketchLines", "SketchLines"],
        "prompts": [
            "Select the first sketch line for parallel.",
            "Select the second sketch line for parallel.",
        ],
    },
    "perpendicular": {
        "method": "addPerpendicular",
        "filters": ["SketchLines", "SketchLines"],
        "prompts": [
            "Select the first sketch line for perpendicular.",
            "Select the second sketch line for perpendicular.",
        ],
    },
    "horizontal": {
        "method": "addHorizontal",
        "filters": ["SketchLines"],
        "prompts": ["Select a sketch line for horizontal."],
    },
    "vertical": {
        "method": "addVertical",
        "filters": ["SketchLines"],
        "prompts": ["Select a sketch line for vertical."],
    },
    "tangent": {
        "method": "addTangent",
        "filters": ["SketchCurves", "SketchCurves"],
        "prompts": [
            "Select the first sketch curve for tangent.",
            "Select the second sketch curve for tangent.",
        ],
    },
    "equal": {
        "method": "addEqual",
        "filters": ["SketchEntities", "SketchEntities"],
        "prompts": [
            "Select the first sketch entity for equal.",
            "Select the second sketch entity for equal.",
        ],
    },
    "concentric": {
        "method": "addConcentric",
        "filters": ["SketchCurves", "SketchCurves"],
        "prompts": [
            "Select the first sketch curve for concentric.",
            "Select the second sketch curve for concentric.",
        ],
    },
    "collinear": {
        "method": "addCollinear",
        "filters": ["SketchLines", "SketchLines"],
        "prompts": [
            "Select the first sketch line for collinear.",
            "Select the second sketch line for collinear.",
        ],
    },
    "midpoint": {
        "method": "addMidPoint",
        "filters": ["SketchPoints", "SketchLines"],
        "prompts": [
            "Select the sketch point for midpoint.",
            "Select the sketch line for midpoint.",
        ],
    },
    "symmetry": {
        "method": "addSymmetry",
        "filters": ["SketchPoints", "SketchPoints", "SketchLines"],
        "prompts": [
            "Select the first sketch point for symmetry.",
            "Select the second sketch point for symmetry.",
            "Select the symmetry line.",
        ],
    },
    "fix": {
        "method": "addFixed",
        "filters": ["SketchEntities"],
        "prompts": ["Select the sketch entity to fix."],
    },
}


def add_constraint(design, ui, constraint_type):
    """
    Add a sketch constraint by type. The user will be prompted to select entities.
    Returns constraint metadata if available.
    """
    normalized = _normalize_constraint_type(constraint_type)
    spec = _CONSTRAINT_SPECS.get(normalized)
    if spec is None:
        supported = ", ".join(sorted(_CONSTRAINT_SPECS.keys()))
        raise ValueError(
            f"Unsupported constraint type '{constraint_type}'. Supported: {supported}"
        )

    entities = []
    for prompt, selection_filter in zip(spec["prompts"], spec["filters"]):
        entities.append(_select_entity(ui, prompt, selection_filter))

    sketch = _get_sketch_from_entity(entities[0])
    if sketch is None:
        raise ValueError("Selected entity is not a sketch entity.")

    constraints = sketch.sketchConstraints
    method = getattr(constraints, spec["method"], None)
    if method is None:
        raise ValueError(
            f"Constraint '{constraint_type}' is not supported by this Fusion API version."
        )

    constraint = method(*entities)
    entity_data = {"constraint_type": normalized}
    if constraint is not None:
        if hasattr(constraint, "entityToken"):
            entity_data["constraint_token"] = constraint.entityToken
        if hasattr(constraint, "name"):
            entity_data["constraint_name"] = constraint.name
        if hasattr(constraint, "isSuppressed"):
            entity_data["is_suppressed"] = constraint.isSuppressed
    return entity_data


def update_dimension(design, ui, value):
    """
    Update a sketch dimension value. The user will be prompted to select a dimension.
    """
    dimension = _select_entity(
        ui, "Select a sketch dimension to update.", "SketchDimensions"
    )
    if not hasattr(dimension, "parameter") or dimension.parameter is None:
        raise ValueError("Selected entity does not have a parameter to update.")

    dimension.parameter.expression = str(value)
    entity_data = {"expression": dimension.parameter.expression}
    if hasattr(dimension, "entityToken"):
        entity_data["dimension_token"] = dimension.entityToken
    return entity_data


def delete_constraint(design, ui):
    """
    Delete a sketch constraint. The user will be prompted to select a constraint.
    """
    constraint = _select_entity(
        ui, "Select a sketch constraint to delete.", "SketchConstraints"
    )
    entity_data = {}
    if hasattr(constraint, "entityToken"):
        entity_data["constraint_token"] = constraint.entityToken
    if hasattr(constraint, "name"):
        entity_data["constraint_name"] = constraint.name

    constraint.deleteMe()
    return entity_data


def holes(design, ui, points, width=1.0, distance=1.0, faceindex=0):
    """
    Create one or more holes on a selected face.
    """

    rootComp = design.rootComponent
    holes = rootComp.features.holeFeatures
    sketches = rootComp.sketches

    rootComp = design.rootComponent
    bodies = rootComp.bRepBodies

    if bodies.count > 0:
        latest_body = bodies.item(bodies.count - 1)
    else:
        ui.messageBox("No bodies found.")
        return
    entities = adsk.core.ObjectCollection.create()
    entities.add(latest_body.faces.item(faceindex))
    sk = sketches.add(
        latest_body.faces.item(faceindex)
    )  # create sketch on faceindex face

    tipangle = 90.0
    for i in range(len(points)):
        holePoint = sk.sketchPoints.add(
            adsk.core.Point3D.create(points[i][0], points[i][1], 0)
        )
        tipangle = adsk.core.ValueInput.createByString("180 deg")
        holedistance = adsk.core.ValueInput.createByReal(distance)

        holeDiam = adsk.core.ValueInput.createByReal(width)
        holeInput = holes.createSimpleInput(holeDiam)
        holeInput.tipAngle = tipangle
        holeInput.setPositionBySketchPoint(holePoint)
        holeInput.setDistanceExtent(holedistance)

        # Add the hole
        holes.add(holeInput)


def select_body(design, ui, Bodyname):
    rootComp = design.rootComponent
    target_body = rootComp.bRepBodies.itemByName(Bodyname)
    if target_body is None:
        ui.messageBox(f"Body with the name:  '{Bodyname}' could not be found.")

    return target_body


def select_sketch(design, ui, Sketchname):
    rootComp = design.rootComponent
    target_sketch = rootComp.sketches.itemByName(Sketchname)
    if target_sketch is None:
        ui.messageBox(f"Sketch with the name:  '{Sketchname}' could not be found.")

    return target_sketch


def list_entities(design, ui):
    rootComp = design.rootComponent
    bodies = []
    for i in range(rootComp.bRepBodies.count):
        body = rootComp.bRepBodies.item(i)
        bodies.append(
            {
                "name": body.name,
                "index": i,
                "body_token": getattr(body, "entityToken", None),
                "is_visible": body.isVisible,
            }
        )

    sketches = []
    for i in range(rootComp.sketches.count):
        sketch = rootComp.sketches.item(i)
        sketches.append(
            {
                "name": sketch.name,
                "index": i,
                "sketch_token": getattr(sketch, "entityToken", None),
                "is_visible": sketch.isVisible,
            }
        )

    axes = []
    seen = set()

    def add_axis(axis, axis_type, index):
        if axis is None:
            return
        token = getattr(axis, "entityToken", None)
        key = token if token else f"{axis_type}:{getattr(axis, 'name', '')}:{index}"
        if key in seen:
            return
        seen.add(key)
        axes.append(
            {
                "name": axis.name,
                "index": index,
                "axis_token": token,
                "axis_type": axis_type,
                "is_visible": getattr(axis, "isVisible", None),
            }
        )

    add_axis(rootComp.xConstructionAxis, "origin", -1)
    add_axis(rootComp.yConstructionAxis, "origin", -1)
    add_axis(rootComp.zConstructionAxis, "origin", -1)

    for i in range(rootComp.constructionAxes.count):
        axis = rootComp.constructionAxes.item(i)
        add_axis(axis, "construction", i)

    return {"bodies": bodies, "sketches": sketches, "axes": axes}


class Handler(BaseHTTPRequestHandler):

    def queue_task_and_wait(self, task_tuple, timeout=10.0):
        """Queue a task and wait for its completion, returning the response"""
        task_id = generate_task_id()
        # Append task_id to the task tuple
        task_with_id = task_tuple + (task_id,)
        task_queue.put(task_with_id)

        # Wait for response
        response = get_task_response(task_id, timeout)
        return response

    def send_json_response(self, response_data, status_code=200):
        """Helper to send JSON response"""
        self.send_response(status_code)
        self.send_header("Content-type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(response_data).encode("utf-8"))

    def do_GET(self):
        global ModelParameterSnapshot
        try:
            if self.path == "/count_parameters":
                self.send_json_response(
                    {
                        "success": True,
                        "user_parameter_count": len(ModelParameterSnapshot),
                    }
                )
            elif self.path == "/list_parameters":
                self.send_json_response(
                    {"success": True, "ModelParameter": ModelParameterSnapshot}
                )
            else:
                self.send_error(404, "Not Found")
        except Exception as e:
            self.send_json_response({"success": False, "error": str(e)}, 500)

    def do_POST(self):
        try:
            content_length = int(self.headers.get("Content-Length", 0))
            post_data = self.rfile.read(content_length)
            data = json.loads(post_data) if post_data else {}
            path = self.path

            # Add all actions to the queue and wait for response
            if path.startswith("/set_parameter"):
                name = data.get("name")
                value = data.get("value")
                if name and value:
                    response = self.queue_task_and_wait(("set_parameter", name, value))
                    self.send_json_response(
                        response, 200 if response.get("success") else 500
                    )
                else:
                    self.send_json_response(
                        {"success": False, "error": "Missing name or value"}, 400
                    )

            elif path == "/add_constraint":
                constraint_type = str(data.get("type", ""))
                if not constraint_type:
                    self.send_json_response(
                        {"success": False, "error": "Missing constraint type"}, 400
                    )
                else:
                    response = self.queue_task_and_wait(
                        ("add_constraint", constraint_type)
                    )
                    self.send_json_response(
                        response, 200 if response.get("success") else 500
                    )

            elif path == "/update_dimension":
                value = data.get("value", None)
                if value is None:
                    self.send_json_response(
                        {"success": False, "error": "Missing dimension value"}, 400
                    )
                else:
                    response = self.queue_task_and_wait(
                        ("update_dimension", str(value))
                    )
                    self.send_json_response(
                        response, 200 if response.get("success") else 500
                    )

            elif path == "/delete_constraint":
                response = self.queue_task_and_wait(("delete_constraint",))
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/undo":
                response = self.queue_task_and_wait(("undo",))
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/list_entities":
                response = self.queue_task_and_wait(("list_entities",))
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/Box":
                height = float(data.get("height", 5))
                width = float(data.get("width", 5))
                depth = float(data.get("depth", 5))
                x = float(data.get("x", 0))
                y = float(data.get("y", 0))
                z = float(data.get("z", 0))
                Plane = data.get("plane", None)  # 'XY', 'XZ', 'YZ' or None
                target_face = data.get(
                    "target_face", None
                )  # Optional: {body_token, face_index}
                response = self.queue_task_and_wait(
                    ("draw_box", height, width, depth, x, y, z, Plane, target_face)
                )
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/Witzenmann":
                scale = data.get("scale", 1.0)
                z = float(data.get("z", 0))
                response = self.queue_task_and_wait(("draw_witzenmann", scale, z))
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/Export_STL":
                name = str(data.get("Name", "Test.stl"))
                response = self.queue_task_and_wait(("export_stl", name))
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/Export_STEP":
                name = str(data.get("name", "Test.step"))
                response = self.queue_task_and_wait(("export_step", name))
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/screenshot":
                name = str(data.get("name", "FusionScreenshot"))
                width = int(data.get("width", 1920))
                height = int(data.get("height", 1080))
                directory = data.get("directory", None)
                response = self.queue_task_and_wait(
                    ("capture_screenshot", name, width, height, directory)
                )
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/fillet_edges":
                radius = float(data.get("radius", 0.3))
                response = self.queue_task_and_wait(("fillet_edges", radius))
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/draw_cylinder":
                radius = float(data.get("radius"))
                height = float(data.get("height"))
                x = float(data.get("x", 0))
                y = float(data.get("y", 0))
                z = float(data.get("z", 0))
                plane = data.get("plane", "XY")
                target_face = data.get(
                    "target_face", None
                )  # Optional: {body_token, face_index}
                response = self.queue_task_and_wait(
                    ("draw_cylinder", radius, height, x, y, z, plane, target_face)
                )
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/shell_body":
                thickness = float(data.get("thickness", 0.5))
                faceindex = int(data.get("faceindex", 0))
                response = self.queue_task_and_wait(
                    ("shell_body", thickness, faceindex)
                )
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/draw_lines":
                points = data.get("points", [])
                Plane = data.get("plane", "XY")
                response = self.queue_task_and_wait(("draw_lines", points, Plane))
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/extrude_last_sketch":
                value = float(data.get("value", 1.0))
                taperangle = float(data.get("taperangle", 0.0))
                response = self.queue_task_and_wait(
                    ("extrude_last_sketch", value, taperangle)
                )
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/revolve":
                angle = float(data.get("angle", 360))
                response = self.queue_task_and_wait(("revolve_profile", angle))
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/arc":
                point1 = data.get("point1", [0, 0])
                point2 = data.get("point2", [1, 1])
                point3 = data.get("point3", [2, 0])
                connect = bool(data.get("connect", False))
                plane = data.get("plane", "XY")
                response = self.queue_task_and_wait(
                    ("arc", point1, point2, point3, connect, plane)
                )
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/draw_one_line":
                x1 = float(data.get("x1", 0))
                y1 = float(data.get("y1", 0))
                z1 = float(data.get("z1", 0))
                x2 = float(data.get("x2", 1))
                y2 = float(data.get("y2", 1))
                z2 = float(data.get("z2", 0))
                plane = data.get("plane", "XY")
                response = self.queue_task_and_wait(
                    ("draw_one_line", x1, y1, z1, x2, y2, z2, plane)
                )
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/holes":
                points = data.get("points", [[0, 0]])
                width = float(data.get("width", 1.0))
                faceindex = int(data.get("faceindex", 0))
                distance = data.get("depth", None)
                if distance is not None:
                    distance = float(distance)
                response = self.queue_task_and_wait(
                    ("holes", points, width, distance, faceindex)
                )
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/create_circle":
                radius = float(data.get("radius", 1.0))
                x = float(data.get("x", 0))
                y = float(data.get("y", 0))
                z = float(data.get("z", 0))
                plane = data.get("plane", "XY")
                target_face = data.get(
                    "target_face", None
                )  # Optional: {body_token, face_index}
                response = self.queue_task_and_wait(
                    ("circle", radius, x, y, z, plane, target_face)
                )
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/extrude_thin":
                thickness = float(data.get("thickness", 0.5))
                distance = float(data.get("distance", 1.0))
                response = self.queue_task_and_wait(
                    ("extrude_thin", thickness, distance)
                )
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/select_body":
                name = str(data.get("name", ""))
                response = self.queue_task_and_wait(("select_body", name))
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/select_sketch":
                name = str(data.get("name", ""))
                response = self.queue_task_and_wait(("select_sketch", name))
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/sweep":
                response = self.queue_task_and_wait(("sweep",))
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/spline":
                points = data.get("points", [])
                plane = data.get("plane", "XY")
                response = self.queue_task_and_wait(("spline", points, plane))
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/cut_extrude":
                depth = float(data.get("depth", 1.0))
                response = self.queue_task_and_wait(("cut_extrude", depth))
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/circular_pattern":
                quantity = float(data.get("quantity"))
                axis = str(data.get("axis", "X"))
                plane = str(data.get("plane", "XY"))
                response = self.queue_task_and_wait(
                    ("circular_pattern", quantity, axis, plane)
                )
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/offsetplane":
                offset = float(data.get("offset", 0.0))
                plane = str(data.get("plane", "XY"))
                response = self.queue_task_and_wait(("offsetplane", offset, plane))
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/loft":
                sketchcount = int(data.get("sketchcount", 2))
                response = self.queue_task_and_wait(("loft", sketchcount))
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/ellipsis":
                x_center = float(data.get("x_center", 0))
                y_center = float(data.get("y_center", 0))
                z_center = float(data.get("z_center", 0))
                x_major = float(data.get("x_major", 10))
                y_major = float(data.get("y_major", 0))
                z_major = float(data.get("z_major", 0))
                x_through = float(data.get("x_through", 5))
                y_through = float(data.get("y_through", 4))
                z_through = float(data.get("z_through", 0))
                plane = str(data.get("plane", "XY"))
                response = self.queue_task_and_wait(
                    (
                        "ellipsis",
                        x_center,
                        y_center,
                        z_center,
                        x_major,
                        y_major,
                        z_major,
                        x_through,
                        y_through,
                        z_through,
                        plane,
                    )
                )
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/sphere":
                radius = float(data.get("radius", 5.0))
                x = float(data.get("x", 0))
                y = float(data.get("y", 0))
                z = float(data.get("z", 0))
                target_face = data.get(
                    "target_face", None
                )  # Optional: {body_token, face_index}
                response = self.queue_task_and_wait(
                    ("draw_sphere", radius, x, y, z, target_face)
                )
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/threaded":
                inside = bool(data.get("inside", True))
                allsizes = int(data.get("allsizes", 30))
                response = self.queue_task_and_wait(
                    ("threaded", inside, allsizes), timeout=30.0
                )  # Longer timeout for user interaction
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/delete_everything":
                response = self.queue_task_and_wait(("delete_everything",))
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/boolean_operation":
                operation = data.get("operation", "join")
                response = self.queue_task_and_wait(("boolean_operation", operation))
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/test_connection":
                self.send_json_response(
                    {"success": True, "message": "Connection successful"}
                )

            elif path == "/draw_2d_rectangle":
                x_1 = float(data.get("x_1", 0))
                y_1 = float(data.get("y_1", 0))
                z_1 = float(data.get("z_1", 0))
                x_2 = float(data.get("x_2", 1))
                y_2 = float(data.get("y_2", 1))
                z_2 = float(data.get("z_2", 0))
                plane = data.get("plane", "XY")
                response = self.queue_task_and_wait(
                    ("draw_2d_rectangle", x_1, y_1, z_1, x_2, y_2, z_2, plane)
                )
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/rectangular_pattern":
                quantity_one = float(data.get("quantity_one", 2))
                distance_one = float(data.get("distance_one", 5))
                axis_one = str(data.get("axis_one", "X"))
                quantity_two = float(data.get("quantity_two", 2))
                distance_two = float(data.get("distance_two", 5))
                axis_two = str(data.get("axis_two", "Y"))
                plane = str(data.get("plane", "XY"))
                response = self.queue_task_and_wait(
                    (
                        "rectangular_pattern",
                        axis_one,
                        axis_two,
                        quantity_one,
                        quantity_two,
                        distance_one,
                        distance_two,
                        plane,
                    )
                )
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/draw_text":
                text = str(data.get("text", "Hello"))
                x_1 = float(data.get("x_1", 0))
                y_1 = float(data.get("y_1", 0))
                z_1 = float(data.get("z_1", 0))
                x_2 = float(data.get("x_2", 10))
                y_2 = float(data.get("y_2", 4))
                z_2 = float(data.get("z_2", 0))
                extrusion_value = float(data.get("extrusion_value", 1.0))
                plane = str(data.get("plane", "XY"))
                thickness = float(data.get("thickness", 0.5))
                response = self.queue_task_and_wait(
                    (
                        "draw_text",
                        text,
                        thickness,
                        x_1,
                        y_1,
                        z_1,
                        x_2,
                        y_2,
                        z_2,
                        extrusion_value,
                        plane,
                    )
                )
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/move_body":
                x = float(data.get("x", 0))
                y = float(data.get("y", 0))
                z = float(data.get("z", 0))
                response = self.queue_task_and_wait(("move_body", x, y, z))
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            # Entity editing endpoints (using entity tokens)
            elif path == "/move_body_by_token":
                body_token = str(data.get("body_token"))
                x = float(data.get("x", 0))
                y = float(data.get("y", 0))
                z = float(data.get("z", 0))
                response = self.queue_task_and_wait(
                    ("move_body_by_token", body_token, x, y, z)
                )
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/delete_body_by_token":
                body_token = str(data.get("body_token"))
                response = self.queue_task_and_wait(
                    ("delete_body_by_token", body_token)
                )
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/delete_entity_by_token":
                entity_token = str(data.get("entity_token"))
                response = self.queue_task_and_wait(
                    ("delete_entity_by_token", entity_token)
                )
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/edit_extrude_distance":
                feature_token = str(data.get("feature_token"))
                new_distance = float(data.get("new_distance"))
                response = self.queue_task_and_wait(
                    ("edit_extrude_distance", feature_token, new_distance)
                )
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/get_body_info":
                body_token = str(data.get("body_token"))
                response = self.queue_task_and_wait(
                    ("get_body_info_by_token", body_token)
                )
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/get_feature_info":
                feature_token = str(data.get("feature_token"))
                response = self.queue_task_and_wait(
                    ("get_feature_info_by_token", feature_token)
                )
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            elif path == "/set_body_visibility":
                body_token = str(data.get("body_token"))
                is_visible = bool(data.get("is_visible", True))
                response = self.queue_task_and_wait(
                    ("set_body_visibility", body_token, is_visible)
                )
                self.send_json_response(
                    response, 200 if response.get("success") else 500
                )

            else:
                self.send_json_response({"success": False, "error": "Not Found"}, 404)

        except Exception as e:
            self.send_json_response(
                {
                    "success": False,
                    "error": str(e),
                    "traceback": traceback.format_exc(),
                },
                500,
            )


def run_server():
    global httpd
    server_address = (SERVER_HOST, SERVER_PORT)
    httpd = HTTPServer(server_address, Handler)
    httpd.serve_forever()


def run(context):
    global app, ui, design, handlers, stopFlag, customEvent
    try:
        app = adsk.core.Application.get()
        ui = app.userInterface
        wrap_message_box(ui)
        design = adsk.fusion.Design.cast(app.activeProduct)

        if design is None:
            ui.messageBox("No active design open!")
            return

        # Initialer Snapshot
        global ModelParameterSnapshot
        ModelParameterSnapshot = get_model_parameters(design)

        # Custom Event registrieren
        customEvent = app.registerCustomEvent(
            myCustomEvent
        )  # Every 200ms we create a custom event which doesnt interfere with Fusion main thread
        onTaskEvent = (
            TaskEventHandler()
        )  # If we have tasks in the queue, we process them in the main thread
        customEvent.add(onTaskEvent)  # Here we add the event handler
        handlers.append(onTaskEvent)

        # Task Thread starten
        stopFlag = threading.Event()
        taskThread = TaskThread(stopFlag)
        taskThread.daemon = True
        taskThread.start()

        if SHOW_STARTUP_MESSAGES:
            ui.messageBox(
                f"Fusion HTTP Add-In started! Port {SERVER_PORT}.\nParameters loaded: {len(ModelParameterSnapshot)} model parameters"
            )

        # HTTP-Server starten
        threading.Thread(target=run_server, daemon=True).start()

    except:
        try:
            ui.messageBox("Error in Add-In:\n{}".format(traceback.format_exc()))
        except:
            pass


def stop(context):
    global stopFlag, httpd, task_queue, handlers, app, customEvent

    # Stop the task thread
    if stopFlag:
        stopFlag.set()

    # Clean up event handlers
    for handler in handlers:
        try:
            if customEvent:
                customEvent.remove(handler)
        except:
            pass

    handlers.clear()

    # Clear the queue without processing (avoid freezing)
    while not task_queue.empty():
        try:
            task_queue.get_nowait()
            if task_queue.empty():
                break
        except:
            break

    # Stop HTTP server
    if httpd:
        try:
            httpd.shutdown()
        except:
            pass

    if httpd:
        try:
            httpd.shutdown()
            httpd.server_close()
        except:
            pass
        httpd = None
    try:
        app = adsk.core.Application.get()
        if app:
            ui = app.userInterface
            if ui and SHOW_STARTUP_MESSAGES:
                ui.messageBox("Fusion HTTP Add-In stopped")
    except:
        pass
