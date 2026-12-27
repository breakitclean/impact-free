# SPDX-License-Identifier: GPL-3.0-or-later
"""Where and when the hit happens, then which pieces come loose."""
import math

from mathutils import Vector
from mathutils.bvhtree import BVHTree

from .fracture import ImpactError, canonical, inside

MAX_SUBSTEPS = 32


def rigid(matrix):
    """Location and rotation only: scale is already applied to the vertices."""
    location, rotation, _ = matrix.decompose()
    result = rotation.to_matrix().to_4x4()
    result.translation = location
    return result


def between(a, b, t):
    return a.lerp(b, t) if t else a


class Mover:
    """A rigid body: its vertices in local space, and its transform at every frame."""

    def __init__(self, mesh, track):
        self.points = [v.co.copy() for v in mesh.vertices]
        self.faces = [tuple(p.vertices) for p in mesh.polygons]
        self.tree = BVHTree.FromPolygons(self.points, self.faces)
        self.center = sum(self.points, Vector()) / len(self.points)
        self.radius = max((p - self.center).length for p in self.points)
        self.ends = [pick(self.points, key=lambda p: p[a]) for a in range(3) for pick in (min, max)]
        self.thin = min(self.ends[a * 2 + 1][a] - self.ends[a * 2][a] for a in range(3))
        self.track = track

    def at(self, frame, t=0.0):
        return between(self.track[frame], self.track.get(frame + 1, self.track[frame]), t)


def substeps(hitter, target, frame):
    """Enough steps that a fast or spinning hitter cannot jump over a thin wall."""
    if frame + 1 not in hitter.track:
        return 1
    before, after = (target.track[f].inverted() @ hitter.track[f] for f in (frame, frame + 1))
    travel = max((after @ p - before @ p).length for p in (hitter.center, *hitter.ends))
    stride = max(min(hitter.radius * .4, hitter.thin * .5), hitter.radius * .05, 1e-6)
    return max(1, min(MAX_SUBSTEPS, math.ceil(travel / stride)))


def find_hits(hitter, target, frames):
    """Hit points in the target's space, in order: [(frame, step, point)]."""
    hits = []
    for frame in frames:
        steps = substeps(hitter, target, frame)
        for step in range(steps):
            t = step / steps
            relative = target.at(frame, t).inverted() @ hitter.at(frame, t)
            if (relative @ hitter.center - target.center).length > hitter.radius + target.radius:
                continue
            moved = [relative @ p for p in hitter.points]
            pairs = BVHTree.FromPolygons(moved, hitter.faces).overlap(target.tree)
            if not pairs:
                if inside(target.tree, moved[0]):      # hitter fully inside the volume
                    hits.append((frame, step, relative @ hitter.center))
                continue
            touched = {a for a, _ in pairs}
            middle = Vector()
            for face in sorted(touched):       # fixed order: the same seed must give the same break
                corners = hitter.faces[face]
                middle += sum((moved[c] for c in corners), Vector()) / len(corners)
            nearest = target.tree.find_nearest(middle / len(touched))[0]
            hits.append((frame, step, nearest))
    return hits


def _held(alive, links, anchors):
    seen, stack = set(), [i for i in anchors if i in alive]
    while stack:
        i = stack.pop()
        if i not in seen:
            seen.add(i)
            stack.extend(k for k in links[i] if k in alive and k not in seen)
    return seen


def frame_anchors(pieces):
    """Pieces held by a frame: those along the four edges, like a window."""
    corners = [[p.origin + v.co for v in p.mesh.vertices] for p in pieces]
    low = Vector([min(c[a] for cs in corners for c in cs) for a in range(3)])
    high = Vector([max(c[a] for cs in corners for c in cs) for a in range(3)])
    size = high - low
    slack, thin = max(size) * .005, min(range(3), key=lambda a: size[a])
    sides = [a for a in range(3) if a != thin]
    return {i for i, cs in enumerate(corners)
            if any(c[a] < low[a] + slack or c[a] > high[a] - slack for c in cs for a in sides)}


def base_anchors(pieces, start):
    """Pieces resting at the lowest point, in world space."""
    heights = [min((start @ (p.origin + v.co)).z for v in p.mesh.vertices) for p in pieces]
    tops = [max((start @ (p.origin + v.co)).z for v in p.mesh.vertices) for p in pieces]
    limit = min(heights) + (max(tops) - min(heights)) * .005
    return {i for i, h in enumerate(heights) if h <= limit}


def release_frames(pieces, links, hitter, target, frames, reach, mode, contacts):
    """Frame at which each piece comes loose: struck by the hitter, or left without support.

    Outside the `contacts` moments (frame, step), passing close breaks nothing.
    """
    anchors = {"BASE": lambda: base_anchors(pieces, target.track[frames[0]]),
               "FRAME": lambda: frame_anchors(pieces), "NONE": set}[mode]()
    samples = [[p.origin] + [p.origin + v for v in corners[::max(1, len(corners) // 12)]]
               for p in pieces for corners in [canonical(p.mesh)]]
    alive, released = set(range(len(pieces))), {}
    for frame in frames:
        steps, struck = substeps(hitter, target, frame), set()
        for step in range(steps):
            if (frame, step) not in contacts:
                continue
            t = step / steps
            to_hitter = hitter.at(frame, t).inverted() @ target.at(frame, t)
            for i in alive - struck:
                if (to_hitter @ pieces[i].origin - hitter.center).length > hitter.radius + reach + target.radius:
                    continue
                for point in samples[i]:
                    if hitter.tree.find_nearest(to_hitter @ point, reach)[0] is not None:
                        struck.add(i)
                        break
        if not struck and not (mode == "NONE" and released and alive):
            continue
        alive -= struck
        loose = set(alive) if mode == "NONE" else alive - _held(alive, links, anchors)
        alive -= loose
        for i in struck | loose:
            released[i] = frame
    if not released:
        raise ImpactError("The hitter touches the object, but no fragment is close enough. Raise Reach.")
    return released
