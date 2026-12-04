"""
LINE Sticker Sheet Processor (Multi-Set, 6x4 Grid -> 24 Stickers + main.png + tab.png + ZIP)

Folder layout:
  sheets/<set_name>.(jpg|png)       -> Input sticker sheets
  output_line/<set_name>/           -> Output LINE-ready PNGs (never overwrites other sets)
    - 01.png .. 24.png : 370 x 320 px (10 px padding)
    - main.png         : 240 x 240 px (10 px padding, from sticker 01)
    - tab.png          :  96 x  74 px ( 4 px padding, from sticker 01)
  output_zip/<set_name>_upload.zip  -> Upload-ready ZIPs (26 flat PNGs inside, <= 60 MB)

Usage:
  # Process all NEW sheets inside sheets/ and create missing ZIPs
  python process_stickers.py

  # Re-process all sheets inside sheets/ (overwrite existing sets & ZIPs)
  python process_stickers.py --force

  # Only create/refresh ZIP files from existing output_line/ folders
  python process_stickers.py --zip-only
  python process_stickers.py --zip-only --name set01_chubby_puppy

  # Process a single specific sheet into its own folder + ZIP
  python process_stickers.py sheets\\set02_alien_bunny.jpg
  python process_stickers.py path\\to\\my_sheet.png --name my_custom_set
"""

from __future__ import annotations

import argparse
from collections import deque
from pathlib import Path
import zipfile
import numpy as np
from PIL import Image

# --- Configuration ---
BASE_DIR = Path(__file__).resolve().parent
SHEETS_DIR = BASE_DIR / "sheets"
OUTPUT_ROOT = BASE_DIR / "output_line"
ZIP_OUTPUT_DIR = BASE_DIR / "output_zip"

SUPPORTED_EXTS = {".png", ".jpg", ".jpeg", ".webp"}

GRID_COLS = 6
GRID_ROWS = 4

# Flood-fill background removal settings
BG_TOLERANCE = 38          # Distance from pure white (255, 255, 255) for flood-fill
BG_SATURATION_MAX = 14     # Max RGB channel spread for background (protects pale cream/pastel fills)
FEATHER_TOLERANCE = 72     # Soft edge cleanup for JPEG anti-aliasing right on border

# White stroke settings (in pixels at target output size)
STICKER_STROKE_PX = 4.5
MAIN_STROKE_PX = 3.5
TAB_STROKE_PX = 2.0

# LINE Creators Market specifications
STICKER_SIZE = (370, 320)
STICKER_PADDING = 10

MAIN_SIZE = (240, 240)
MAIN_PADDING = 10

TAB_SIZE = (96, 74)
TAB_PADDING = 4

# LINE Creators Market ZIP upload limit
MAX_ZIP_SIZE_MB = 60
MAX_ZIP_SIZE_BYTES = MAX_ZIP_SIZE_MB * 1024 * 1024


