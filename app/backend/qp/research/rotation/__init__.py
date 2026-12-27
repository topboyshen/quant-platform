"""Offline, fixed-roster sector continuation and pullback study."""

PROTOCOL = "fdaeae9fa50944be200d51ac98ca443b03f68026a5e31681e6552be4082765aa"
FORMAT = "qp.rotation.v1"
BOOKS = ("R", "A", "G", "B", "H", "D", "E", "F")
CASES = ("standard", "double", "adverse", "delay", "review_all", "lag_all")
CONTROLS = ("within", "pullbacks")
STATES = ("continue", "fade", "split", "unknown")
RANDOM_PATHS = 999
