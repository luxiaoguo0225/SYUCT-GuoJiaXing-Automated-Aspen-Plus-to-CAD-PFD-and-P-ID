"""Route a rectilinear CAD run between fixed terminal coordinates."""

from collections import defaultdict
from heapq import heappop, heappush
from itertools import count
from math import inf, isclose


def orthogonal_route(start, finish, obstacles, *, clearance=3, turn_cost=24,
                     start_axis=None, finish_axis=None):
    """Return a short path outside rectangular CAD obstacles, or None.

    Axes are 0 for horizontal and 1 for vertical. Fixed nozzle stubs, valve
    gaps, and tees are supplied by the caller outside the routed interval.
    """
    if start == finish:
        return [start]
    boxes = [(a-clearance, b-clearance, c+clearance, d+clearance)
             for a, b, c, d in obstacles]

    def inside(x, y):
        return any(a < x < c and b < y < d for a, b, c, d in boxes)

    if inside(*start) or inside(*finish):
        return None
    xs = sorted({start[0], finish[0], *(v for a, _, c, _ in boxes for v in (a, c))})
    ys = sorted({start[1], finish[1], *(v for _, b, _, d in boxes for v in (b, d))})
    links = defaultdict(list)
    for axis, primary, secondary in ((0, xs, ys), (1, ys, xs)):
        for v in secondary:
            pts = [(u, v) if axis == 0 else (v, u) for u in primary]
            pts = [p for p in pts if not inside(*p)]
            for p, q in zip(pts, pts[1:]):
                if axis == 0:
                    clear = not any(b < v < d and p[0] < c and q[0] > a
                                    for a, b, c, d in boxes)
                else:
                    clear = not any(a < v < c and p[1] < d and q[1] > b
                                    for a, b, c, d in boxes)
                if clear:
                    length = q[axis] - p[axis]
                    links[p].append((q, axis, length))
                    links[q].append((p, axis, length))

    source = (start, None)
    parent = {}
    best = {source: 0}
    ids = count()
    agenda = [(0, next(ids), source)]
    while agenda:
        expense, _, state = heappop(agenda)
        if expense != best[state]:
            continue
        p, prior = state
        if p == finish:
            points = [p]
            while state in parent:
                state = parent[state]
                points.append(state[0])
            points.reverse()
            result = [points[0]]
            for a, b, c in zip(points, points[1:], points[2:]):
                if not any(isclose(a[i], b[i], abs_tol=1e-8)
                           and isclose(b[i], c[i], abs_tol=1e-8) for i in (0, 1)):
                    result.append(b)
            result.append(points[-1])
            return result
        for q, axis, length in links[p]:
            if (prior is None and start_axis is not None and axis != start_axis
                    or q == finish and finish_axis is not None and axis != finish_axis):
                continue
            candidate = expense + length + (turn_cost if prior not in (None, axis) else 0)
            entry = (q, axis)
            if candidate < best.get(entry, inf):
                best[entry] = candidate
                parent[entry] = state
                heappush(agenda, (candidate, next(ids), entry))
    return None
