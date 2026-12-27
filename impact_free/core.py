# SPDX-License-Identifier: GPL-3.0-or-later
"""Reads the animation, cuts, simulates and bakes. Nothing is left behind if a step fails."""
import bpy
import numpy as np
from bpy_extras import anim_utils

from . import contact, fracture, physics
from .fracture import ImpactError

STILL = 1e-5             # travel per frame under which a piece counts as settled
MAX_SPREAD = 60.0        # exit speed, in object sizes per second, that gives away an explosion


def _solid_mesh(ob, graph, transform):
    """Copy of the mesh as displayed (modifiers included), with scale applied."""
    evaluated = ob.evaluated_get(graph)
    mesh = bpy.data.meshes.new_from_object(evaluated, preserve_all_data_layers=True, depsgraph=graph)
    mesh.transform(transform)
    if transform.determinant() < 0:
        mesh.flip_normals()
    mesh.update()
    return mesh


def _signature(ob, graph):
    vertices = ob.evaluated_get(graph).data.vertices
    points = np.empty(len(vertices) * 3, dtype=np.float32)
    vertices.foreach_get("co", points)
    return points


def _may_deform(ob):
    return bool(ob.modifiers or ob.data.shape_keys or ob.data.animation_data)


def _record(context, objects, frames):
    """Reads the motion in the user's scene, then goes back to the current frame."""
    scene, tracks = context.scene, {ob: {} for ob in objects}
    current, sub = scene.frame_current, scene.frame_subframe
    meshes, scales, shapes = {}, {}, {}
    try:
        for frame in frames:
            scene.frame_set(frame)
            graph = context.evaluated_depsgraph_get()
            for ob in objects:
                world = ob.evaluated_get(graph).matrix_world.copy()
                body = contact.rigid(world)
                tracks[ob][frame] = body
                if frame == frames[0]:
                    scales[ob] = body.inverted() @ world
                    meshes[ob] = _solid_mesh(ob, graph, scales[ob])
                elif max(abs(a - b) for x, y in zip(body.inverted() @ world, scales[ob]) for a, b in zip(x, y)) > 1e-3:
                    raise ImpactError(f'"{ob.name}" changes scale during the animation. This is not supported yet.')
            for ob in filter(_may_deform, objects):
                b = _signature(ob, graph)
                a = shapes.setdefault(ob, b)
                if len(a) != len(b) or (len(a) and np.abs(a - b).max() > 1e-3):
                    raise ImpactError(f'"{ob.name}" deforms during the animation. This is not supported yet.')
    except Exception:
        for mesh in meshes.values():
            bpy.data.meshes.remove(mesh)
        raise
    finally:
        scene.frame_set(current, subframe=sub)
    return tracks, meshes


def _animated_visibility(ob):
    data = ob.animation_data
    if not data:
        return False
    if any(d.data_path.startswith("hide_") for d in data.drivers) or data.nla_tracks:
        return True
    slot = data.action_slot if data.action else None
    bag = anim_utils.action_get_channelbag_for_slot(data.action, slot) if slot else None
    return bool(bag and any(c.data_path.startswith("hide_") for c in bag.fcurves))


def _check(targets, hitter, settings, frames):
    if not hitter or hitter.type != "MESH":
        raise ImpactError("Pick the mesh object that hits (Hitter).")
    if not targets:
        raise ImpactError("Select at least one mesh object to break.")
    if hitter in targets:
        raise ImpactError("The hitter cannot break itself. Unselect it.")
    if len(frames) < 3:
        raise ImpactError("The frame range is too short.")
    for ob in targets:
        if ob.get("impact_piece"):
            raise ImpactError(f'"{ob.name}" is already a fragment. Remove the break first.')
        if any(ob in list(c.get("impact_targets", ())) for c in bpy.data.collections):
            raise ImpactError(f'"{ob.name}" is already broken. Remove that break first.')
        if _animated_visibility(ob):
            raise ImpactError(f'"{ob.name}" has animated visibility or NLA tracks. This is not supported yet.')


INSIDE_COLOR = {"CONCRETE": (.32, .30, .28, 1)}


