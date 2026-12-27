"""Fixed-horizon stock selection within previously confirmed A-share sectors. Offline only."""

PROTOCOL = "60df8c36e5a1bed64200347f24ac2aba0f522128d0a6e1aac61e9f5a8473293f"
FORMAT = "qp.leaders.v1"
BOOKS = ("A", "M", "L", "R", "F")
CASES = ("standard", "double", "adverse", "late", "partial")
HOLD = 20
SLOTS = 3
SEATS = 3
MIN_MEMBERS = 8
MIN_AMOUNT = 20_000_000
RANDOM_BOOKS = 999
HORIZONS = (5, 10, 20)
