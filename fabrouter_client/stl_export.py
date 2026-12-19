"""Write a binary STL file from a triangle soup -- pure stdlib (``struct`` only).

OrcaSlicer's documented plugin API (``orca.host`` module) exposes the current
model's geometry as ``ModelVolume.mesh()`` -> a ``TriangleMesh`` with
``vertices()``/``triangles()`` (vertex and index arrays, local to the
volume) plus ``ModelVolume.matrix()`` and ``ModelInstance.matrix()`` 4x4
transforms to place it in world space -- but the documented API does not
include a ready-made "export this mesh as STL/3MF" call. This module builds
the STL bytes directly from that vertex/triangle data instead, so it has no
dependency on an undocumented exporter.

Every function here takes plain Python sequences of floats (or anything
that iterates to 3 floats, including a numpy array row), so it works
whether or not numpy is available -- it never imports numpy itself.
"""

from __future__ import annotations

import struct
from typing import Iterable, Sequence

Point = Sequence[float]
Triangle = tuple[Point, Point, Point]

STL_HEADER = b"FabRouter OrcaSlicer plugin export"


def _sub(a: Point, b: Point) -> tuple[float, float, float]:
    return (
        float(a[0]) - float(b[0]),
        float(a[1]) - float(b[1]),
        float(a[2]) - float(b[2]),
    )


def _cross(
    u: tuple[float, float, float], v: tuple[float, float, float]
) -> tuple[float, float, float]:
    return (
        u[1] * v[2] - u[2] * v[1],
        u[2] * v[0] - u[0] * v[2],
        u[0] * v[1] - u[1] * v[0],
    )


def face_normal(a: Point, b: Point, c: Point) -> tuple[float, float, float]:
    """Unit normal of triangle (a, b, c); (0, 0, 0) for a degenerate triangle."""
    n = _cross(_sub(b, a), _sub(c, a))
    length = (n[0] * n[0] + n[1] * n[1] + n[2] * n[2]) ** 0.5
    if length == 0.0:
        return (0.0, 0.0, 0.0)
    return (n[0] / length, n[1] / length, n[2] / length)


def write_binary_stl(triangles: Iterable[Triangle]) -> bytes:
    """Build a binary STL file (world-space mm) from an iterable of
    ``((x, y, z), (x, y, z), (x, y, z))`` triangles.

    Binary STL layout: an 80-byte header, a little-endian ``uint32``
    triangle count, then 50 bytes per triangle (3 float32 normal, 3x3
    float32 vertices, 1 uint16 attribute byte count, always 0 here).
    """
    triangles = list(triangles)
    header = STL_HEADER.ljust(80, b"\0")[:80]
    body = bytearray()
    body += struct.pack("<I", len(triangles))
    for a, b, c in triangles:
        nx, ny, nz = face_normal(a, b, c)
        body += struct.pack("<3f", nx, ny, nz)
        for v in (a, b, c):
            body += struct.pack("<3f", float(v[0]), float(v[1]), float(v[2]))
        body += struct.pack("<H", 0)
    return bytes(header) + bytes(body)


def apply_matrix4(
    matrix: Sequence[Sequence[float]], point: Point
) -> tuple[float, float, float]:
    """Apply a 4x4 row-major transform (as OrcaSlicer's ``ModelVolume.matrix()``/
    ``ModelInstance.matrix()`` return, per the documented host API) to one point.
    """
    x, y, z = float(point[0]), float(point[1]), float(point[2])
    row = [
        matrix[0][0] * x + matrix[0][1] * y + matrix[0][2] * z + matrix[0][3],
        matrix[1][0] * x + matrix[1][1] * y + matrix[1][2] * z + matrix[1][3],
        matrix[2][0] * x + matrix[2][1] * y + matrix[2][2] * z + matrix[2][3],
    ]
    w = matrix[3][0] * x + matrix[3][1] * y + matrix[3][2] * z + matrix[3][3]
    if w not in (0.0, 1.0):
        row = [c / w for c in row]
    return (row[0], row[1], row[2])


def mesh_to_world_triangles(
    vertices: Sequence[Point],
    triangle_indices: Sequence[Sequence[int]],
    matrix: Sequence[Sequence[float]] | None = None,
) -> list[Triangle]:
    """Build world-space triangles from a ``TriangleMesh``'s local vertex
    array, its index array, and the combined volume*instance transform
    (pass ``None`` to keep local coordinates, e.g. for a part with no
    instance yet).
    """
    if matrix is None:
        world = [tuple(float(c) for c in v) for v in vertices]
    else:
        world = [apply_matrix4(matrix, v) for v in vertices]
    out: list[Triangle] = []
    for tri in triangle_indices:
        a, b, c = tri[0], tri[1], tri[2]
        out.append((world[a], world[b], world[c]))
    return out


def cube_triangles(size_mm: float = 10.0) -> list[Triangle]:
    """12 triangles forming a closed, outward-facing cube centred on the origin."""
    s = size_mm / 2.0
    p = [
        (-s, -s, -s),
        (s, -s, -s),
        (s, s, -s),
        (-s, s, -s),
        (-s, -s, s),
        (s, -s, s),
        (s, s, s),
        (-s, s, s),
    ]
    faces = [
        (0, 2, 1),
        (0, 3, 2),  # bottom, z = -s, normal -z
        (4, 5, 6),
        (4, 6, 7),  # top, z = +s, normal +z
        (0, 1, 5),
        (0, 5, 4),  # front, y = -s, normal -y
        (1, 2, 6),
        (1, 6, 5),  # right, x = +s, normal +x
        (2, 3, 7),
        (2, 7, 6),  # back, y = +s, normal +y
        (3, 0, 4),
        (3, 4, 7),  # left, x = -s, normal -x
    ]
    return [(p[a], p[b], p[c]) for a, b, c in faces]


def make_cube_stl_bytes(size_mm: float = 10.0) -> bytes:
    """A tiny, valid, closed-mesh binary STL cube -- used by tests and the
    opt-in live test so they don't depend on any external file.
    """
    return write_binary_stl(cube_triangles(size_mm))
