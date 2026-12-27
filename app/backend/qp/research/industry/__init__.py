"""Reconstruct dated sector breadth and research fixed-exposure ETF baskets offline."""

PROTOCOL = "cb33db3d2603df42767609b32a6b56bebc9366e403f43a15400e23085d93f020"
GROUPS = {
    "06": ("515220", "煤炭"),
    "09+32": ("512400", "有色"),
    "15": ("512690", "酒饮"),
    "26": ("159870", "化工"),
    "27": ("512010", "医药"),
    "44": ("159611", "电力"),
    "66": ("512800", "银行"),
    "67": ("512000", "证券"),
    "70": ("512200", "地产"),
}
BY_CODE = {code: group for group, (code, _) in GROUPS.items()}
BOOKS = ("D", "P", "R", "E", "V")
CASES = ("standard", "double", "adverse", "late", "partial")
BANDS = {"recent": ("2024-03-01", "2026-11-13"), "early": ("2020-01-02", "2022-10-31")}
