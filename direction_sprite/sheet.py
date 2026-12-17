"""Slice a generated sheet and optionally knock out a flat edge background."""

from __future__ import annotations

from collections import deque
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

from direction_sprite.layout import Direction, directions_for, grid_shape

MAX_REFERENCE_EDGE = 1280
# strength: (alpha below this is haze, outline pixels peeled, blob size kept relative to the largest)
CLEAN_LEVELS = {
    "light": (24, 0, 0.01),
    "normal": (48, 1, 0.03),
    "strong": (96, 2, 0.06),
}
CLEAN_LABELS = {"normal": "보통", "light": "약하게", "strong": "강하게"}
FRINGE_LIGHT = 205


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


def place_rgba(canvas: Image.Image, image: Image.Image, position: tuple[int, int]) -> None:
    """Copy pixels onto an empty transparent canvas.

    Passing the image as its own paste mask would multiply its alpha by itself,
    so every soft or slightly translucent pixel would fade and darken each time.
    """
    canvas.paste(image.convert("RGBA"), position)


def solidify_alpha(image: Image.Image, threshold: int = 192) -> Image.Image:
    """Make the painted body fully opaque. Only soft edges below the threshold stay translucent."""
    rgba = image.convert("RGBA")
    rgba.putalpha(rgba.getchannel("A").point(lambda value: 255 if value >= threshold else value))
    return rgba


def clean_sprite_sheet(
    image: Image.Image,
    *,
    remove_background: bool = True,
    tolerance: int = 28,
    strength: str = "normal",
) -> Image.Image:
    """Remove a flat backdrop, faint haze, light halos, and stray specks, then make the body opaque.

    AI sheets often arrive already transparent but sprinkled with nearly
    invisible pixels. Those smudges show up as gray boxes on some screens and
    also widen the bounding box used to align the feet.
    """
    rgba = image.convert("RGBA")
    if not remove_background:
        return rgba
    rgba, _changed = remove_edge_background(rgba, tolerance)
    haze, fringe, speck = CLEAN_LEVELS.get(strength, CLEAN_LEVELS["normal"])
    alpha = rgba.getchannel("A").point(lambda value: 0 if value < haze else value)
    for _ in range(fringe):
        alpha = _trim_fringe(rgba, alpha, haze * 2)
    alpha = _drop_specks(alpha, speck)
    rgba.putalpha(alpha)
    return solidify_alpha(rgba)


def _trim_fringe(rgba: Image.Image, alpha: Image.Image, soft: int) -> Image.Image:
    """Peel one pixel off the outline where it is light (a leftover backdrop) or barely visible."""
    mask = alpha.point(lambda value: 255 if value else 0)
    edge = ImageChops.subtract(mask, mask.filter(ImageFilter.MinFilter(3)))
    red, green, blue, _alpha = rgba.split()
    darkest = ImageChops.darker(red, ImageChops.darker(green, blue))
    light = darkest.point(lambda value: 255 if value >= FRINGE_LIGHT else 0)
    faint = alpha.point(lambda value: 255 if value < soft else 0)
    remove = ImageChops.multiply(edge, ImageChops.lighter(light, faint))
    return ImageChops.subtract(alpha, remove)


