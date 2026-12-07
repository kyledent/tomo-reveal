# Copyright (c) 2026, Kyle Dent
# SPDX-License-Identifier: Apache-2.0
"""A gallery of camera views: one still of the finished scene per view, tiled
into a single labelled image, for choosing ``intro_view`` and ``final_view``.

:func:`compile_gallery` is pure Python, like the storyboard compiler: it turns
a scene and a list of views into ChimeraX commands that save one image each.
:func:`tile_images` joins the images and needs Pillow, which ChimeraX ships.
"""
from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

from .storyboard import (
    SCALEBAR_HIDE,
    SCALEBAR_SHOW,
    SESSION_VIEW,
    VIEW_PRESETS,
    Options,
    Scene,
    StoryboardError,
    _quote,
    _sweep_range,
    opaque_look,
    region_command,
    scalebar_commands,
    view_angles,
    view_commands,
    volume_box,
)

IMAGE_SUFFIXES = ("png", "jpg", "jpeg")
FITS = ("all", "tomogram")


@dataclass
class Gallery:
    """The commands that render the stills, and the stills in gallery order."""

    commands: List[str] = field(default_factory=list)
    tiles: List[Tuple[str, str]] = field(default_factory=list)  # (view, image path)

    def cxc(self) -> str:
        head = [
            "# ChimeraX command script written by tomo-reveal (camera view gallery).",
            "# Open the same session (same model numbers), then: open thisfile.cxc",
            "",
        ]
        return "\n".join(head + self.commands) + "\n"

    def summary(self) -> str:
        return "\n".join(f"{n:3d}  {view:<14s} {path}" for n, (view, path) in enumerate(self.tiles, 1))


def default_views(session_camera: bool = True) -> List[str]:
    """Every preset, led by the session's own camera when there is one."""
    return (["session"] if session_camera else []) + list(VIEW_PRESETS)


def grid_columns(n: int) -> int:
    """Columns for ``n`` tiles: the squarest grid, wider than tall."""
    if n < 1:
        raise ValueError("no tiles")
    return math.ceil(math.sqrt(n))


def check_image_name(output: str) -> None:
    suffix = output.rsplit(".", 1)[-1].lower() if "." in output else ""
    if suffix not in IMAGE_SUFFIXES:
        raise StoryboardError(
            f"the gallery is an image: {output!r} should end in "
            + ", ".join("." + s for s in IMAGE_SUFFIXES))


