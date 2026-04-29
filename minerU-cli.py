#!/usr/bin/env python3
"""MinerU 2.5 (MLX) — command-line document parser for Apple Silicon.

Streams a PDF or image through MinerU 2.5 on MLX and writes a single ZIP archive
containing the rendered Markdown, the JSON content list, the source pages, the
layout overlays and every cropped figure / chart referenced inline in the Markdown.

By default image / chart blocks are analysed and paratext (headers, footers, page
numbers) is dropped. Pass --no-image-analysis or --keep-paratext to opt out.
"""

from __future__ import annotations

import argparse
import io
import json
import sys
import time
import zipfile
from pathlib import Path

import fitz  # PyMuPDF
from PIL import Image, ImageDraw, ImageFont

from mineru_vl_utils import MinerUClient
from mineru_vl_utils.post_process.json2markdown import json2md

DEFAULT_MODEL = "mlx-community/MinerU2.5-2509-1.2B-bf16"
DEFAULT_DPI = 200

BLOCK_COLORS = {
    "text": "#1f77b4",
    "title": "#d62728",
    "list_item": "#1f77b4",
    "list": "#1f77b4",
    "table": "#2ca02c",
    "table_caption": "#2ca02c",
    "table_footnote": "#2ca02c",
    "equation": "#9467bd",
    "equation_block": "#9467bd",
    "image": "#ff7f0e",
    "image_block": "#ff7f0e",
    "image_caption": "#ff7f0e",
    "image_footnote": "#ff7f0e",
    "chart": "#8c564b",
    "code": "#17becf",
    "header": "#7f7f7f",
    "footer": "#7f7f7f",
    "page_number": "#7f7f7f",
    "page_footnote": "#7f7f7f",
    "aside_text": "#7f7f7f",
}

_IMAGE_BLOCK_TYPES = ("image", "chart")


def parse_page_range(spec: str, total: int) -> list[int]:
    """Parse "1-5, 8, 10-12" into a sorted, deduped, 0-indexed page list.
    An empty spec means "all pages". Out-of-range entries are ignored."""
    if not spec or not spec.strip():
        return list(range(total))
    pages: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, _, b = part.partition("-")
            try:
                start, end = int(a), int(b)
            except ValueError as exc:
                raise ValueError(f"Invalid range: '{part}'") from exc
            lo, hi = (start, end) if start <= end else (end, start)
            for p in range(lo, hi + 1):
                if 1 <= p <= total:
                    pages.add(p - 1)
        else:
            try:
                p = int(part)
            except ValueError as exc:
                raise ValueError(f"Invalid page: '{part}'") from exc
            if 1 <= p <= total:
                pages.add(p - 1)
    if not pages:
        raise ValueError("The selection contains no valid page.")
    return sorted(pages)


def render_pdf_page(doc: fitz.Document, index_0: int, dpi: int) -> Image.Image:
    zoom = dpi / 72.0
    pix = doc[index_0].get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def png_bytes(image: Image.Image) -> bytes:
    buf = io.BytesIO()
    image.save(buf, format="PNG", optimize=False)
    return buf.getvalue()


def draw_overlay(image: Image.Image, blocks) -> Image.Image:
    overlay = image.copy()
    draw = ImageDraw.Draw(overlay, "RGBA")
    w, h = overlay.size
    try:
        font = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial.ttf", 14)
    except Exception:
        font = ImageFont.load_default()
    for block in blocks:
        x1, y1, x2, y2 = block["bbox"]
        x1, y1, x2, y2 = int(x1 * w), int(y1 * h), int(x2 * w), int(y2 * h)
        color = BLOCK_COLORS.get(block["type"], "#444444")
        draw.rectangle([x1, y1, x2, y2], outline=color, width=2)
        label = block["type"]
        tw = draw.textlength(label, font=font)
        draw.rectangle([x1, max(0, y1 - 18), x1 + tw + 6, y1], fill=color)
        draw.text((x1 + 3, max(0, y1 - 17)), label, fill="white", font=font)
    return overlay


def extract_block_images(page: Image.Image, blocks, page_num: int,
                         dir_in_zip: str = "images",
                         min_size: int = 8) -> list[tuple[str, bytes]]:
    """Crop image / chart blocks from the source page. Returns a list of
    (path_in_zip, png_bytes) ready to be written into the archive, and prepends
    a Markdown image reference to each matched block's `content` so json2md
    surfaces the figure inline."""
    w, h = page.size
    out: list[tuple[str, bytes]] = []
    for j, block in enumerate(blocks):
        if block.get("type") not in _IMAGE_BLOCK_TYPES:
            continue
        x1, y1, x2, y2 = block["bbox"]
        box = (int(x1 * w), int(y1 * h), int(x2 * w), int(y2 * h))
        if box[2] - box[0] < min_size or box[3] - box[1] < min_size:
            continue
        crop = page.crop(box)
        rel_path = f"{dir_in_zip}/page_{page_num:03d}_block_{j + 1:02d}.png"
        out.append((rel_path, png_bytes(crop)))
        existing = (block.get("content") or "").strip()
        ref = f"![]({rel_path})"
        block["content"] = f"{ref}\n\n{existing}" if existing else ref
    return out


