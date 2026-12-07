# Copyright (c) 2026, Kyle Dent
# SPDX-License-Identifier: Apache-2.0
"""The ChimeraX side: describe the open session, run the storyboard.

Import this only inside ChimeraX.  It does three things:

* :func:`inspect_session` turns whatever is open into a
  :class:`~tomoreveal.storyboard.Scene` - which volume is the tomogram, and
  which models are the layers to reveal.
* :func:`make_movie` compiles the storyboard and runs it.
* :func:`make_gallery` renders one still per camera view and tiles them.
* :func:`register_command` adds the ``tomoreveal`` and ``tomoviews`` commands.

Nothing here is specific to a dataset: the tomogram is whichever volume holds
continuous density, and a layer is any other displayed model - a binary mask
volume, one class of a label volume, a surface, a marker set, an atomic model.
"""
from __future__ import annotations

import math
import os
from typing import Dict, List, Optional

from .storyboard import (
    Layer,
    Options,
    Scene,
    Storyboard,
    StoryboardError,
    Tomogram,
    compile_storyboard,
)

#: Colours given to layers that have none of their own (colour-blind-safe set).
PALETTE = [
    "#e69f00", "#56b4e9", "#009e73", "#f0e442",
    "#cc79a7", "#d55e00", "#0072b2", "#999999",
]

MAX_LABEL_CLASSES = 64


# ---------------------------------------------------------------------------
# describing the session


def _spec(model) -> str:
    return "#" + ".".join(str(i) for i in model.id)


def _hex(rgba) -> str:
    return "#%02x%02x%02x" % tuple(int(c) for c in rgba[:3])


def _is_volume(model) -> bool:
    from chimerax.map import Volume

    return isinstance(model, Volume)


def _is_overlay(model) -> bool:
    """2D labels, colour keys and the like: never a layer."""
    return type(model).__name__ in ("Labels", "LabelModel", "ColorKeyModel", "ArrowsModel", "ArrowModel")


def classify_values(sample) -> str:
    """'mask', 'labels' or 'density' from a sample of voxel values."""
    import numpy as np

    values = np.unique(np.asarray(sample))
    if len(values) > MAX_LABEL_CLASSES + 1:
        return "density"
    if not np.all(values == np.round(values)):
        return "density"
    return "mask" if len(values) <= 2 else "labels"


def volume_kind(volume) -> str:
    """Classify a volume from a coarse sub-sample (cheap on large tomograms)."""
    size = volume.data.size
    step = max(1, int(math.ceil(max(size) / 64)))
    sample = volume.data.matrix(ijk_step=(step, step, step))
    return classify_values(sample)


def _volume_layer(volume, name: Optional[str] = None) -> Layer:
    surfaces = list(volume.surfaces)
    style = "image" if (volume.image_shown and not volume.surface_shown) else "surface"
    color, opacity = "#ffffff", 1.0
    if surfaces:
        rgba = surfaces[0].color  # uint8 r, g, b, a
        color = _hex(rgba)
        if style == "surface":
            opacity = rgba[3] / 255.0
    if style == "image":
        opacity = 1.0 - float(getattr(volume, "transparency", 0.0) or 0.0)
    return Layer(name=name or volume.name, spec=_spec(volume), kind="volume", color=color,
                 opacity=opacity if opacity > 0 else 1.0, volume_style=style)


def _is_empty(model) -> bool:
    """A model with nothing to draw: no volume, no atoms, no triangles anywhere in
    it.  A plain surface restored from a session is one - sessions do not keep
    its geometry - and it would only add a legend entry for nothing."""
    for m in [model] + model.all_models()[1:]:
        if _is_volume(m) or getattr(m, "num_atoms", 0):
            return False
    for d in model.all_drawings():
        if d.vertices is not None and len(d.vertices):
            return False
    return True


