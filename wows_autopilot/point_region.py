"""Exact planar candidate bounds; no clustering or probability assumptions."""
from math import hypot,isfinite


def convex_hull(points):
    points=sorted(set(tuple(p) for p in points))
    if any(len(p)!=2 or not all(isfinite(v) for v in p) for p in points):
        raise ValueError('finite planar points required')
    if len(points)<=1:return points
    def cross(a,b,c):return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
    def half(ordered):
        result=[]
        for p in ordered:
            while len(result)>=2 and cross(result[-2],result[-1],p)<=0:result.pop()
            result.append(p)
        return result
    return half(points)[:-1]+half(reversed(points))[:-1]


def diameter(points):
    hull=convex_hull(points)
    return max((hypot(a[0]-b[0],a[1]-b[1]) for a in hull for b in hull),default=0.)


def minimax_member_index(points):
    if not points:raise ValueError('candidate points required')
    hull=convex_hull(points)
    return min(range(len(points)),key=lambda i:max(hypot(points[i][0]-p[0],points[i][1]-p[1]) for p in hull))
