# SPDX-License-Identifier: GPL-3.0-or-later
"""Simulates in a scratch scene: the user's scene never receives any physics."""
from contextlib import contextmanager

import bmesh
import bpy
from bpy_extras import anim_utils
from mathutils import Matrix

from .fracture import canonical

SHRINK = .97             # collision shapes are slightly smaller: no explosion at the start
HOLLOW_SHRINK = .88      # hollow piece: its hull overlaps its neighbours more
FLOOR_DEPTH = 5.0        # thick: nothing falls through
SUBSTEPS, ITERATIONS = 12, 20
DENSITY, FRICTION, BOUNCE = {"CONCRETE": 2300.0}, {"CONCRETE": .75}, {"CONCRETE": .05}


@contextmanager
def scratch_scene(source):
    """Throwaway scene, removed with everything in it, even after an error."""
    scene = bpy.data.scenes.new("impact_scratch")
    scene.render.fps, scene.render.fps_base = source.render.fps, source.render.fps_base
    scene.use_gravity, scene.gravity = source.use_gravity, source.gravity
    scene.unit_settings.scale_length = source.unit_settings.scale_length
    try:
        yield scene
    finally:
        world = scene.rigidbody_world
        group = world.collection if world else None
        for ob in list(scene.collection.objects):
            data, action = ob.data, ob.animation_data.action if ob.animation_data else None
            bpy.data.objects.remove(ob)
            if data and not data.users:
                bpy.data.meshes.remove(data)
            if action and not action.users:
                bpy.data.actions.remove(action)
        bpy.data.scenes.remove(scene)
        if group and not group.objects:
            bpy.data.collections.remove(group)


def curves(ob, name):
    """Gives the object a new action and returns its F-Curves."""
    action = bpy.data.actions.new(name)
    slot = action.slots.new(id_type="OBJECT", name=ob.name)
    data = ob.animation_data_create()
    data.action, data.action_slot = action, slot
    return anim_utils.action_ensure_channelbag_for_slot(action, slot).fcurves


def write(fcurves, path, frames, rows, constant=False):
    """Writes the keys in one go; `rows` holds one tuple per frame."""
    size = len(rows[0])
    for index in range(size):
        curve = fcurves.new(path, index=index) if size > 1 else fcurves.new(path)
        curve.keyframe_points.add(len(frames))
        curve.keyframe_points.foreach_set("co", [n for f, r in zip(frames, rows) for n in (f, float(r[index]))])
        for key in curve.keyframe_points:
            key.interpolation = "CONSTANT" if constant else "LINEAR"
        curve.update()


def write_motion(ob, fcurves, frames, matrices):
    ob.rotation_mode = "QUATERNION"
    turns, previous = [], None
    for matrix in matrices:
        turn = matrix.to_quaternion()
        if previous and turn.dot(previous) < 0:
            turn.negate()
        turns.append(turn)
        previous = turn
    write(fcurves, "location", frames, [m.translation for m in matrices])
    write(fcurves, "rotation_quaternion", frames, turns)


def _hull(mesh, volume):
    """Slightly reduced convex hull, around the centre of the piece."""
    bm = bmesh.new()
    for point in canonical(mesh):
        bm.verts.new(point)
    made = bmesh.ops.convex_hull(bm, input=bm.verts)
    extra = {g for key in ("geom_interior", "geom_unused") for g in made[key] if isinstance(g, bmesh.types.BMVert)}
    bmesh.ops.delete(bm, geom=list(extra), context="VERTS")
    full = abs(bm.calc_volume())
    factor = SHRINK if full < volume * 1.15 else HOLLOW_SHRINK
    bmesh.ops.scale(bm, vec=(factor,) * 3, verts=bm.verts)
    hull = bpy.data.meshes.new("impact_hull")
    bm.to_mesh(hull)
    bm.free()
    return hull


def _body(scene, name, mesh):
    ob = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(ob)
    return ob