def _object_layer(model, name: Optional[str] = None) -> Layer:
    kinds = {("volume" if _is_volume(m) else "object") for m in [model] + model.all_models()[1:]}
    kind = "mixed" if len(kinds) > 1 else kinds.pop()
    color, opacity = "#ffffff", 1.0
    rgba = None
    atoms = getattr(model, "atoms", None)
    if atoms is not None and len(atoms):  # markers, atomic models: one colour if uniform
        colors = atoms.colors
        if (colors == colors[0]).all():
            rgba = colors[0]
    if rgba is None:
        rgba = getattr(model, "model_color", None)
    if rgba is None:
        rgba = getattr(model, "color", None)
    if rgba is not None and len(rgba) >= 3:
        color = _hex(rgba)
        if len(rgba) == 4 and rgba[3] > 0:
            opacity = rgba[3] / 255.0
    return Layer(name=name or model.name, spec=_spec(model), kind=kind,
                 color=color, opacity=opacity)


def _tomogram(volume) -> Tomogram:
    ijk_min, ijk_max, _ = volume.region
    region = tuple(int(v) for v in ijk_min) + tuple(int(v) for v in ijk_max)
    rest = None
    planes = [a for a in range(3) if ijk_min[a] == ijk_max[a]]
    if len(planes) == 1:
        rest = int(ijk_min[planes[0]])
    look = {}
    try:  # how the session draws the image, so an opaque plane can match it
        options = volume.rendering_options
        look = dict(
            image_levels=[(float(v), float(b)) for v, b in volume.image_levels],
            image_colors=[tuple(float(c) for c in rgba) for rgba in volume.image_colors],
            color_mode=str(options.color_mode),
            transparency_depth=float(volume.transparency_depth),
            dim_transparent_voxels=bool(options.dim_transparent_voxels),
            brightness=float(volume.image_brightness_factor),
        )
    except Exception:
        look = {}
    return Tomogram(spec=_spec(volume), size=tuple(int(n) for n in volume.data.size),
                    region=region, rest_plane=rest, voxel=float(volume.data.step[0]), **look)


SCALEBAR_LABEL = "tomoreveal_scalebar"


def _scalebar_model(session):
    for m in session.models.list():
        label = getattr(m, "label", None)
        if label is not None and getattr(label, "scalebar_width", None):
            return m
    return None


def session_scalebar(session) -> Optional[float]:
    """Length of the session's scale bar in scene units, or None."""
    m = _scalebar_model(session)
    return float(m.label.scalebar_width) if m is not None else None


def place_scalebar(session, tomogram, length=None, label="", color="white", size=16,
                   thickness=None, inset=0.14, hide=False):
    """Put the scale bar in the bottom right corner of ``tomogram`` as the
    camera sees it now, with ``label`` in bold above it.

    The corner is found by projecting the corners of the displayed region to
    the window; the one furthest right and down is taken, and the bar is moved
    in from it towards the middle so that it lies over the volume.  The bar is
    a flat overlay: it is right for this view only, and is re-placed (or
    hidden with ``hide``) whenever the camera moves.
    """
    from itertools import product

    from chimerax.core.commands import run

    from chimerax.label.label2d import find_label

    if hide:
        for name in ("scalebar", SCALEBAR_LABEL):
            if find_label(session, name) is not None:
                run(session, f"2dlabels {name} visibility false", log=False)
        return
    if length is None:
        length = session_scalebar(session)
        if length is None:
            raise StoryboardError("give the scale bar a length: there is none in the session")
    view = session.main_view
    w, h = view.window_size
    ijk_min, ijk_max, _ = tomogram.region
    points = []
    # scene -> clip coordinates, then the perspective divide (View.win_coord leaves it out)
    camera = view.camera
    project = camera.position.inverse().opengl_matrix() @ camera.projection_matrix(
        view.near_far_distances(camera, None), None, view.window_size)
    for corner in product(*[(ijk_min[a], ijk_max[a]) for a in range(3)]):
        xyz = tomogram.scene_position * tomogram.data.ijk_to_xyz(corner)
        cx_, cy_, _cz, cw = (float(v) for v in (list(xyz) + [1.0]) @ project)
        if cw > 0:  # in front of the camera
            points.append(((cx_ / cw + 1) * w / 2, (cy_ / cw + 1) * h / 2))  # pixels, y up
    if not points:
        raise StoryboardError("the tomogram is not in view")
    cx = sum(p[0] for p in points) / len(points)
    cy = sum(p[1] for p in points) / len(points)
    px, py = max(points, key=lambda p: p[0] - p[1])  # furthest right and down
    ax, ay = px + inset * (cx - px), py + inset * (cy - py)
    thick = thickness or max(3, round(0.4 * size))
    bar_px = length / view.pixel_size()
    x0 = min(max(ax - bar_px, 0.01 * w), max(0.01 * w, 0.99 * w - bar_px))
    y0 = min(max(ay, 0.02 * h), 0.9 * h)
    run(session, f"scalebar {length:g} xpos {x0 / w:.4f} ypos {y0 / h:.4f} "
                 f"color {color} thickness {thick}", log=False)
    run(session, "2dlabels scalebar visibility true", log=False)
    if label:
        text_px = 0.6 * size * len(label)  # an estimate: bold text, centred over the bar
        lx = (x0 + (bar_px - text_px) / 2) / w
        ly = (y0 + thick + 0.35 * size) / h
        head = (f"2dlabels {SCALEBAR_LABEL}" if find_label(session, SCALEBAR_LABEL) is not None
                else f"2dlabels create {SCALEBAR_LABEL}")
        run(session, f'{head} text "{label}" color {color} size {size} bold true '
                     f"xpos {min(max(lx, 0.0), 0.98):.4f} ypos {ly:.4f} visibility true",
            log=False)


