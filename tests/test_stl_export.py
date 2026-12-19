import struct

from fabrouter_client import stl_export


def test_cube_triangles_count():
    assert len(stl_export.cube_triangles(10.0)) == 12


def test_cube_normals_point_outward():
    # For a cube centred on the origin, each face's outward normal should
    # point away from the centroid, i.e. dot(normal, face_centroid) > 0.
    for a, b, c in stl_export.cube_triangles(10.0):
        normal = stl_export.face_normal(a, b, c)
        centroid = tuple((a[i] + b[i] + c[i]) / 3.0 for i in range(3))
        dot = sum(n * p for n, p in zip(normal, centroid))
        assert dot > 0, f"triangle {a, b, c} has an inward-facing normal"


def test_write_binary_stl_header_and_count():
    triangles = stl_export.cube_triangles(10.0)
    data = stl_export.write_binary_stl(triangles)
    assert len(data) == 80 + 4 + 50 * len(triangles)
    header = data[:80]
    assert header.startswith(stl_export.STL_HEADER)
    (count,) = struct.unpack_from("<I", data, 80)
    assert count == len(triangles)


def test_write_binary_stl_roundtrip_vertices():
    triangles = stl_export.cube_triangles(2.0)
    data = stl_export.write_binary_stl(triangles)
    offset = 84
    parsed = []
    for _ in range(len(triangles)):
        _normal = struct.unpack_from("<3f", data, offset)
        offset += 12
        verts = []
        for _ in range(3):
            verts.append(struct.unpack_from("<3f", data, offset))
            offset += 12
        offset += 2  # attribute byte count
        parsed.append(tuple(verts))
    assert len(parsed) == len(triangles)
    # every parsed vertex must be one of the cube's 8 corners (+-1.0 each axis)
    for tri in parsed:
        for v in tri:
            for c in v:
                assert abs(abs(c) - 1.0) < 1e-6


def test_make_cube_stl_bytes_closed_mesh_size():
    data = stl_export.make_cube_stl_bytes(5.0)
    assert len(data) == 80 + 4 + 50 * 12
    assert len(data) < 1024  # tiny, nowhere near FabRouter's 3 MB limit


def test_apply_matrix4_identity():
    identity = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
    assert stl_export.apply_matrix4(identity, (1.0, 2.0, 3.0)) == (1.0, 2.0, 3.0)


def test_apply_matrix4_translation():
    translate = [[1, 0, 0, 10], [0, 1, 0, -5], [0, 0, 1, 0], [0, 0, 0, 1]]
    result = stl_export.apply_matrix4(translate, (0.0, 0.0, 0.0))
    assert result == (10.0, -5.0, 0.0)


def test_mesh_to_world_triangles_with_translation():
    vertices = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)]
    indices = [(0, 1, 2)]
    translate = [[1, 0, 0, 100], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
    world = stl_export.mesh_to_world_triangles(vertices, indices, translate)
    assert world == [((100.0, 0.0, 0.0), (101.0, 0.0, 0.0), (100.0, 1.0, 0.0))]


def test_mesh_to_world_triangles_no_matrix_keeps_local_coords():
    vertices = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)]
    indices = [(0, 1, 2)]
    world = stl_export.mesh_to_world_triangles(vertices, indices, None)
    assert world == [tuple(vertices)]
