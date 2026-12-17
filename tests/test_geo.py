"""Tests for geographic helpers."""

import math

from cybertransit.geo import (
    distance_to_polyline_m,
    haversine_m,
    point_at_distance,
    polyline_length_m,
    project_onto_polyline,
)

# Two points on Zhongxiao Rd, ~800-900 m apart.
TAIPEI_MAIN = (25.0455, 121.5140)
SHANDAO = (25.0446, 121.5230)


def test_haversine_zero():
    assert haversine_m(TAIPEI_MAIN, TAIPEI_MAIN) == 0.0


def test_haversine_known_distance():
    d = haversine_m(TAIPEI_MAIN, SHANDAO)
    assert 850 < d < 1050  # roughly one block east


def test_polyline_length_matches_sum():
    line = [(0.0, 0.0), (0.0, 0.01), (0.0, 0.02)]
    total = polyline_length_m(line)
    seg = haversine_m((0.0, 0.0), (0.0, 0.01))
    assert math.isclose(total, 2 * seg, rel_tol=1e-6)


def test_point_on_polyline_has_tiny_cross_track():
    line = [(25.0, 121.5), (25.0, 121.6)]
    p = (25.0, 121.55)
    assert distance_to_polyline_m(p, line) < 1.0


def test_point_off_polyline_cross_track():
    line = [(25.0, 121.5), (25.0, 121.6)]
    p = (25.01, 121.55)  # ~1.1 km north of the line
    assert distance_to_polyline_m(p, line) > 900.0


def test_project_offset_and_point_at_distance_roundtrip():
    line = [(25.0, 121.5), (25.0, 121.6), (25.05, 121.6)]
    total = polyline_length_m(line)
    mid = point_at_distance(line, total / 2)
    offset, cross = project_onto_polyline(mid, line)
    assert cross < 1.0
    assert abs(offset - total / 2) < 1.0