def tomoscalebar(session, tomogram, length=None, label="", color="white", size=16,
                 thickness=None, hide=False):
    """tomoscalebar #1 [length 200] [label "200 nm"] [color white] [size 16] [hide true]"""
    from chimerax.core.errors import UserError

    volumes = [m for m in tomogram if _is_volume(m)]
    if len(volumes) != 1:
        raise UserError("tomoscalebar needs exactly one volume")
    try:
        place_scalebar(session, volumes[0], length=length, label=label, color=color,
                       size=size, thickness=thickness, hide=hide)
    except StoryboardError as e:
        raise UserError(str(e))


def show_mask_as_surface(session, volume, color: str, level: float = 0.5, step: int = 1) -> None:
    """Display a mask volume as one surface.  ChimeraX opens a large volume as
    an image plane, so the image style is switched off explicitly."""
    from chimerax.core.commands import run

    spec = _spec(volume)
    run(session, f"volume {spec} region all step {step} style surface", log=False)
    run(session, f"volume {spec} change surface level {level} color {color}", log=False)


def split_label_volume(session, volume, names: Optional[Dict[int, str]] = None) -> List:
    """Replace a label volume by one binary mask volume per class.

    The new volumes are children of nothing (top-level), carry the label
    volume's placement, and are shown as surfaces; the label volume is hidden.
    Returns the new volumes in label order.
    """
    import numpy as np
    from chimerax.core.commands import run
    from chimerax.map import volume_from_grid_data
    from chimerax.map_data import ArrayGridData

    data = volume.data
    matrix = data.full_matrix()
    values = [v for v in np.unique(matrix) if v != 0]
    if len(values) > MAX_LABEL_CLASSES:
        raise StoryboardError(
            f"{_spec(volume)} has {len(values)} distinct values; not a label volume"
        )
    names = names or {}
    out = []
    for n, value in enumerate(values):
        label = names.get(int(value), f"{volume.name} {int(value)}")
        grid = ArrayGridData(
            (matrix == value).astype(np.uint8), origin=data.origin, step=data.step,
            cell_angles=data.cell_angles, rotation=data.rotation, name=label,
        )
        v = volume_from_grid_data(grid, session, style="surface", open_model=True, show_dialog=False)
        v.position = volume.position
        show_mask_as_surface(session, v, PALETTE[n % len(PALETTE)])
        out.append(v)
    volume.display = False
    return out


