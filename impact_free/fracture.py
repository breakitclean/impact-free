# SPDX-License-Identifier: GPL-3.0-or-later
"""Cuts a closed mesh into Voronoi pieces, packed around the hit."""
import random
from dataclasses import dataclass, field

import bmesh
import bpy
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

VOLUME_TOLERANCE = 0.02      # allowed gap between the object and the sum of its pieces
CLUSTER_SHARE = 0.7          # share of the pieces placed around the hit
MIN_PIECE_VOLUME = 1e-5      # share of the total volume under which a splinter is dropped


class ImpactError(Exception):
    """A problem explained to the user, without a traceback."""


@dataclass
class Piece:
    mesh: bpy.types.Mesh      # vertices centred on the origin of the piece
    origin: Vector            # position of that centre in the object's space
    volume: float
    cell: int
    faces: dict = field(default_factory=dict)  # neighbouring cell -> box of the shared face


def mesh_volume(mesh):
    bm = bmesh.new()
    bm.from_mesh(mesh)
    volume = bm.calc_volume(signed=True)
    bm.free()
    return volume


def check_closed(mesh, name):
    """An open mesh has no inside: refuse it rather than give a wrong result."""
    bm = bmesh.new()
    bm.from_mesh(mesh)
    try:
        if not bm.faces:
            raise ImpactError(f'"{name}" has no faces to break.')
        if any(not e.is_manifold for e in bm.edges):
            raise ImpactError(f'"{name}" is not a closed volume. Fill its holes or add a Solidify modifier.')
        volume = bm.calc_volume(signed=True)
        if abs(volume) < 1e-9:
            raise ImpactError(f'"{name}" has no thickness. Add a Solidify modifier.')
        if volume < 0:
            bmesh.ops.reverse_faces(bm, faces=bm.faces)
            bm.to_mesh(mesh)
    finally:
        bm.free()


def inside(tree, point):
    """Parity of the crossings in three directions, by majority."""
    votes = 0
    for axis in (Vector((1, .013, .007)), Vector((.011, 1, .017)), Vector((.019, .005, 1))):
        direction, start, hits = axis.normalized(), point.copy(), 0
        while hits < 200:
            location, _, _, _ = tree.ray_cast(start, direction)
            if location is None:
                break
            hits += 1
            start = location + direction * 1e-5
        votes += hits % 2
    return votes >= 2


def seed_points(mesh, hits, radius, count, seed):
    """Cell seeds: packed along the hit, sparse elsewhere."""
    rng = random.Random(seed)
    tree = BVHTree.FromPolygons([v.co for v in mesh.vertices], [p.vertices for p in mesh.polygons])
    low = Vector([min(v.co[i] for v in mesh.vertices) for i in range(3)])
    high = Vector([max(v.co[i] for v in mesh.vertices) for i in range(3)])
    size = high - low
    thin = min(range(3), key=lambda i: size[i])
    points, tries = [], 0
    while len(points) < count and tries < count * 400:
        tries += 1
        if len(points) < count * CLUSTER_SHARE and tries < count * 200:
            point = rng.choice(hits) + Vector([rng.gauss(0, radius * .75) for _ in range(3)])
            if size[thin] < radius:
                point[thin] = rng.uniform(low[thin], high[thin])
        else:
            point = Vector([rng.uniform(low[i], high[i]) for i in range(3)])
        if inside(tree, point):
            points.append(point)
    if len(points) < 2:
        raise ImpactError("Could not place fragments inside the object. Is its scale extremely small?")
    metric = Vector((1, 1, 1))
    return points, metric, low, high


def _cells(points, metric, low, high, inside_index):
    """Convex cells: the box is trimmed by the middle plane of every neighbour."""
    scaled = [Vector([p[i] * metric[i] for i in range(3)]) for p in points]
    margin = (high - low) * .02 + Vector((1e-3,) * 3)
    box = Matrix.LocRotScale((low + high) / 2, None, high - low + margin * 2)
    result = []
    for i, point in enumerate(points):
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=1, matrix=box)
        planes = {}
        order = sorted((j for j in range(len(points)) if j != i),
                       key=lambda j: (scaled[j] - scaled[i]).length_squared)
        for j in order:
            reach = max((Vector([v.co[k] * metric[k] for k in range(3)]) - scaled[i]).length for v in bm.verts)
            gap = scaled[j] - scaled[i]
            if gap.length > reach * 2:
                break
            if gap.length < 1e-9:
                continue
            normal = Vector([gap[k] * metric[k] for k in range(3)])
            middle = (scaled[i] + scaled[j]) / 2
            offset = gap.dot(middle) / normal.length
            normal.normalize()
            cut = bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:],
                                         plane_co=normal * offset, plane_no=normal, clear_outer=True)
            edges = [g for g in cut["geom_cut"] if isinstance(g, bmesh.types.BMEdge)]
            if len(edges) >= 3:
                bmesh.ops.contextual_create(bm, geom=edges)
                planes[j] = (normal.copy(), offset)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        for face in bm.faces:
            face.material_index = inside_index
            face.smooth = False
        mesh = bpy.data.meshes.new("impact_cell")
        bm.to_mesh(mesh)
        bm.free()
        result.append((mesh, planes))
    return result


def canonical(mesh):
    """Sorted vertices: Blender's boolean may return them in a different order each time."""
    return [Vector(p) for p in sorted({tuple(v.co) for v in mesh.vertices})]