def _best_valley_midpoint(counts: np.ndarray, lo: int, hi: int, expected: int) -> int:
    """
    Find all contiguous runs of minimum-count pixels in counts[lo:hi],
    pick the widest contiguous run (ties broken by proximity to `expected`),
    and return its midpoint. Prevents averaging across disconnected gaps
    (such as gaps between letters or between a caption and a character).
    """
    window = counts[lo:hi]
    min_val = window.min()
    indices = np.where(window == min_val)[0] + lo

    runs: list[tuple[int, int]] = []
    start = prev = int(indices[0])
    for v in indices[1:]:
        iv = int(v)
        if iv == prev + 1:
            prev = iv
        else:
            runs.append((start, prev))
            start = prev = iv
    runs.append((start, prev))

    best_start, best_end = max(
        runs,
        key=lambda r: (r[1] - r[0] + 1, -abs(((r[0] + r[1]) // 2) - expected)),
    )
    return (best_start + best_end) // 2


def find_grid_splits(img_rgb: np.ndarray, cols: int, rows: int) -> tuple[list[int], list[list[int]]]:
    """
    Find optimal vertical and per-column horizontal split coordinates by locating
    the widest clean white valley near each expected 1/cols and 1/rows boundary.
    """
    h, w, _ = img_rgb.shape
    nonwhite = (img_rgb < 235).any(axis=2)

    col_counts = nonwhite.sum(axis=0)

    search_x = max(10, int(w / cols * 0.25))
    search_y = max(10, int(h / rows * 0.25))

    x_splits = [0]
    for i in range(1, cols):
        exp = int(round(w * i / cols))
        lo = max(1, exp - search_x)
        hi = min(w - 1, exp + search_x + 1)
        x_splits.append(_best_valley_midpoint(col_counts, lo, hi, exp))
    x_splits.append(w)

    y_splits_per_col: list[list[int]] = []
    for c in range(cols):
        sub_nonwhite = nonwhite[:, x_splits[c] : x_splits[c + 1]]
        sub_row_counts = sub_nonwhite.sum(axis=1)
        col_y = [0]
        for i in range(1, rows):
            exp = int(round(h * i / rows))
            lo = max(1, exp - search_y)
            hi = min(h - 1, exp + search_y + 1)
            col_y.append(_best_valley_midpoint(sub_row_counts, lo, hi, exp))
        col_y.append(h)
        y_splits_per_col.append(col_y)

    return x_splits, y_splits_per_col


def flood_fill_remove_white(cell_img: Image.Image, tolerance: int = BG_TOLERANCE) -> Image.Image:
    """
    Remove solid white background using 4-connected Flood-fill starting from a 2px
    synthetic white border around the cell so it reaches all outer background areas
    while preserving enclosed white regions (eyes, pillows, Thai letter loops, etc.)
    and pale tinted fills (cream skin, pastel shading) via saturation checking.
    """
    rgb = np.array(cell_img.convert("RGB"), dtype=np.int16)
    h, w, _ = rgb.shape

    pad = 2
    padded = np.full((h + 2 * pad, w + 2 * pad, 3), 255, dtype=np.int16)
    padded[pad : pad + h, pad : pad + w] = rgb
    ph, pw, _ = padded.shape

    diff = 255 - padded
    max_diff = diff.max(axis=2)
    sat = padded.max(axis=2) - padded.min(axis=2)
    is_near_white = (max_diff <= tolerance) & (sat <= BG_SATURATION_MAX)

    bg_mask = np.zeros((ph, pw), dtype=bool)
    queue: deque[tuple[int, int]] = deque()

    for x in range(pw):
        if is_near_white[0, x] and not bg_mask[0, x]:
            bg_mask[0, x] = True
            queue.append((0, x))
        if is_near_white[ph - 1, x] and not bg_mask[ph - 1, x]:
            bg_mask[ph - 1, x] = True
            queue.append((ph - 1, x))
    for y in range(1, ph - 1):
        if is_near_white[y, 0] and not bg_mask[y, 0]:
            bg_mask[y, 0] = True
            queue.append((y, 0))
        if is_near_white[y, pw - 1] and not bg_mask[y, pw - 1]:
            bg_mask[y, pw - 1] = True
            queue.append((y, pw - 1))

    while queue:
        cy, cx = queue.popleft()
        if cy > 0 and not bg_mask[cy - 1, cx] and is_near_white[cy - 1, cx]:
            bg_mask[cy - 1, cx] = True
            queue.append((cy - 1, cx))
        if cy + 1 < ph and not bg_mask[cy + 1, cx] and is_near_white[cy + 1, cx]:
            bg_mask[cy + 1, cx] = True
            queue.append((cy + 1, cx))
        if cx > 0 and not bg_mask[cy, cx - 1] and is_near_white[cy, cx - 1]:
            bg_mask[cy, cx - 1] = True
            queue.append((cy, cx - 1))
        if cx + 1 < pw and not bg_mask[cy, cx + 1] and is_near_white[cy, cx + 1]:
            bg_mask[cy, cx + 1] = True
            queue.append((cy, cx + 1))

    bg_inner = bg_mask[pad : pad + h, pad : pad + w]
    alpha = np.where(bg_inner, 0, 255).astype(np.uint8)

    touches_bg = np.zeros_like(bg_inner)
    touches_bg[1:, :] |= bg_inner[:-1, :]
    touches_bg[:-1, :] |= bg_inner[1:, :]
    touches_bg[:, 1:] |= bg_inner[:, :-1]
    touches_bg[:, :-1] |= bg_inner[:, 1:]
    edge_pixels = (~bg_inner) & touches_bg

    inner_max_diff = max_diff[pad : pad + h, pad : pad + w]
    inner_sat = rgb.max(axis=2) - rgb.min(axis=2)
    faint_edge = edge_pixels & (inner_max_diff <= FEATHER_TOLERANCE) & (inner_sat <= 25)
    if np.any(faint_edge):
        t = (inner_max_diff[faint_edge] - tolerance) / max(1, (FEATHER_TOLERANCE - tolerance))
        alpha[faint_edge] = np.clip(t * 255.0, 0, 255).astype(np.uint8)

    rgba = np.dstack([rgb.astype(np.uint8), alpha])
    return Image.fromarray(rgba, mode="RGBA")


def add_white_stroke(img_rgba: Image.Image, radius: float) -> Image.Image:
    """
    Add a smooth, circular anti-aliased white stroke of `radius` pixels around
    non-transparent regions of `img_rgba`.
    """
    if radius <= 0:
        return img_rgba

    pad = int(np.ceil(radius)) + 2
    w, h = img_rgba.size
    canvas = Image.new("RGBA", (w + 2 * pad, h + 2 * pad), (0, 0, 0, 0))
    canvas.paste(img_rgba, (pad, pad))

    arr = np.array(canvas, dtype=np.uint8)
    alpha_f = arr[:, :, 3].astype(np.float32) / 255.0
    ch, cw = alpha_f.shape

    max_r = int(np.ceil(radius + 1.0))
    stroke_alpha = np.zeros((ch, cw), dtype=np.float32)

    for dy in range(-max_r, max_r + 1):
        for dx in range(-max_r, max_r + 1):
            dist = float(np.hypot(dx, dy))
            if dist > radius + 1.0:
                continue
            weight = 1.0 if dist <= radius else max(0.0, (radius + 1.0) - dist)

            src_y0 = max(0, -dy)
            src_y1 = ch - max(0, dy)
            src_x0 = max(0, -dx)
            src_x1 = cw - max(0, dx)

            dst_y0 = max(0, dy)
            dst_y1 = ch - max(0, -dy)
            dst_x0 = max(0, dx)
            dst_x1 = cw - max(0, -dx)

            contrib = alpha_f[src_y0:src_y1, src_x0:src_x1] * weight
            np.maximum(
                stroke_alpha[dst_y0:dst_y1, dst_x0:dst_x1],
                contrib,
                out=stroke_alpha[dst_y0:dst_y1, dst_x0:dst_x1],
            )

    stroke_alpha = np.clip(stroke_alpha * 1.35, 0.0, 1.0)

    stroke_layer = np.zeros((ch, cw, 4), dtype=np.uint8)
    stroke_layer[:, :, 0] = 255
    stroke_layer[:, :, 1] = 255
    stroke_layer[:, :, 2] = 255
    stroke_layer[:, :, 3] = np.round(stroke_alpha * 255.0).astype(np.uint8)

    base = Image.fromarray(stroke_layer, mode="RGBA")
    return Image.alpha_composite(base, canvas)


def build_line_asset(
    fg_rgba: Image.Image,
    target_size: tuple[int, int],
    padding: int,
    stroke_px: float,
) -> Image.Image:
    """
    Crop foreground tightly, scale to fit inside target_size with padding + stroke room,
    apply crisp circular white stroke at target resolution, and center on transparent canvas.
    """
    bbox = fg_rgba.getbbox()
    if bbox is None:
        return Image.new("RGBA", target_size, (0, 0, 0, 0))

    cropped = fg_rgba.crop(bbox)
    tw, th = target_size
    stroke_margin = int(np.ceil(stroke_px)) + 1

    avail_w = max(1, tw - 2 * padding - 2 * stroke_margin)
    avail_h = max(1, th - 2 * padding - 2 * stroke_margin)

    cw, ch = cropped.size
    scale = min(avail_w / cw, avail_h / ch)
    new_w = max(1, int(round(cw * scale)))
    new_h = max(1, int(round(ch * scale)))

    resized = cropped.resize((new_w, new_h), Image.Resampling.LANCZOS)
    stroked = add_white_stroke(resized, radius=stroke_px)

    final_bbox = stroked.getbbox()
    if final_bbox is not None:
        stroked = stroked.crop(final_bbox)

    max_w = tw - 2 * padding
    max_h = th - 2 * padding
    sw, sh = stroked.size
    if sw > max_w or sh > max_h:
        fit_scale = min(max_w / sw, max_h / sh)
        stroked = stroked.resize(
            (max(1, int(round(sw * fit_scale))), max(1, int(round(sh * fit_scale)))),
            Image.Resampling.LANCZOS,
        )
        sw, sh = stroked.size

    canvas = Image.new("RGBA", target_size, (0, 0, 0, 0))
    offset_x = (tw - sw) // 2
    offset_y = (th - sh) // 2
    canvas.paste(stroked, (offset_x, offset_y), stroked)
    return canvas


def process_sheet(sheet_path: Path, out_dir: Path, cols: int = GRID_COLS, rows: int = GRID_ROWS) -> None:
    """Split a single sticker sheet into LINE-ready PNG files inside `out_dir`."""
    out_dir.mkdir(parents=True, exist_ok=True)

    sheet_img = Image.open(sheet_path).convert("RGB")
    sheet_arr = np.array(sheet_img)
    x_splits, y_splits_per_col = find_grid_splits(sheet_arr, cols, rows)
    total = cols * rows

    print(f"Input sheet : {sheet_path} ({sheet_img.width} x {sheet_img.height} px)")
    print(f"Output dir  : {out_dir}")
    print(f"Col splits  : {x_splits}")
    print(f"Row splits  : {y_splits_per_col}")
    print("-" * 60)

    first_fg: Image.Image | None = None
    index = 1

    for r in range(rows):
        for c in range(cols):
            x0, x1 = x_splits[c], x_splits[c + 1]
            y0, y1 = y_splits_per_col[c][r], y_splits_per_col[c][r + 1]
            cell = sheet_img.crop((x0, y0, x1, y1))

            fg = flood_fill_remove_white(cell, tolerance=BG_TOLERANCE)
            if index == 1:
                first_fg = fg

            sticker = build_line_asset(
                fg_rgba=fg,
                target_size=STICKER_SIZE,
                padding=STICKER_PADDING,
                stroke_px=STICKER_STROKE_PX,
            )

            out_path = out_dir / f"{index:02d}.png"
            sticker.save(out_path, format="PNG", optimize=True)
            print(
                f"[{index:02d}/{total}] Saved {out_path.name} "
                f"({sticker.width}x{sticker.height}) from cell ({x0},{y0})-({x1},{y1})"
            )
            index += 1

    if first_fg is not None:
        main_img = build_line_asset(
            fg_rgba=first_fg,
            target_size=MAIN_SIZE,
            padding=MAIN_PADDING,
            stroke_px=MAIN_STROKE_PX,
        )
        main_path = out_dir / "main.png"
        main_img.save(main_path, format="PNG", optimize=True)
        print(f"[MAIN ] Saved {main_path.name} ({main_img.width}x{main_img.height})")

        tab_img = build_line_asset(
            fg_rgba=first_fg,
            target_size=TAB_SIZE,
            padding=TAB_PADDING,
            stroke_px=TAB_STROKE_PX,
        )
        tab_path = out_dir / "tab.png"
        tab_img.save(tab_path, format="PNG", optimize=True)
        print(f"[TAB  ] Saved {tab_path.name} ({tab_img.width}x{tab_img.height})")

    print("-" * 60)
    print(f"Done! Created {total + 2} LINE-ready PNG files in: {out_dir}\n")


def create_sticker_zip(
    source_dir: Path,
    zip_path: Path,
    total_stickers: int = GRID_COLS * GRID_ROWS,
) -> Path:
    """
    Compress LINE-ready PNG files (01.png..NN.png, main.png, tab.png) from `source_dir`
    directly into the root of `zip_path` (no nested directories) and validate that the
    resulting ZIP does not exceed LINE's 60 MB size limit.
    """
    if not source_dir.exists():
        raise FileNotFoundError(f"ไม่พบโฟลเดอร์ต้นทางสำหรับบีบอัด: {source_dir}")

    expected_names = [f"{i:02d}.png" for i in range(1, total_stickers + 1)] + [
        "main.png",
        "tab.png",
    ]
    missing = [name for name in expected_names if not (source_dir / name).is_file()]
    if missing:
        raise FileNotFoundError(
            f"ไม่พบไฟล์ PNG ครบตามกำหนดใน {source_dir} "
            f"(ขาด {len(missing)} ไฟล์: {', '.join(missing)})"
        )

    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(
        zip_path, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=9
    ) as zf:
        for name in expected_names:
            file_path = source_dir / name
            # Store each PNG directly at the root of the ZIP archive (no nested folder)
            zf.write(file_path, arcname=name)

    zip_size_bytes = zip_path.stat().st_size
    zip_size_kb = zip_size_bytes / 1024
    zip_size_mb = zip_size_bytes / (1024 * 1024)

    if zip_size_bytes > MAX_ZIP_SIZE_BYTES:
        raise ValueError(
            f"ไฟล์ ZIP เกินขนาดสูงสุดตามเกณฑ์ของ LINE ({MAX_ZIP_SIZE_MB} MB): "
            f"{zip_path.name} มีขนาด {zip_size_mb:.2f} MB ({zip_size_bytes:,} bytes)"
        )

    print(
        f"[ZIP  ] สร้างไฟล์สำเร็จ: {zip_path.name} "
        f"({len(expected_names)} ไฟล์ PNG โดยตรง ไม่มีโฟลเดอร์ซ้อน)"
    )
    print(f"        ตำแหน่งไฟล์ : {zip_path}")
    print(
        f"        ขนาดไฟล์ ZIP: {zip_size_mb:.2f} MB ({zip_size_kb:,.1f} KB) "
        f"[ผ่านเกณฑ์ไม่เกิน {MAX_ZIP_SIZE_MB} MB ของ LINE]\n"
    )
    return zip_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Split 6x4 LINE sticker sheets into per-set folders and LINE-ready ZIP files."
    )
    parser.add_argument(
        "sheet",
        nargs="?",
        type=Path,
        help="Optional path to a specific sheet image. If omitted, processes all new sheets in sheets/.",
    )
    parser.add_argument(
        "--name",
        type=str,
        default=None,
        help="Custom set name inside output_line/ (used with a single sheet or --zip-only).",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite existing output subfolders and ZIP files when running in batch mode.",
    )
    parser.add_argument(
        "--zip-only",
        action="store_true",
        help="Skip image processing and only create ZIP files from existing folders in output_line/.",
    )
    parser.add_argument("--cols", type=int, default=GRID_COLS, help="Grid columns (default: 6)")
    parser.add_argument("--rows", type=int, default=GRID_ROWS, help="Grid rows (default: 4)")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    total_stickers = args.cols * args.rows

    if args.zip_only:
        if args.name:
            out_dir = OUTPUT_ROOT / args.name
            zip_path = ZIP_OUTPUT_DIR / f"{args.name}_upload.zip"
            create_sticker_zip(out_dir, zip_path, total_stickers=total_stickers)
            return

        if not OUTPUT_ROOT.exists():
            print(f"ไม่พบโฟลเดอร์ผลลัพธ์: {OUTPUT_ROOT}")
            return

        set_dirs = sorted(p for p in OUTPUT_ROOT.iterdir() if p.is_dir())
        if set_dirs:
            for out_dir in set_dirs:
                zip_path = ZIP_OUTPUT_DIR / f"{out_dir.name}_upload.zip"
                create_sticker_zip(out_dir, zip_path, total_stickers=total_stickers)
            print(f"Summary: created {len(set_dirs)} ZIP file(s).")
        elif any(OUTPUT_ROOT.glob("*.png")):
            zip_path = ZIP_OUTPUT_DIR / "stickers_upload.zip"
            create_sticker_zip(OUTPUT_ROOT, zip_path, total_stickers=total_stickers)
            print("Summary: created 1 ZIP file.")
        else:
            print(f"ไม่พบไฟล์สติ๊กเกอร์สำหรับบีบอัดใน {OUTPUT_ROOT}")
        return

    if args.sheet is not None:
        sheet_path = args.sheet.resolve()
        if not sheet_path.exists():
            raise FileNotFoundError(f"ไม่พบไฟล์ภาพ: {sheet_path}")
        set_name = args.name or sheet_path.stem
        out_dir = OUTPUT_ROOT / set_name
        process_sheet(sheet_path, out_dir, cols=args.cols, rows=args.rows)
        zip_path = ZIP_OUTPUT_DIR / f"{set_name}_upload.zip"
        create_sticker_zip(out_dir, zip_path, total_stickers=total_stickers)
        return

    SHEETS_DIR.mkdir(parents=True, exist_ok=True)
    sheet_files = sorted(
        p for p in SHEETS_DIR.iterdir() if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS
    )

    if not sheet_files:
        print(f"ไม่พบไฟล์ภาพในโฟลเดอร์ {SHEETS_DIR}")
        return

    processed = 0
    skipped = 0
    zipped = 0

    for sheet_path in sheet_files:
        set_name = sheet_path.stem
        out_dir = OUTPUT_ROOT / set_name
        zip_path = ZIP_OUTPUT_DIR / f"{set_name}_upload.zip"
        already_exists = out_dir.exists() and any(out_dir.glob("*.png"))
        if already_exists and not args.force:
            print(f"[SKIP] {set_name} -> {out_dir} (มีไฟล์อยู่แล้ว ใช้ --force หากต้องการสร้างทับ)")
            skipped += 1
            if not zip_path.exists():
                create_sticker_zip(out_dir, zip_path, total_stickers=total_stickers)
                zipped += 1
            continue

        process_sheet(sheet_path, out_dir, cols=args.cols, rows=args.rows)
        create_sticker_zip(out_dir, zip_path, total_stickers=total_stickers)
        processed += 1
        zipped += 1

    print(
        f"Summary: processed {processed} set(s), skipped {skipped} existing set(s), "
        f"created {zipped} ZIP file(s)."
    )


if __name__ == "__main__":
    main()