def inspect_session(session, tomogram=None, layers: Optional[List[dict]] = None,
                    include_hidden: bool = False,
                    label_names: Optional[Dict[int, str]] = None) -> Scene:
    """Describe the open session as a :class:`Scene`.

    ``tomogram`` is a model spec (``"#1"``) or None to pick the largest
    continuous-density volume.  ``layers`` is an optional explicit list of
    ``{"models": "#2", "name": ..., "color": ..., "opacity": ...}``; without it
    every other displayed top-level model becomes a layer, in model-number
    order, keeping its own name, colour and opacity.
    """
    from chimerax.core.commands import ModelsArg

    def models_of(spec: str):
        found, _, _ = ModelsArg.parse(spec, session)
        if not found:
            raise StoryboardError(f"no models match {spec!r}")
        return list(found)

    top = [m for m in session.models.list() if len(m.id) == 1 and not _is_overlay(m)]
    kinds = {m: volume_kind(m) for m in top if _is_volume(m)}

    # --- the tomogram
    if tomogram:
        found = [m for m in models_of(str(tomogram)) if _is_volume(m)]
        if len(found) != 1:
            raise StoryboardError(f"tomogram {tomogram!r} must name exactly one volume")
        tomo = found[0]
    else:
        density = [m for m, k in kinds.items() if k == "density"]
        if not density:
            raise StoryboardError(
                "no continuous-density volume is open; name the tomogram explicitly"
            )
        tomo = max(density, key=lambda m: m.data.size[0] * m.data.size[1] * m.data.size[2])

    # --- label volumes become one mask volume per class, whoever names the layers
    split = {}
    for m in top:
        if m is not tomo and kinds.get(m) == "labels" and (m.display or include_hidden):
            split[m] = split_label_volume(session, m, label_names)

    # --- the layers
    result: List[Layer] = []
    if layers:
        for n, entry in enumerate(layers):
            if "models" not in entry:
                raise StoryboardError(f"layer {n + 1} has no 'models' entry")
            found = models_of(str(entry["models"]))
            vol = all(_is_volume(m) for m in found)
            obj = not any(_is_volume(m) or any(_is_volume(c) for c in m.all_models()) for m in found)
            base = _volume_layer(found[0]) if _is_volume(found[0]) else _object_layer(found[0])
            style = base.volume_style
            result.append(Layer(
                name=str(entry.get("name", base.name)),
                spec=str(entry["models"]),
                kind="volume" if vol else "object" if obj else "mixed",
                color=str(entry.get("color", base.color)),
                opacity=float(entry.get("opacity", base.opacity)),
                recolor="color" in entry, volume_style=style,
            ))
    else:
        n_auto = 0
        for m in top:
            if m is tomo or not (m.display or include_hidden or m in split):
                continue
            if m not in split and _is_empty(m):
                session.logger.info(f"tomoreveal: skipping {_spec(m)} {m.name!r}: nothing to draw")
                continue
            if m in split:
                result.extend(_volume_layer(v) for v in split[m])
                continue
            layer = _volume_layer(m) if _is_volume(m) else _object_layer(m)
            if layer.color == "#ffffff" and _is_volume(m) and not m.surfaces:
                layer.color = PALETTE[n_auto % len(PALETTE)]
            n_auto += 1
            result.append(layer)
    if not result:
        raise StoryboardError("nothing to reveal: no displayed models other than the tomogram")
    background = tuple(float(c) for c in session.main_view.background_color[:3])
    return Scene(tomogram=_tomogram(tomo), layers=result, background=background,
                 scalebar=session_scalebar(session))


# ---------------------------------------------------------------------------
# storyboard files


def load_storyboard_file(path: str) -> dict:
    """Read a ``.toml`` or ``.json`` storyboard: option names at the top level,
    optional ``tomogram = "#1"`` and optional ``[[layer]]`` tables."""
    if path.lower().endswith(".json"):
        import json

        with open(path) as f:
            return json.load(f)
    import tomllib

    with open(path, "rb") as f:
        return tomllib.load(f)


# ---------------------------------------------------------------------------
# running