def _inside_material(material):
    name = f"Impact inside {material.title()}"
    found = bpy.data.materials.get(name)
    if found and found.get("impact_piece"):      # the user may have a material with this name
        return found
    made = bpy.data.materials.new(name)
    made["impact_piece"] = True
    made.diffuse_color = color = INSIDE_COLOR[material]
    shader = made.node_tree.nodes.get("Principled BSDF") if made.node_tree else None
    if shader:
        shader.inputs["Base Color"].default_value = color
        shader.inputs["Roughness"].default_value = .85
    return made


def _bake(collection, ob, pieces, released, motions, track, frames):
    """Turns the simulation into ordinary keyframed objects."""
    first = min(released.values())
    still = all(track[f] == track[frames[0]] for f in frames)
    for i, (piece, motion) in enumerate(zip(pieces, motions)):
        made = bpy.data.objects.new(f"{ob.name}_{i:03d}", piece.mesh)
        made["impact_piece"] = True
        collection.objects.link(made)
        frame = released.get(i)
        keep = list(frames)
        if frame is None and still:
            keep = keep[:1]
        else:
            if still:
                keep = keep[max(0, keep.index(frame) - 1):]
            while len(keep) > 2 and (motion[keep[-1]].translation - motion[keep[-2]].translation).length < STILL \
                    and motion[keep[-1]].to_quaternion().rotation_difference(motion[keep[-2]].to_quaternion()).angle < 1e-3:
                keep.pop()
        made.matrix_world = motion[keep[0]]
        curves = physics.curves(made, f"Impact {made.name}")
        if len(keep) > 1:
            physics.write_motion(made, curves, keep, [motion[f] for f in keep])
        if first > frames[0]:
            for path in ("hide_viewport", "hide_render"):
                physics.write(curves, path, [frames[0], first], [(1,), (0,)], constant=True)
    return first


def _stand_in(collection, ob, first, frames):
    """Intact stand-in, visible until the hit. The original is only hidden."""
    copy = ob.copy()
    copy.name = f"{ob.name}_intact"
    copy["impact_piece"] = True
    if copy.animation_data and copy.animation_data.action:
        copy.animation_data.action = copy.animation_data.action.copy()
        slot = copy.animation_data.action_slot or copy.animation_data.action.slots[0]
        copy.animation_data.action_slot = slot
        curves = anim_utils.action_ensure_channelbag_for_slot(copy.animation_data.action, slot).fcurves
    else:
        curves = physics.curves(copy, f"Impact {copy.name}")
    collection.objects.link(copy)
    if first > frames[0]:
        for path in ("hide_viewport", "hide_render"):
            physics.write(curves, path, [frames[0], first], [(0,), (1,)], constant=True)
    else:
        copy.hide_viewport = copy.hide_render = True


def _calm(motions, released, size, fps):
    """Rejects a result that blew up instead of handing it over."""
    for i, frame in released.items():
        motion = motions[i]
        if frame + 1 in motion:
            speed = (motion[frame + 1].translation - motion[frame].translation).length * fps
            if speed > size * MAX_SPREAD:
                return False
    return True


def _drop_material(material):
    """Removes the inner material made here, only once nothing uses it."""
    if material and material.get("impact_piece") and not material.users:
        bpy.data.materials.remove(material)


def discard(collection):
    """Deletes what the add-on made and nothing else: an object the user put there stays."""
    made = collection.get("impact_made")
    if made is None:         # failed before the bake was finished
        made = [o for o in collection.objects if o.get("impact_piece")]
    materials = list(collection.get("impact_materials", ()))
    for ob in [o for o in made if o]:
        data, action = ob.data, ob.animation_data.action if ob.animation_data else None
        bpy.data.objects.remove(ob)
        if data and not data.users:
            bpy.data.meshes.remove(data)
        if action and not action.users:
            bpy.data.actions.remove(action)
    for key in ("impact_made", "impact_targets", "impact_hidden", "impact_materials", "impact_fragments"):
        if key in collection:
            del collection[key]
    if not collection.objects and not collection.children:
        bpy.data.collections.remove(collection)
    for material in materials:
        _drop_material(material)


