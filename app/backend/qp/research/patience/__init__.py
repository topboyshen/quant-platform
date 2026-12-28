"""Historical time stops and opportunity costs on frozen sector baskets."""

from qp.research.rebound import RANDOM_PATHS as RANDOM_PATHS
from qp.research.restart import CASES as CASES

PROTOCOL = "24c94ccdae7835eefc4fd404bb3805ed5bf78a482acd5eecad4c717323a48825"
FORMAT = "qp.patience.v1"
BOOKS = ("R", "K", "L", "W", "X", "S", "A", "B", "U", "V")
GRID_CASES = ("standard", "double", "lag_all")
REUSE = ("R", "X", "V")
SIMPLE = ("K", "L", "W", "X", "U", "V")
WAIT = 5
