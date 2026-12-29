#!/usr/bin/env python3
"""Generate small, responsive images for the current menu PDF."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parent.parent
START = "    <!-- BEGIN GENERATED MENU PAGES -->"
END = "    <!-- END GENERATED MENU PAGES -->"
WIDTHS = (800, 1000, 1200, 1400, 1600, 1800, 2000)
IMAGE_VERSION = "v2"


def run(command):
    subprocess.run(command, check=True, stdout=subprocess.DEVNULL)


def render_page(number, directory, pdf):
    stem = directory / f"page-{number:02d}"
    run(["pdftoppm", "-f", str(number), "-l", str(number), "-singlefile",
         "-scale-to-x", "2000", "-scale-to-y", "-1", "-png", str(pdf), str(stem)])
    png = stem.with_suffix(".png")
    with png.open("rb") as image:
        header = image.read(24)
    if not header.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError(f"Could not read rendered page {number}")
    width, height = struct.unpack(">II", header[16:24])
    for target in WIDTHS:
        output = directory / f"page-{number:02d}-{target}.webp"
        command = ["cwebp", "-quiet", "-q", "75", "-m", "6"]
        if target != width:
            command += ["-resize", str(target), "0"]
        run(command + [str(png), "-o", str(output)])
    png.unlink()
    return width, height


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=Path("."),
                        help="menu directory relative to the repository root")
    site = (ROOT / parser.parse_args().directory).resolve()
    pdf = site / "menu.pdf"
    index_path = site / "index.html"

    for command in ("pdfinfo", "pdftoppm", "cwebp"):
        if not shutil.which(command):
            raise SystemExit(f"Missing required command: {command}")

    index = index_path.read_text(encoding="utf-8")
    if index.count(START) != 1 or index.count(END) != 1:
        raise SystemExit("Could not find the menu page markers in index.html")
    info = subprocess.run(["pdfinfo", str(pdf)], check=True, capture_output=True, text=True).stdout
    count_match = re.search(r"^Pages:\s+(\d+)\s*$", info, re.MULTILINE)
    if not count_match or int(count_match.group(1)) < 1:
        raise SystemExit("Could not determine the PDF page count")
    count = int(count_match.group(1))
    version = sha256(pdf.read_bytes()).hexdigest()[:12]
    image_version = f"{version}-{IMAGE_VERSION}"

    with tempfile.TemporaryDirectory(prefix="bontree-pages-") as temporary:
        directory = Path(temporary)
        with ThreadPoolExecutor(max_workers=3) as pool:
            dimensions = list(pool.map(lambda number: render_page(number, directory, pdf), range(1, count + 1)))

        destination = site / "pages" / image_version
        destination.mkdir(parents=True, exist_ok=True)
        for image in directory.glob("*.webp"):
            shutil.move(str(image), destination / image.name)

    tags = []
    for number, (width, height) in enumerate(dimensions, 1):
        stem = f"pages/{image_version}/page-{number:02d}"
        srcset = ", ".join(f"{stem}-{target}.webp {target}w" for target in WIDTHS)
        loading = "eager" if number <= 2 else "lazy"
        priority = ' fetchpriority="high"' if number == 1 else ""
        tags.append(
            f'    <img class="page" data-page="{number}" src="{stem}-1000.webp" '
            f'srcset="{srcset}" '
            f'sizes="(max-width: 1000px) 100vw, 1000px" width="{width}" height="{height}" '
            f'alt="القائمة، الصفحة {number} من {count}" loading="{loading}" decoding="async"{priority}>'
        )

    before, remainder = index.split(START, 1)
    _, after = remainder.split(END, 1)
    updated = before + START + "\n" + "\n".join(tags) + "\n" + END + after
    updated = re.sub(r"menu\.pdf\?v=[0-9a-f]+", f"menu.pdf?v={version}", updated)
    updated = re.sub(r"(?<=og\.jpg\?v=)[0-9a-f]+", version, updated)
    index_path.write_text(updated, encoding="utf-8")
    print(f"Generated {count} menu pages in pages/{image_version}/")


if __name__ == "__main__":
    main()