def fit_window(session, width: int, height: int):
    """The graphics window size the movie will be recorded from.

    Headless, the window is simply given the movie's size.  A desktop window
    is left alone - window managers do not reliably honour a resize, and it is
    the user's window - and the storyboard compensates for its shape.
    """
    from chimerax.core.commands import run

    def size():
        return tuple(int(n) for n in session.main_view.window_size)

    ui = getattr(session, "ui", None)
    if ui is None or not getattr(ui, "is_gui", False):
        run(session, f"windowsize {width} {height}", log=False)
        return size()
    # A window that has only just opened reports a placeholder size until the
    # desktop has laid it out: wait until the size stops changing.
    import time

    last, steady = None, 0
    for _ in range(100):
        ui.processEvents()
        time.sleep(0.03)
        now = size()
        steady = steady + 1 if now == last else 0
        last = now
        if steady >= 10:
            break
    return last


def frame_fraction(session, width: int, height: int) -> float:
    """Fraction of the window's height that a ``width`` x ``height`` frame shows
    (ChimeraX keeps the horizontal field of view)."""
    w, h = fit_window(session, width, height)
    return (w / h) / (width / height)


def plan_movie(session, output: str, options: Optional[Options] = None, tomogram=None,
               layers=None, steps=None, storyboard: Optional[str] = None,
               include_hidden: bool = False, label_names=None, **overrides) -> Storyboard:
    """Inspect the session and compile the storyboard, without running it.

    Precedence, lowest first: defaults, the storyboard file, ``overrides``.
    A storyboard file with ``[[step]]`` tables fixes the sequence; the options
    that describe the acts (sweep, intro_view, outro, ...) then have no effect.
    """
    options = options or Options()
    if storyboard:
        spec = dict(load_storyboard_file(storyboard))
        tomogram = tomogram or spec.pop("tomogram", None)
        layers = layers or spec.pop("layer", None) or spec.pop("layers", None)
        steps = steps or spec.pop("step", None) or spec.pop("steps", None)
        include_hidden = include_hidden or bool(spec.pop("include_hidden", False))
    else:
        spec = {}
    # one merge, so a preset from either source sits below every explicit setting
    spec.update({k: v for k, v in overrides.items() if v is not None})
    options = options.updated(**spec)
    options.validate()
    scene = inspect_session(session, tomogram=tomogram, layers=layers,
                            include_hidden=include_hidden, label_names=label_names)
    window = fit_window(session, options.width, options.height)
    return compile_storyboard(scene, options, os.path.abspath(os.path.expanduser(output)),
                              window=window, steps=steps)


def make_movie(session, output: str, cxc: Optional[str] = None,
               write_storyboard: Optional[str] = None, dry_run: bool = False,
               keep_labels: bool = False, **kw) -> Storyboard:
    """Record the reveal movie of the open session to ``output``.

    ``cxc`` also writes the command script; ``dry_run`` plans without
    recording.  The session is left looking as it did, apart from the
    tomogram resting on a single plane.
    """
    from chimerax.core.commands import run

    register_command(session.logger)  # the storyboard uses tomoscalebar
    board = plan_movie(session, output, **kw)
    session.logger.info("tomoreveal storyboard:\n" + board.summary())
    if cxc:
        with open(os.path.expanduser(cxc), "w") as f:
            f.write(board.cxc())
        session.logger.info(f"tomoreveal: wrote {cxc}")
    if write_storyboard:
        with open(os.path.expanduser(write_storyboard), "w") as f:
            f.write(board.toml())
        session.logger.info(f"tomoreveal: wrote {write_storyboard}")
    if dry_run:
        return board

    frames_dir = board.options.frames_dir if board.options else kw.get("frames_dir")
    if frames_dir:  # ChimeraX refuses a frames directory that does not exist
        os.makedirs(os.path.expanduser(frames_dir), exist_ok=True)
    before = set(session.models.list())
    try:
        for command in board.commands():
            if command.startswith("#"):
                continue
            run(session, command, log=False)
    except Exception:
        try:  # drop any frames recorded so far; never mask the real error
            run(session, "movie reset", log=False)
        except Exception:
            pass
        raise
    finally:
        if not keep_labels:
            added = [m for m in session.models.list() if m not in before and _is_overlay(m)]
            if added:
                session.models.close(added)
    session.logger.info(f"tomoreveal: wrote {output} ({board.frames} frames, {board.seconds:.1f} s)")
    return board