def compile_gallery(scene: Scene, views: Sequence[str], tiles_dir: str,
                    width: int = 640, height: int = 360, supersample: int = 3,
                    axis: str = "z", rest_plane: Optional[int] = None,
                    fit: str = "all", opaque_tomogram: bool = True,
                    window: Optional[Tuple[int, int]] = None, scalebar="none",
                    scalebar_label: str = "", scalebar_color: str = "white") -> Gallery:
    """Commands that save one ``width`` x ``height`` still per view into
    ``tiles_dir``.

    The scene is shown as the movie ends: every layer displayed, the tomogram
    on its resting plane.  Each view is framed exactly as the movie frames it
    (fitted to the whole volume, or with ``fit="tomogram"`` to the volume
    alone).  ``window`` is the graphics window's size when it is not the
    tile's; see :func:`~tomoreveal.storyboard.compile_storyboard`.
    """
    views = [str(v) for v in views]
    if not views:
        raise StoryboardError("no views to show")
    repeated = sorted({v for v in views if views.count(v) > 1})
    if repeated:
        raise StoryboardError(f"view given more than once: {', '.join(repeated)}")
    if fit not in FITS:
        raise StoryboardError(f'fit must be "all" or "tomogram", not {fit!r}')
    if width < 2 or height < 2:
        raise StoryboardError("width and height must be at least 2")
    if supersample < 1:
        raise StoryboardError("supersample must be at least 1")
    for view in views:
        view_angles(view)  # refuses an unknown name
    tomo = scene.tomogram
    rest = _sweep_range(tomo, Options(axis=axis, rest_plane=rest_plane))[2]
    win_w, win_h = window or (width, height)
    if win_w < 1 or win_h < 1:
        raise StoryboardError(f"bad window size {win_w}x{win_h}")
    shown = (win_w / win_h) / (width / height)

    look = opaque_look(tomo, scene.background) if opaque_tomogram else None
    out = Gallery()
    cmds = out.commands
    cmds += [
        "# --- setup",
        f"windowsize {win_w} {win_h}" if (win_w, win_h) == (width, height)
        else f"# compiled for a {win_w} x {win_h} graphics window",
        f"view name {SESSION_VIEW}",
        f"volume {tomo.spec} show style image maximumIntensityProjection false"
        + (" " + (look[0] if look else "colorMode opaque8") if opaque_tomogram else ""),
    ]
    for layer in scene.layers:
        if layer.recolor:
            if layer.kind in ("volume", "mixed"):
                cmds.append(f"volume {layer.spec} change {layer.volume_style} color {layer.color}")
            if layer.kind in ("object", "mixed"):
                cmds.append(f"color {layer.spec} {layer.color}")
        cmds.append(f"show {layer.spec} models")
    # fitted to the whole volume, as the movie's views are, then back to one plane
    cmds.append(f"volume {tomo.spec} region {','.join(str(v) for v in volume_box(tomo))}")
    names = {}
    for view in views:
        if view_angles(view) is None:
            names[view] = SESSION_VIEW
            continue
        names[view] = f"tomoreveal_view{len(names) + 1}"
        cmds += view_commands(view, axis, tomo.spec if fit == "tomogram" else "", shown, names[view])
    cmds.append(region_command(tomo, axis, rest))

    bar_place, _ = scalebar_commands(
        scene, scalebar, scalebar_label, scalebar_color,
        size=max(1, round((max(8, height // 30) + 4) * win_w / width)))
    put_away = bar_place == [SCALEBAR_HIDE]
    if put_away:  # once, and shown again at the end
        cmds.append(SCALEBAR_HIDE)
        bar_place = []
    cmds.append("# --- one still per view")
    for n, view in enumerate(views, 1):
        path = os.path.join(tiles_dir, f"{n:02d}_{re.sub(r'[^A-Za-z0-9.+-]+', '_', view)}.png")
        cmds.append(f"view {names[view]}")
        cmds += bar_place
        cmds.append(f"save {_quote(path)} width {width} height {height} "
                    f"supersample {supersample} transparentBackground false")
        out.tiles.append((view, path))
    cmds += ["# --- finish", f"view {SESSION_VIEW}"] \
        + ([f"volume {tomo.spec} {look[1]}"] if look else []) + ([SCALEBAR_SHOW] if put_away else [])
    return out


def tile_images(tiles: Sequence[Tuple[str, str]], output: str, columns: int = 0,
                label_size: int = 0, gap: int = 4) -> Tuple[int, int]:
    """Join the stills into one image, each captioned with its view name;
    returns the gallery's (width, height) in pixels.  Needs Pillow."""
    from PIL import Image, ImageDraw, ImageFont

    if not tiles:
        raise StoryboardError("no views to show")
    images = [Image.open(path).convert("RGB") for _, path in tiles]
    w, h = images[0].size
    columns = columns or grid_columns(len(images))
    if columns < 1:
        raise StoryboardError("columns must be at least 1")
    columns = min(columns, len(images))
    rows = -(-len(images) // columns)
    size = label_size or max(11, h // 14)
    try:
        font = ImageFont.load_default(size=size)
    except TypeError:  # an older Pillow has one fixed size
        font = ImageFont.load_default()
    sheet = Image.new("RGB", (columns * w + (columns + 1) * gap, rows * h + (rows + 1) * gap),
                      (40, 40, 40))
    draw = ImageDraw.Draw(sheet)
    pad = max(2, size // 3)
    for n, (image, (view, _)) in enumerate(zip(images, tiles)):
        if image.size != (w, h):
            image = image.resize((w, h))
        x = gap + (n % columns) * (w + gap)
        y = gap + (n // columns) * (h + gap)
        sheet.paste(image, (x, y))
        angles = view_angles(view)
        caption = view if angles is None or view not in VIEW_PRESETS \
            else f"{view}  ({angles[0]:g}, {angles[1]:g})"
        left, top, right, bottom = draw.textbbox((x + pad, y + pad), caption, font=font)
        draw.rectangle((x, y, right + pad, bottom + pad), fill=(0, 0, 0))
        draw.text((x + pad, y + pad), caption, fill=(255, 255, 255), font=font)
    sheet.save(output)
    return sheet.size
