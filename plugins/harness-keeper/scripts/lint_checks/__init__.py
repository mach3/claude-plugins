"""The lint checks, in the order they run and appear in coverage."""
from . import drift, mcp, permissions, similarity, syntax

REGISTRY = [
    ("S1", syntax.s1),
    ("S2", syntax.s2),
    ("S3", syntax.s3),
    ("S4", syntax.s4),
    ("S5", syntax.s5),
    ("D1", drift.d1),
    ("D2", drift.d2),
    ("D3", drift.d3),
    ("P1", permissions.p1),
    ("P2", permissions.p2),
    ("P5", permissions.p5),
    ("P6", permissions.p6),
    ("P7", permissions.p7),
    ("M1", mcp.m1),
    ("M2", mcp.m2),
    ("M3", mcp.m3),
    ("C13", similarity.c13),
]
