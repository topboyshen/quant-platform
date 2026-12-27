"""Historical persistence signals and a cash-matched falsification study. Never routes orders."""

PROTOCOL = "d86e6badb7ae37dc29f1b6840259fae3a9f7624eec4d38b3eb7f40ba0d9103ae"
FORMAT = "qp.persistence.v1"
BOOKS = ("P", "A", "S", "X", "D", "E", "M", "F")
CASES = ("standard", "double", "adverse", "late", "partial", "lag_all")
RANDOM_PATHS = 999
REVIEW = 5
MIN_PEERS = 8
HORIZONS = ((0, 5), (0, 10), (0, 20), (5, 15))
