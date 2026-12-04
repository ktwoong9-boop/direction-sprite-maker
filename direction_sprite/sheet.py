"""Slice a generated sheet and optionally knock out a flat edge background."""

from __future__ import annotations

from collections import deque
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps

from direction_sprite.layout import Direction, directions_for, grid_shape

MAX_REFERENCE_EDGE = 1280


def prepare_reference(path: Path) -> tuple[bytes, str]:
    """Resize a user image so the edit request stays within API limits."""
    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source)
        image = image.convert("RGBA")
        resample = (
            Image.Resampling.NEAREST
            if max(image.size) <= 256
            else Image.Resampling.LANCZOS
        )
        image.thumbnail((MAX_REFERENCE_EDGE, MAX_REFERENCE_EDGE), resample)
        buffer = BytesIO()
        image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue(), "image/png"


def slice_equal_grid(image: Image.Image, cols: int, rows: int) -> list[Image.Image]:
    """Cut an image into equal cells, row by row from the top left."""
    fitted = _fit_grid(image.convert("RGBA"), cols, rows)
    cell_w = fitted.width // cols
    cell_h = fitted.height // rows
    frames: list[Image.Image] = []
    for row in range(rows):
        for col in range(cols):
            left = col * cell_w
            top = row * cell_h
            frames.append(fitted.crop((left, top, left + cell_w, top + cell_h)))
    return frames


def slice_walk_cycle(image: Image.Image) -> list[Image.Image]:
    """Four walk phases. A wide image is one row; otherwise a 2×2 grid."""
    image = image.convert("RGBA")
    if image.width >= int(image.height * 1.5):
        frames = slice_equal_grid(image, 4, 1)
    else:
        frames = slice_equal_grid(image, 2, 2)
    if len(frames) != 4:
        raise ValueError("걷기 칸을 4개로 나누지 못했습니다.")
    return frames


def slice_sheet(image: Image.Image, count: int) -> list[tuple[Direction, Image.Image]]:
    cols, rows = grid_shape(count)
    fitted = _fit_grid(image.convert("RGBA"), cols, rows)
    cell_w = fitted.width // cols
    cell_h = fitted.height // rows
    frames: list[tuple[Direction, Image.Image]] = []
    for direction in directions_for(count):
        left = direction.col * cell_w
        top = direction.row * cell_h
        crop = fitted.crop((left, top, left + cell_w, top + cell_h))
        frames.append((direction, crop))
    return frames


def remove_edge_background(image: Image.Image, tolerance: int = 28) -> tuple[Image.Image, bool]:
    """Clear a flat color that touches the image border. Already-transparent corners are left alone."""
    rgba = image.convert("RGBA")
    width, height = rgba.size
    pixels = rgba.load()
    corners = (
        pixels[0, 0],
        pixels[width - 1, 0],
        pixels[0, height - 1],
        pixels[width - 1, height - 1],
    )
    if all(pixel[3] < 16 for pixel in corners):
        return rgba, False

    opaque = [pixel[:3] for pixel in corners if pixel[3] >= 16]
    if len(opaque) < 3:
        return rgba, False
    background = opaque[0]
    if any(_color_distance(color, background) > tolerance for color in opaque[1:]):
        return rgba, False

    visited = bytearray(width * height)
    queue: deque[tuple[int, int]] = deque()
    for x in range(width):
        queue.append((x, 0))
        queue.append((x, height - 1))
    for y in range(height):
        queue.append((0, y))
        queue.append((width - 1, y))

    changed = False
    while queue:
        x, y = queue.popleft()
        index = y * width + x
        if visited[index]:
            continue
        visited[index] = 1
        red, green, blue, alpha = pixels[x, y]
        if alpha >= 16 and _color_distance((red, green, blue), background) > tolerance:
            continue
        if alpha >= 16:
            pixels[x, y] = (red, green, blue, 0)
            changed = True
        for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
            if 0 <= nx < width and 0 <= ny < height and not visited[ny * width + nx]:
                queue.append((nx, ny))
    return rgba, changed


def _fit_grid(image: Image.Image, cols: int, rows: int) -> Image.Image:
    width = image.width - (image.width % cols)
    height = image.height - (image.height % rows)
    if width <= 0 or height <= 0:
        raise ValueError("생성된 이미지가 너무 작아 칸으로 나눌 수 없습니다.")
    if width != image.width or height != image.height:
        return image.crop((0, 0, width, height))
    return image


def _color_distance(left: tuple[int, int, int], right: tuple[int, int, int]) -> float:
    return (
        (left[0] - right[0]) ** 2
        + (left[1] - right[1]) ** 2
        + (left[2] - right[2]) ** 2
    ) ** 0.5