def _drop_specks(alpha: Image.Image, ratio: float) -> Image.Image:
    """Keep blobs that have a solid core and are not tiny next to the largest blob."""
    width, height = alpha.size
    small_size = (max(1, width // 2), max(1, height // 2))
    present = alpha.point(lambda value: 255 if value else 0).resize(small_size, Image.Resampling.BOX)
    solid = alpha.point(lambda value: 255 if value >= 192 else 0).resize(small_size, Image.Resampling.BOX)
    sw, sh = small_size
    filled = present.tobytes()
    core = solid.tobytes()
    labels = [0] * (sw * sh)
    sizes: list[int] = [0]
    cored: list[bool] = [False]
    for start in range(sw * sh):
        if not filled[start] or labels[start]:
            continue
        label = len(sizes)
        labels[start] = label
        stack = [start]
        size = 0
        has_core = False
        while stack:
            index = stack.pop()
            size += 1
            if core[index]:
                has_core = True
            x = index % sw
            y = index // sw
            for ny in (y - 1, y, y + 1):
                if ny < 0 or ny >= sh:
                    continue
                row = ny * sw
                for nx in (x - 1, x, x + 1):
                    if 0 <= nx < sw:
                        neighbor = row + nx
                        if filled[neighbor] and not labels[neighbor]:
                            labels[neighbor] = label
                            stack.append(neighbor)
        sizes.append(size)
        cored.append(has_core)
    if len(sizes) <= 1:
        return alpha
    largest = max(sizes)
    keep = bytes(
        255 if cored[label] and sizes[label] >= largest * ratio else 0 for label in range(len(sizes))
    )
    keep_small = Image.frombytes("L", small_size, bytes(keep[label] for label in labels))
    keep_mask = keep_small.resize((width, height), Image.Resampling.NEAREST).filter(ImageFilter.MaxFilter(3))
    return ImageChops.multiply(alpha, keep_mask)


def clear_edge_bleed(image: Image.Image, *, alpha_min: int = 16, margin: int | None = None) -> Image.Image:
    """Drop leftover bits from a neighboring cell near any outer edge.

    Keeps the main body (the largest opaque blob, preferring one near the center)
    and drops other blobs that touch a border or sit wholly in an edge margin.
    """
    rgba = image.convert("RGBA")
    width, height = rgba.size
    if width <= 2 or height <= 0:
        return rgba
    x_band = margin if margin is not None else max(8, width // 20)
    y_band = margin if margin is not None else max(8, height // 20)
    alpha = rgba.getchannel("A")
    filled = alpha.point(lambda value: 255 if value >= alpha_min else 0).tobytes()
    labels = [0] * (width * height)
    sizes: list[int] = [0]
    edge_touch: list[bool] = [False]
    min_x: list[int] = [0]
    max_x: list[int] = [0]
    min_y: list[int] = [0]
    max_y: list[int] = [0]
    sum_x: list[int] = [0]
    sum_y: list[int] = [0]
    for start in range(width * height):
        if not filled[start] or labels[start]:
            continue
        label = len(sizes)
        labels[start] = label
        stack = [start]
        size = 0
        touches = False
        total_x = 0
        total_y = 0
        left = width
        right = 0
        top = height
        bottom = 0
        while stack:
            index = stack.pop()
            size += 1
            x = index % width
            y = index // width
            total_x += x
            total_y += y
            left = min(left, x)
            right = max(right, x)
            top = min(top, y)
            bottom = max(bottom, y)
            if x == 0 or x == width - 1 or y == 0 or y == height - 1:
                touches = True
            for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                if 0 <= nx < width and 0 <= ny < height:
                    neighbor = ny * width + nx
                    if filled[neighbor] and not labels[neighbor]:
                        labels[neighbor] = label
                        stack.append(neighbor)
        sizes.append(size)
        edge_touch.append(touches)
        min_x.append(left)
        max_x.append(right)
        min_y.append(top)
        max_y.append(bottom)
        sum_x.append(total_x)
        sum_y.append(total_y)
    if len(sizes) <= 2:
        return rgba

    center_x = (width - 1) / 2
    center_y = (height - 1) / 2
    main = 1
    best = -1.0
    for label in range(1, len(sizes)):
        # Prefer the largest blob; break ties toward the cell center.
        score = (
            sizes[label]
            - abs(sum_x[label] / sizes[label] - center_x) * 0.01
            - abs(sum_y[label] / sizes[label] - center_y) * 0.01
        )
        if score > best:
            best = score
            main = label

    keep = bytearray(width * height)
    for index, label in enumerate(labels):
        if not label or label == main:
            if label == main:
                keep[index] = 255
            continue
        in_margin = (
            max_x[label] < x_band
            or min_x[label] > width - 1 - x_band
            or max_y[label] < y_band
            or min_y[label] > height - 1 - y_band
        )
        if edge_touch[label] or in_margin:
            continue
        keep[index] = 255
    keep_mask = Image.frombytes("L", (width, height), bytes(keep))
    cleaned = rgba.copy()
    cleaned.putalpha(ImageChops.multiply(alpha, keep_mask))
    return cleaned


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


def slice_walk_cycle(image: Image.Image, count: int = 4, *, seam_gutter: int | None = None) -> list[Image.Image]:
    """Motion phases in two rows. A very wide image is one row instead.

    Seams follow the empty gap between poses, so a wide body that overflows its
    nominal cell (elephant tail, snake coil) is kept whole instead of cut off.
    """
    image = image.convert("RGBA")
    cols = count // 2
    rows = 2
    if image.width >= int(image.height * cols * 0.75):
        cols = count
        rows = 1
    frames = slice_grid_adaptive(image, cols, rows, fallback_gutter=seam_gutter)
    if len(frames) != count:
        raise ValueError(f"동작 칸을 {count}개로 나누지 못했습니다.")
    return frames


def slice_turnaround_grid(
    image: Image.Image,
    cols: int = 2,
    rows: int = 2,
    *,
    seam_gutter: int | None = None,
) -> list[Image.Image]:
    """Cut a turnaround sheet along the empty gaps between poses.

    ``seam_gutter`` only trims a seam where two poses actually touch; clean gaps
    are cut without losing any pixels of either pose.
    """
    frames = slice_grid_adaptive(image.convert("RGBA"), cols, rows, fallback_gutter=seam_gutter)
    cleaned: list[Image.Image] = []
    for frame in frames:
        solid = solidify_alpha(frame)
        cleaned.append(clear_edge_bleed(solid, margin=max(12, min(solid.size) // 16)))
    return cleaned


SEAM_SEARCH = 0.4
SIDE_LABELS = {"left": "왼쪽", "right": "오른쪽", "top": "위", "bottom": "아래"}


def clipped_sides(image: Image.Image, *, alpha_min: int = 16, min_pixels: int = 4) -> list[str]:
    """Outer borders the painting runs into — the model drew past the canvas there."""
    alpha = image.convert("RGBA").getchannel("A").point(lambda value: 255 if value >= alpha_min else 0)
    width, height = alpha.size
    if width < 2 or height < 2:
        return []
    strips = {
        "left": alpha.crop((0, 0, 1, height)),
        "right": alpha.crop((width - 1, 0, width, height)),
        "top": alpha.crop((0, 0, width, 1)),
        "bottom": alpha.crop((0, height - 1, width, height)),
    }
    return [side for side, strip in strips.items() if strip.histogram()[255] >= min_pixels]


def slice_grid_adaptive(
    image: Image.Image,
    cols: int,
    rows: int,
    *,
    fallback_gutter: int | None = None,
    alpha_min: int = 16,
) -> list[Image.Image]:
    """Cut a grid sheet at the emptiest line near each nominal seam.

    Rows are split first across the full width, then each row band gets its own
    vertical cuts. Frames can differ in size; callers align by opaque bounds.
    Where two poses touch (no empty line), the cut lands on the thinnest overlap
    and ``fallback_gutter`` pixels are trimmed on both sides of that seam.
    """
    rgba = image.convert("RGBA")
    width, height = rgba.size
    if cols <= 0 or rows <= 0 or width < cols or height < rows:
        return []
    mask = rgba.getchannel("A").point(lambda value: 255 if value >= alpha_min else 0).convert("F")
    gutter = 0 if fallback_gutter is None else max(0, int(fallback_gutter))

    row_profile = list(mask.resize((1, height), Image.Resampling.BOX).getdata())
    y_cuts = [0]
    touching_y = [False]
    for row in range(1, rows):
        cut, touching = _best_cut(row_profile, height * row // rows, height // rows)
        y_cuts.append(max(y_cuts[-1] + 1, cut))
        touching_y.append(touching)
    y_cuts.append(height)
    touching_y.append(False)

    alpha_l = rgba.getchannel("A").point(lambda value: 255 if value >= alpha_min else 0)
    frames: list[Image.Image] = []
    for row in range(rows):
        top, bottom = y_cuts[row], y_cuts[row + 1]
        if touching_y[row + 1]:
            # Only shave the bottom of an upper row where poses touch; heads stay whole.
            bottom = max(top + 2, bottom - min(gutter, max(1, (bottom - top) // 20)))
        band_h = bottom - top
        band = alpha_l.crop((0, top, width, bottom))
        paths: list[list[int]] = [[0] * band_h]
        for col in range(1, cols):
            path = _seam_path(band, width * col // cols, width // cols)
            floor = paths[-1]
            paths.append([max(floor[y] + 1, path[y]) for y in range(band_h)])
        paths.append([width] * band_h)
        for col in range(cols):
            left_path, right_path = paths[col], paths[col + 1]
            left = min(left_path)
            right = max(right_path)
            crop = rgba.crop((left, top, right, bottom))
            keep = Image.new("L", crop.size, 0)
            draw = ImageDraw.Draw(keep)
            for y in range(band_h):
                x0 = left_path[y] - left
                x1 = right_path[y] - left - 1
                if x1 >= x0:
                    draw.line((x0, y, x1, y), fill=255)
            crop.putalpha(ImageChops.multiply(crop.getchannel("A"), keep))
            frames.append(crop)
    return frames


def _seam_path(band: Image.Image, nominal: int, cell: int) -> list[int]:
    """Top-to-bottom cut through the band that crosses as few opaque pixels as possible.

    The path may drift one pixel per row, so it threads the gap between a tail and a
    tusk that overlap horizontally but never touch. Small penalties keep it near
    ``nominal`` and straight when several empty routes exist.
    """
    width, height = band.size
    if height <= 0:
        return []
    radius = max(1, int(cell * SEAM_SEARCH))
    x0 = max(1, nominal - radius)
    x1 = min(width - 1, nominal + radius)
    if x1 <= x0:
        return [nominal] * height
    step = 2 if (x1 - x0) * height > 120_000 else 1
    small = band.crop((x0, 0, x1, height))
    if step > 1:
        small = small.resize(
            (max(1, (x1 - x0) // step), max(1, height // step)), Image.Resampling.BOX
        )
    sw, sh = small.size
    pixels = small.tobytes()
    center = (nominal - x0) / step
    drift = [abs(x - center) * 0.002 for x in range(sw)]
    cost = [(1000.0 if pixels[x] else 0.0) + drift[x] for x in range(sw)]
    back: list[bytearray] = []
    for y in range(1, sh):
        base = y * sw
        moves = bytearray(sw)
        current = [0.0] * sw
        for x in range(sw):
            best = cost[x]
            move = 1
            if x > 0 and cost[x - 1] + 0.01 < best:
                best = cost[x - 1] + 0.01
                move = 0
            if x + 1 < sw and cost[x + 1] + 0.01 < best:
                best = cost[x + 1] + 0.01
                move = 2
            current[x] = best + (1000.0 if pixels[base + x] else 0.0) + drift[x]
            moves[x] = move
        back.append(moves)
        cost = current
    x = min(range(sw), key=lambda index: cost[index])
    small_path = [0] * sh
    small_path[sh - 1] = x
    for y in range(sh - 1, 0, -1):
        x = max(0, min(sw - 1, x + back[y - 1][x] - 1))
        small_path[y - 1] = x
    return [
        x0 + min(x1 - x0 - 1, small_path[min(sh - 1, y // step)] * step + step // 2)
        for y in range(height)
    ]


def _best_cut(profile: list[float], nominal: int, cell: int) -> tuple[int, bool]:
    """Emptiest index near ``nominal``; ties go to the closest one. Returns (cut, touching)."""
    radius = max(1, int(cell * SEAM_SEARCH))
    start = max(1, nominal - radius)
    end = min(len(profile) - 1, nominal + radius)
    if end <= start:
        return nominal, profile[nominal] > 0 if 0 <= nominal < len(profile) else False
    lowest = min(profile[start:end + 1])
    candidates = [index for index in range(start, end + 1) if profile[index] <= lowest + 1e-6]
    if lowest <= 0:
        # Cut in the middle of the empty run nearest the nominal seam.
        best = min(candidates, key=lambda index: abs(index - nominal))
        run_start = best
        while run_start - 1 >= start and profile[run_start - 1] <= 0:
            run_start -= 1
        run_end = best
        while run_end + 1 <= end and profile[run_end + 1] <= 0:
            run_end += 1
        return (run_start + run_end + 1) // 2, False
    return min(candidates, key=lambda index: abs(index - nominal)), True


def _inset_vertical_seams(frames: list[Image.Image], cols: int, gutter: int) -> list[Image.Image]:
    """Crop away a strip on shared left/right cell borders."""
    if gutter <= 0 or cols <= 1:
        return frames
    trimmed: list[Image.Image] = []
    for index, frame in enumerate(frames):
        col = index % cols
        left = gutter if col > 0 else 0
        right = gutter if col < cols - 1 else 0
        width, height = frame.size
        if left + right >= width:
            trimmed.append(frame)
            continue
        trimmed.append(frame.crop((left, 0, width - right, height)))
    return trimmed


def _inset_horizontal_seams(frames: list[Image.Image], cols: int, rows: int, gutter: int) -> list[Image.Image]:
    """Crop the bottom of upper rows where a lower pose often spills upward.

    The top of lower rows is left alone so airborne heads are not shaved off.
    Leftover fragments on that edge are still dropped by clear_edge_bleed.
    """
    if gutter <= 0 or rows <= 1:
        return frames
    trimmed: list[Image.Image] = []
    for index, frame in enumerate(frames):
        row = index // cols
        bottom = gutter if row < rows - 1 else 0
        width, height = frame.size
        if bottom <= 0 or bottom >= height:
            trimmed.append(frame)
            continue
        trimmed.append(frame.crop((0, 0, width, height - bottom)))
    return trimmed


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
