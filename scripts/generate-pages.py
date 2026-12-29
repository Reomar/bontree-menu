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
from urllib.parse import quote


ROOT = Path(__file__).resolve().parent.parent
START = "    <!-- BEGIN GENERATED MENU PAGES -->"
END = "    <!-- END GENERATED MENU PAGES -->"
WIDTHS = (800, 1000, 1200, 1400, 1600, 1800, 2000)
SIZES = "(max-width: 1000px) 100vw, 1000px"


def run(command):
    subprocess.run(command, check=True, stdout=subprocess.DEVNULL)


def main_menu_assets(pdf):
    """Keep a small vector cover in the HTML and identify photo dividers."""
    import pymupdf
    from PIL import features

    if not features.check("avif"):
        raise SystemExit("The main menu requires Pillow with AVIF support")

    cover = None
    with pymupdf.open(pdf) as document:
        dividers = {page.number + 1 for page in document
                    if page.get_images() and len(page.get_text().strip()) < 40}
        first = document[0]
        if not first.get_images():
            svg = first.get_svg_image()
            if len(svg) < 48000:
                if shutil.which("svgo"):
                    svg = subprocess.run(
                        ["svgo", "--multipass", "--precision", "3", "-i", "-", "-o", "-"],
                        input=svg, capture_output=True, text=True, check=True
                    ).stdout.strip()
                uri = "data:image/svg+xml," + quote(svg, safe=" !'(),-./:;=_~")
                cover = (uri, 2000, round(2000 * first.rect.height / first.rect.width))
    return cover, dividers


def render_page(number, directory, pdf, widths, use_avif, divider):
    stem = directory / f"page-{number:02d}"
    run(["pdftoppm", "-f", str(number), "-l", str(number), "-singlefile",
         "-scale-to-x", "2000", "-scale-to-y", "-1", "-png", str(pdf), str(stem)])
    png = stem.with_suffix(".png")
    with png.open("rb") as image:
        header = image.read(24)
    if not header.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError(f"Could not read rendered page {number}")
    width, height = struct.unpack(">II", header[16:24])
    if use_avif:
        from PIL import Image

        with Image.open(png) as page:
            for target in widths:
                size = (target, round(height * target / width))
                resized = page.resize(size, Image.Resampling.LANCZOS)
                # Keep color detail around small text and prices.
                resized.save(directory / f"page-{number:02d}-{target}.avif",
                             quality=44 if divider else 48, speed=7, max_threads=2,
                             subsampling="4:2:0" if divider else "4:4:4")

    for target in widths:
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
    main_menu = site == ROOT
    image_version = f"{version}-v3" if main_menu else f"{version}-v2"
    cover, dividers = main_menu_assets(pdf) if main_menu else (None, set())
    widths = {n: WIDTHS[:4] if n in dividers else WIDTHS for n in range(1, count + 1)}
    first_image = 2 if cover else 1

    with tempfile.TemporaryDirectory(prefix="bontree-pages-") as temporary:
        directory = Path(temporary)
        def generate(number):
            return render_page(number, directory, pdf, widths[number], main_menu, number in dividers)

        with ThreadPoolExecutor(max_workers=3) as pool:
            dimensions = list(pool.map(generate, range(first_image, count + 1)))

        destination = site / "pages" / image_version
        destination.mkdir(parents=True, exist_ok=True)
        for image in directory.iterdir():
            shutil.move(str(image), destination / image.name)

    tags = []
    if cover:
        uri, width, height = cover
        tags.append(
            f'    <img class="page" data-page="1" src="{uri}" width="{width}" height="{height}" '
            f'alt="القائمة، الصفحة 1 من {count}" loading="eager">'
        )
    for number, (width, height) in enumerate(dimensions, first_image):
        stem = f"pages/{image_version}/page-{number:02d}"
        def srcset(extension):
            return ", ".join(f"{stem}-{target}.{extension} {target}w" for target in widths[number])

        loading = "eager" if number <= 2 else "lazy"
        priority = ' fetchpriority="high"' if number == first_image else ""
        image = (
            f'    <img class="page" data-page="{number}" src="{stem}-1000.webp" '
            f'srcset="{srcset("webp")}" '
            f'sizes="{SIZES}" width="{width}" height="{height}" '
            f'alt="القائمة، الصفحة {number} من {count}" loading="{loading}" decoding="async"{priority}>'
        )
        if main_menu:
            tags.extend([
                '    <picture>',
                f'      <source type="image/avif" srcset="{srcset("avif")}" sizes="{SIZES}">',
                '  ' + image,
                '    </picture>',
            ])
        else:
            tags.append(image)

    before, remainder = index.split(START, 1)
    _, after = remainder.split(END, 1)
    updated = before + START + "\n" + "\n".join(tags) + "\n" + END + after
    updated = re.sub(r"menu\.pdf\?v=[0-9a-f]+", f"menu.pdf?v={version}", updated)
    updated = re.sub(r"(?<=og\.jpg\?v=)[0-9a-f]+", version, updated)
    index_path.write_text(updated, encoding="utf-8")
    print(f"Generated {count} menu pages in pages/{image_version}/")


if __name__ == "__main__":
    main()