def iter_inputs(input_path: Path, pages_spec: str, dpi: int):
    """Yield (page_num, PIL.Image, total) one page at a time so big PDFs don't OOM."""
    suffix = input_path.suffix.lower()
    if suffix == ".pdf":
        with fitz.open(str(input_path)) as doc:
            indices = parse_page_range(pages_spec, len(doc))
            for i in indices:
                yield i + 1, render_pdf_page(doc, i, dpi), len(indices)
        return
    img = Image.open(str(input_path))
    if img.mode != "RGB":
        img = img.convert("RGB")
    yield 1, img, 1


def run(args: argparse.Namespace) -> Path:
    input_path: Path = args.input
    if not input_path.exists():
        raise SystemExit(f"Input not found: {input_path}")

    out_path: Path = args.output or input_path.with_suffix(".zip")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    stem = input_path.stem or "mineru_output"

    print(f"[mineru] loading model: {args.model}", flush=True)
    t0 = time.time()
    client = MinerUClient(
        backend="mlx-engine",
        model_path=str(args.model),
        image_analysis=not args.no_image_analysis,
        abandon_paratext=not args.keep_paratext,
    )
    print(f"[mineru] model ready in {time.time() - t0:.1f}s")
    print(f"[mineru] writing: {out_path}")

    md_parts: list[str] = []
    json_pages: list[list[dict]] = []
    n_done = 0
    t_start = time.time()

    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for page_num, page, total in iter_inputs(input_path, args.pages, args.dpi):
            n_done += 1
            t = time.time()
            try:
                result = client.two_step_extract(page)
            except Exception as exc:
                print(f"[mineru] page {page_num}: ERROR {exc}", file=sys.stderr)
                md_parts.append(f"## Page {page_num}\n\n_Error: {exc}_")
                json_pages.append([])
                zf.writestr(f"pages/page_{page_num:03d}.png", png_bytes(page))
                continue

            page_blocks = [dict(b) for b in result]
            page_block_images = extract_block_images(page, page_blocks, page_num)
            json_pages.append(page_blocks)
            page_md = json2md(page_blocks)
            if page_md.strip():
                md_parts.append(f"## Page {page_num}\n\n{page_md}")

            zf.writestr(f"pages/page_{page_num:03d}.png", png_bytes(page))
            zf.writestr(f"layout/page_{page_num:03d}.png",
                        png_bytes(draw_overlay(page, result)))
            for path, data in page_block_images:
                zf.writestr(path, data)

            print(f"[mineru] page {page_num} ({n_done}/{total}) — "
                  f"{len(page_blocks)} blocks, {len(page_block_images)} image(s) "
                  f"in {time.time() - t:.1f}s", flush=True)

        full_md = "\n\n".join(md_parts) if md_parts else "_(empty)_"
        zf.writestr(f"{stem}.md", full_md)
        zf.writestr(f"{stem}_content_list.json",
                    json.dumps(json_pages, ensure_ascii=False, indent=2))

    elapsed = time.time() - t_start
    avg = elapsed / max(n_done, 1)
    print(f"[mineru] done: {n_done} page(s) in {elapsed:.1f}s "
          f"({avg:.1f}s/page) → {out_path}")
    return out_path


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Convert a PDF or image with MinerU 2.5 (MLX) into a ZIP "
                    "archive containing Markdown, extracted figures, JSON and "
                    "layout overlays.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    ap.add_argument("input", type=Path, help="Input PDF or image.")
    ap.add_argument("-o", "--output", type=Path, default=None,
                    help="Output ZIP path (default: <input>.zip next to the input).")
    ap.add_argument("-p", "--pages", default="",
                    help='Page range, e.g. "1-50, 60-80". Empty = all pages.')
    ap.add_argument("--dpi", type=int, default=DEFAULT_DPI,
                    help="PDF rendering DPI.")
    ap.add_argument("--model", type=str, default=DEFAULT_MODEL,
                    help="MLX model: a Hugging Face repo id (auto-downloaded on "
                         "first run) or a local directory.")
    ap.add_argument("--no-image-analysis", action="store_true",
                    help="Disable analysis of image / chart blocks.")
    ap.add_argument("--keep-paratext", action="store_true",
                    help="Keep headers / footers / page numbers in the output.")
    args = ap.parse_args()

    try:
        run(args)
    except KeyboardInterrupt:
        print("\n[mineru] interrupted", file=sys.stderr)
        sys.exit(130)


if __name__ == "__main__":
    main()