def _enable(scene, objects):
    layer = scene.view_layers[0]
    layer.update()
    with bpy.context.temp_override(scene=scene, view_layer=layer):
        bpy.ops.rigidbody.world_add()
    with bpy.context.temp_override(scene=scene, view_layer=layer, selected_objects=objects,
                                   selected_editable_objects=objects, active_object=objects[0], object=objects[0]):
        bpy.ops.rigidbody.objects_add(type="ACTIVE")
    world = scene.rigidbody_world
    world.substeps_per_frame, world.solver_iterations = SUBSTEPS, ITERATIONS
    return world


def _solid(ob, shape):
    body = ob.rigid_body
    body.type, body.kinematic, body.collision_shape = "PASSIVE", True, shape
    body.use_margin, body.collision_margin = True, 0.0
    body.friction, body.restitution = .6, .05


def simulate(scene, groups, movers, floor, frames, material):
    """Computes the fall. `groups`: [(pieces, release frames, motion of the target)].

    Returns, per group and per piece, its world matrix at every frame of `frames`.
    """
    first, last = frames[0], frames[-1]
    scene.frame_start, scene.frame_end = first, last
    proxies, solids = [], []
    for pieces, released, track in groups:
        proxies.append([_body(scene, "p", _hull(p.mesh, p.volume)) for p in pieces])
        for ob, piece in zip(proxies[-1], pieces):
            ob.matrix_world = track[first] @ Matrix.Translation(piece.origin)
    for mesh, track in movers:
        ob = _body(scene, "m", mesh)
        ob.matrix_world = track[first]
        solids.append((ob, track))
    ground = None
    if floor is not None:
        size = 2000.0
        mesh = bpy.data.meshes.new("impact_floor")
        mesh.from_pydata([(x * size, y * size, z) for z in (-FLOOR_DEPTH / 2, FLOOR_DEPTH / 2) for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1))],
                         [], [(3, 2, 1, 0), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)])
        ground = _body(scene, "g", mesh)
        ground.location.z = floor - FLOOR_DEPTH / 2   # Blender centres the box on the object origin
    everything = [ob for group in proxies for ob in group] + [s for s, _ in solids] + ([ground] if ground else [])
    world = _enable(scene, everything)
    world.point_cache.frame_start, world.point_cache.frame_end = first, last
    if ground:
        _solid(ground, "BOX")
    for ob, track in solids:
        _solid(ob, "MESH")
        if any(track[f] != track[first] for f in frames):
            write_motion(ob, curves(ob, "impact_move"), list(frames), [track[f] for f in frames])
    for (pieces, released, track), group in zip(groups, proxies):
        still = all(track[f] == track[first] for f in frames)
        for i, (ob, piece) in enumerate(zip(group, pieces)):
            body = ob.rigid_body
            body.collision_shape = "CONVEX_HULL"
            body.use_margin, body.collision_margin = True, 0.0
            body.mass = max(1e-4, piece.volume * DENSITY[material])
            body.friction, body.restitution = FRICTION[material], BOUNCE[material]
            body.linear_damping, body.angular_damping = .04, .15
            body.kinematic = True
            frame = released.get(i)
            if frame is None and still:
                body.type = "PASSIVE"
                continue
            fcurves = curves(ob, "impact_piece")
            until = [f for f in frames if frame is None or f <= frame]
            if not still:
                write_motion(ob, fcurves, until, [track[f] @ Matrix.Translation(piece.origin) for f in until])
            if frame is not None:
                write(fcurves, "rigid_body.kinematic", [first, max(first + 1, frame)], [(1,), (0,)], constant=True)
    result = [[{} for _ in group] for group in proxies]
    layer = scene.view_layers[0]
    for frame in frames:
        scene.frame_set(frame)
        graph = layer.depsgraph
        for store, group in zip(result, proxies):
            for motion, ob in zip(store, group):
                motion[frame] = ob.evaluated_get(graph).matrix_world.copy()
    return result