def make_gallery(session, output: str, views=None, columns: int = 0,
                 width: int = 640, height: int = 360, supersample: int = 3,
                 axis: str = "z", rest_plane: Optional[int] = None, fit: str = "all",
                 opaque_tomogram: bool = True, label_size: int = 0,
                 tiles_dir: Optional[str] = None, cxc: Optional[str] = None,
                 dry_run: bool = False, tomogram=None, layers=None,
                 storyboard: Optional[str] = None, include_hidden: bool = False,
                 label_names=None, scalebar="none", scalebar_label: str = "",
                 scalebar_color: str = "white"):
    """Save a gallery of camera views of the open session to the image ``output``.

    ``views`` is a list of ``session``, preset names or ``"TILT,TURN"``; without
    it the session's own camera and every preset are shown.  ``tiles_dir``
    keeps the single stills.  A storyboard file contributes only what describes
    the scene (``tomogram``, ``[[layer]]``).  The camera is put back afterwards.
    """
    import tempfile

    from chimerax.core.commands import run

    from . import gallery as g

    register_command(session.logger)  # the gallery uses tomoscalebar
    output = os.path.abspath(os.path.expanduser(output))
    g.check_image_name(output)
    if storyboard:
        spec = load_storyboard_file(storyboard)
        tomogram = tomogram or spec.get("tomogram")
        layers = layers or spec.get("layer") or spec.get("layers")
        include_hidden = include_hidden or bool(spec.get("include_hidden", False))
    scene = inspect_session(session, tomogram=tomogram, layers=layers,
                            include_hidden=include_hidden, label_names=label_names)
    window = fit_window(session, width, height)
    with tempfile.TemporaryDirectory(prefix="tomoreveal_views_") as temp:
        if tiles_dir:
            tiles_dir = os.path.abspath(os.path.expanduser(tiles_dir))
            os.makedirs(tiles_dir, exist_ok=True)
        board = g.compile_gallery(scene, views or g.default_views(), tiles_dir or temp,
                                  width=width, height=height, supersample=supersample,
                                  axis=axis, rest_plane=rest_plane, fit=fit,
                                  opaque_tomogram=opaque_tomogram, window=window,
                                  scalebar=scalebar, scalebar_label=scalebar_label,
                                  scalebar_color=scalebar_color)
        if cxc:
            with open(os.path.expanduser(cxc), "w") as f:
                f.write(board.cxc())
        if dry_run:
            session.logger.info("tomoreveal views:\n" + board.summary())
            return board
        for command in board.commands:
            if not command.startswith("#"):
                run(session, command, log=False)
        size = g.tile_images(board.tiles, output, columns=columns, label_size=label_size)
    session.logger.info(
        f"tomoreveal: wrote {output} ({len(board.tiles)} views, {size[0]} x {size[1]})")
    return board


# ---------------------------------------------------------------------------
# the commands


def _one_volume(models) -> str:
    """The spec of the one volume among ``models``.  A model spec such as #3
    also matches the volume's own surface and image submodels, so those are
    set aside before counting."""
    from chimerax.core.errors import UserError

    volumes = [m for m in models if _is_volume(m)]
    if len(volumes) != 1:
        raise UserError(f"tomogram must name exactly one volume; it names {len(volumes)}")
    return _spec(volumes[0])