def _split_islands(mesh):
    """A cell can cut a hollow object into several parts: each one becomes a piece."""
    bm = bmesh.new()
    bm.from_mesh(mesh)
    left, islands = set(bm.verts), []
    for start in sorted(bm.verts, key=lambda v: tuple(v.co)):
        if start not in left:
            continue
        left.remove(start)
        stack, island = [start], set()
        while stack:
            vert = stack.pop()
            island.add(vert)
            for edge in vert.link_edges:
                other = edge.other_vert(vert)
                if other in left:
                    left.remove(other)
                    stack.append(other)
        islands.append(island)
    if len(islands) <= 1:
        bm.free()
        return [mesh]
    parts = []
    for island in islands:
        ids = {v.index for v in island}
        copy = bmesh.new()
        copy.from_mesh(mesh)
        bmesh.ops.delete(copy, geom=[v for v in copy.verts if v.index not in ids], context="VERTS")
        part = mesh.copy()
        copy.to_mesh(part)
        copy.free()
        parts.append(part)
    bm.free()
    bpy.data.meshes.remove(mesh)
    return parts


def _shared_faces(mesh, planes, inside_index, scale):
    """Inner faces of the piece, by neighbouring cell: they tell which piece holds which."""
    found = {}
    for polygon in mesh.polygons:
        if polygon.material_index != inside_index:
            continue
        for j, (normal, offset) in planes.items():
            if polygon.normal.dot(normal) > .999 and abs(polygon.center.dot(normal) - offset) < scale * 1e-4:
                corners = [mesh.vertices[k].co for k in polygon.vertices]
                low = Vector([min(c[a] for c in corners) for a in range(3)])
                high = Vector([max(c[a] for c in corners) for a in range(3)])
                if j in found:
                    low = Vector(map(min, low, found[j][0]))
                    high = Vector(map(max, high, found[j][1]))
                found[j] = (low, high)
                break
    return found


def fracture(mesh, scene, hits, radius, count, seed, inside_material):
    """Cuts `mesh` and returns its pieces. `scene` is the scratch scene."""
    materials = list(mesh.materials) or [None]
    inside_index = len(materials)
    points, metric, low, high = seed_points(mesh, hits, radius, count, seed)
    whole = bpy.data.objects.new("impact_whole", mesh)
    scene.collection.objects.link(whole)
    whole.hide_render = True
    cells, objects, pieces = _cells(points, metric, low, high, inside_index), [], []
    try:
        for cell_mesh, _ in cells:
            for slot in materials + [inside_material]:
                cell_mesh.materials.append(slot)
            cell = bpy.data.objects.new("impact_cell", cell_mesh)
            modifier = cell.modifiers.new("cut", "BOOLEAN")
            modifier.operation, modifier.solver, modifier.object = "INTERSECT", "MANIFOLD", whole
            scene.collection.objects.link(cell)
            objects.append(cell)
        layer = scene.view_layers[0]
        layer.update()
        graph = layer.depsgraph
        total = mesh_volume(mesh)
        for index, cell in enumerate(objects):
            cut = bpy.data.meshes.new_from_object(cell.evaluated_get(graph), preserve_all_data_layers=True,
                                                  depsgraph=graph)
            for part in _split_islands(cut):
                volume = mesh_volume(part) if part.polygons else 0
                if volume < total * MIN_PIECE_VOLUME:
                    bpy.data.meshes.remove(part)
                    continue
                faces = _shared_faces(part, cells[index][1], inside_index, (high - low).length)
                points = canonical(part)
                origin = sum(points, Vector()) / len(points)
                part.transform(Matrix.Translation(-origin))
                # Without this, a "Generated" texture would refit to each piece and jump at the hit.
                part.use_auto_texspace = False
                part.texspace_location = (low + high) / 2 - origin
                part.texspace_size = [max((high[a] - low[a]) / 2, 1e-6) for a in range(3)]
                pieces.append(Piece(part, origin, volume, index, faces))
        found = sum(p.volume for p in pieces)
        if abs(found - total) > total * VOLUME_TOLERANCE:
            for piece in pieces:
                bpy.data.meshes.remove(piece.mesh)
            raise ImpactError("This shape could not be cut cleanly. Check for self-intersections or inner faces.")
    finally:
        for cell in objects:
            data = cell.data
            bpy.data.objects.remove(cell)
            bpy.data.meshes.remove(data)
        for cell_mesh, _ in cells[len(objects):]:
            bpy.data.meshes.remove(cell_mesh)
        bpy.data.objects.remove(whole)
    return pieces


def bonds(pieces, scale):
    """Pairs of pieces that touch through a shared face."""
    slack, by_cell, result = Vector((scale * 1e-4,) * 3), {}, {i: set() for i in range(len(pieces))}
    for i, piece in enumerate(pieces):
        by_cell.setdefault(piece.cell, []).append(i)
    for i, piece in enumerate(pieces):
        for neighbour, (low, high) in piece.faces.items():
            for k in by_cell.get(neighbour, ()):
                other = pieces[k].faces.get(piece.cell)
                if other and all(low[a] - slack[a] <= other[1][a] and other[0][a] <= high[a] + slack[a] for a in range(3)):
                    result[i].add(k)
                    result[k].add(i)
    return result
