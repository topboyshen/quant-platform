"""Produce a private archive and a single aggregate file for the research site."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from research.etf_capture.engine import check
from research.etf_capture.sources import digest

from .generate import generate


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("inputs", "drivers", "output"):
        p.add_argument(name, type=Path)
    args = p.parse_args()
    check(
        not args.output.exists() and not args.output.is_symlink(),
        "use a new output folder",
    )
    with TemporaryDirectory(dir=args.output.parent) as temp:
        folder = Path(temp) / "replay"
        folder.mkdir(mode=0o700)
        doc = generate(args.inputs, args.drivers, folder)
        raw = json.dumps(
            doc, allow_nan=False, ensure_ascii=False, separators=(",", ":")
        ).encode()
        (folder / "durability.json").write_bytes(raw)
        manifest = "".join(
            f"{digest(f.read_bytes())}  {f.name}\n" for f in sorted(folder.iterdir())
        )
        (folder / "SHA256SUMS").write_text(manifest, encoding="utf-8")
        folder.rename(args.output)
        print(
            digest(raw),
            "durability.json",
            len(raw),
            "bytes",
            len(manifest.splitlines()),
            "files",
        )


if __name__ == "__main__":
    main()