def tomoreveal(session, output, tomogram=None, storyboard=None, cxc=None,
               write_storyboard=None, dry_run=False,
               include_hidden=False, keep_labels=False, size=None, **options):
    """tomoreveal movie.mp4 [tomogram #1] [storyboard file.toml] [option value ...]"""
    sized = any(options.get(k) is not None for k in ("preset", "width", "height"))
    if size is None and not sized and not storyboard:
        # nothing says how big: record the window the user is looking at
        size = [max(2, int(n) // 2 * 2) for n in session.main_view.window_size]
    if size is not None:
        options["width"], options["height"] = size
    if tomogram is not None:
        tomogram = _one_volume(tomogram)
    from chimerax.core.errors import UserError

    try:
        make_movie(session, output, cxc=cxc, write_storyboard=write_storyboard,
                   dry_run=dry_run, keep_labels=keep_labels,
                   tomogram=tomogram, storyboard=storyboard,
                   include_hidden=include_hidden, **options)
    except StoryboardError as e:
        raise UserError(str(e))


def tomoviews(session, output, tomogram=None, views=None, storyboard=None, cxc=None,
              dry_run=False, include_hidden=False, tiles_dir=None, size=None, **options):
    """tomoviews gallery.png [views "top oblique 40,-35"] [columns 4] [size 640,360] ..."""
    if size is not None:
        options["width"], options["height"] = size
    if tomogram is not None:
        tomogram = _one_volume(tomogram)
    from chimerax.core.errors import UserError

    try:
        make_gallery(session, output, views=views.replace(";", " ").split() if views else None,
                     tomogram=tomogram, storyboard=storyboard, cxc=cxc, dry_run=dry_run,
                     include_hidden=include_hidden, tiles_dir=tiles_dir,
                     **{k: v for k, v in options.items() if v is not None})
    except StoryboardError as e:
        raise UserError(str(e))


_registered = False


def register_command(logger) -> None:
    """Add the ``tomoreveal``, ``tomoviews`` and ``tomoscalebar`` commands (once)."""
    global _registered
    if _registered:
        return
    _registered = True
    from dataclasses import fields

    from chimerax.core.commands import (
        BoolArg, CmdDesc, EnumOf, FloatArg, Int2Arg, IntArg, ModelsArg,
        OpenFileNameArg, SaveFileNameArg, SaveFolderNameArg, StringArg, register,
    )
    from . import storyboard as sb

    enums = {"axis": tuple(sb.AXES), "sweep": sb.SWEEPS, 
             "outro": sb.OUTROS, "reveal": sb.REVEALS, "quality": sb.QUALITIES,
             "format": tuple(sb.FORMATS), "frame_format": sb.FRAME_FORMATS,
             "preset": tuple(sb.PRESETS)}
    keyword = [
        ("tomogram", ModelsArg), ("storyboard", OpenFileNameArg), ("cxc", SaveFileNameArg),
        ("write_storyboard", SaveFileNameArg),
        ("dry_run", BoolArg), ("include_hidden", BoolArg), ("keep_labels", BoolArg),
        ("size", Int2Arg),
    ]
    for f in fields(Options):
        if f.name in enums:
            arg = EnumOf(enums[f.name])
        elif f.type in ("int", "Optional[int]"):
            arg = IntArg
        elif f.type in ("float", "Optional[float]"):
            arg = FloatArg
        elif f.type == "bool":
            arg = BoolArg
        else:
            arg = StringArg
        keyword.append((f.name, arg))
    desc = CmdDesc(
        required=[("output", SaveFileNameArg)], keyword=keyword,
        synopsis="slice through a tomogram, fade in its segmentations, record a movie",
    )
    register("tomoreveal", desc, tomoreveal, logger=logger)

    from .gallery import FITS

    views_desc = CmdDesc(
        required=[("output", SaveFileNameArg)],
        keyword=[
            ("tomogram", ModelsArg), ("views", StringArg), ("columns", IntArg),
            ("size", Int2Arg), ("supersample", IntArg), ("axis", EnumOf(tuple(sb.AXES))),
            ("rest_plane", IntArg), ("fit", EnumOf(FITS)), ("opaque_tomogram", BoolArg),
            ("label_size", IntArg), ("tiles_dir", SaveFolderNameArg),
            ("scalebar", StringArg), ("scalebar_label", StringArg),
            ("scalebar_color", StringArg),
            ("storyboard", OpenFileNameArg), ("cxc", SaveFileNameArg),
            ("dry_run", BoolArg), ("include_hidden", BoolArg),
        ],
        synopsis="save a gallery of camera views of a tomogram and its segmentations",
    )
    register("tomoviews", views_desc, tomoviews, logger=logger)

    bar_desc = CmdDesc(
        required=[("tomogram", ModelsArg)],
        keyword=[("length", FloatArg), ("label", StringArg), ("color", StringArg),
                 ("size", IntArg), ("thickness", IntArg), ("hide", BoolArg)],
        synopsis="put a labelled scale bar in the bottom right corner of a tomogram",
    )
    register("tomoscalebar", bar_desc, tomoscalebar, logger=logger)