def break_objects(context, targets, hitter, settings):
    """Breaks `targets` where `hitter` touches them. Returns the new collection."""
    scene = context.scene
    frames = range(scene.frame_start, scene.frame_end + 1)
    colliders = [o for o in settings.colliders.all_objects if o.type == "MESH" and o not in targets and o != hitter] \
        if settings.colliders else []
    _check(targets, hitter, settings, frames)
    tracks, meshes = _record(context, [*targets, hitter, *colliders], frames)
    materials, groups, collection, spare = [], [], None, list(meshes.values())
    try:
        if not meshes[hitter].polygons:
            raise ImpactError(f'"{hitter.name}" has no faces to hit with.')
        striker = contact.Mover(meshes[hitter], tracks[hitter])
        with physics.scratch_scene(scene) as scratch:
            inside = _inside_material(settings.material)
            materials.append(inside)
            for ob in targets:
                fracture.check_closed(meshes[ob], ob.name)
                body = contact.Mover(meshes[ob], tracks[ob])
                hits = contact.find_hits(striker, body, frames)
                if not hits:
                    raise ImpactError(f'"{hitter.name}" never touches "{ob.name}" between frames {frames[0]} and {frames[-1]}.')
                reach = settings.reach * min(striker.radius, body.radius)
                pieces = fracture.fracture(meshes[ob], scratch, [p for _, _, p in hits], reach * 2, settings.pieces,
                                           settings.seed, inside)
                spare += [p.mesh for p in pieces]
                links = fracture.bonds(pieces, body.radius * 2)
                released = contact.release_frames(pieces, links, striker, body, frames, reach * .5, settings.held,
                                                  {(f, s) for f, s, _ in hits})
                groups.append((ob, body, pieces, released))
            floor = settings.floor_height if settings.floor == "HEIGHT" else None
            if settings.floor == "AUTO":
                floor = min((tracks[ob][frames[0]] @ v.co).z for ob in targets for v in meshes[ob].vertices)
            motions = physics.simulate(scratch, [(p, r, b.track) for _, b, p, r in groups],
                                       [(meshes[o], tracks[o]) for o in (hitter, *colliders)], floor, frames, settings.material)
        collection = bpy.data.collections.new(f"Impact {targets[0].name}")
        fps = scene.render.fps / scene.render.fps_base
        hidden = {}
        for (ob, body, pieces, released), motion in zip(groups, motions):
            if not _calm(motion, released, body.radius * 2, fps):
                raise ImpactError("The simulation was unstable. Lower the number of pieces or change the seed.")
            first = _bake(collection, ob, pieces, released, motion, body.track, frames)
            _stand_in(collection, ob, first, frames)
            hidden[ob.name] = [ob.hide_viewport, ob.hide_render]
        collection["impact_made"] = list(collection.objects)
        collection["impact_fragments"] = sum(len(p) for _, _, p, _ in groups)
        collection["impact_materials"] = materials
        collection["impact_targets"] = list(targets)
        collection["impact_hidden"] = [n for ob in targets for n in map(int, hidden[ob.name])]
        scene.collection.children.link(collection)
        for ob in targets:
            ob.hide_viewport = ob.hide_render = True
        kept = {ob.data for ob in collection.objects}
        spare = [m for m in spare if m not in kept]
        return collection
    except Exception:
        if collection:
            kept = {ob.data for ob in collection.objects}
            spare = [m for m in spare if m not in kept]
            collection.pop("impact_made", None)      # the list may be incomplete: remove everything that is marked
            discard(collection)
        raise
    finally:
        for mesh in spare:
            try:
                if not mesh.users:
                    bpy.data.meshes.remove(mesh)
            except ReferenceError:   # already removed with the scratch scene
                pass
        for material in materials:
            _drop_material(material)


def restore(collection):
    """Deletes the result and gives the originals their visibility back."""
    flags = list(collection["impact_hidden"])
    for i, ob in enumerate(collection["impact_targets"]):
        if ob:
            ob.hide_viewport, ob.hide_render = bool(flags[i * 2]), bool(flags[i * 2 + 1])
    discard(collection)
