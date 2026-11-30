"""Crossing or connected: arcs, dots, and junctions drawn by hand."""

from __future__ import annotations


import pytest

from graphical_rtl.junctions import branch_points


@pytest.mark.parametrize("paths,expect", [
    ([[(0, 0), (10, 0)], [(0, 0), (5, 0), (5, 9)]], [(5, 0)]),  # a T
    ([[(0, 0), (10, 0)], [(0, 0), (10, 0)]], []),  # the same way
    ([[(0, 0), (5, 0), (5, 9)], [(0, 0), (5, 0), (5, -9)]], [(5, 0)]),  # up and down
    ([[(0, 0), (5, 0), (5, 9)]], []),  # a bend
    ([[(0, 0), (5, 0), (5, 9)], [(0, 0), (8, 0), (8, 9)], [(0, 0), (20, 0)]], [(5, 0), (8, 0)]),
    ([[(0, 0), (10, 0)], [(5, -5), (5, 0), (5, 5)]], [(5, 0)]),  # a cross with a corner on it
    ([[(0, 0), (4, 0)], [(6, 0), (9, 0)]], []),
])
def test_branch_points(paths: list[list[tuple[float, float]]], expect: list[tuple[float, float]]) -> None:
    assert branch_points(paths) == expect
