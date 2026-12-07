# Copyright (c) 2026, Kyle Dent
# SPDX-License-Identifier: Apache-2.0
"""Compile a scene description into a flat list of ChimeraX commands.

This module is pure Python: it imports nothing from ChimeraX, so the whole
storyboard logic can be tested anywhere.  The ChimeraX side (``cx.py``) only
has to (1) describe the open session as a :class:`Scene` and (2) run the
commands this module returns.  The same command list can be written to a
``.cxc`` file and replayed in a plain ChimeraX with no plugin installed.

The movie has four acts:

1. *sweep*  - the tomogram is shown as a single plane that slices through
   the volume; every segmentation layer is hidden.
2. *fly*    - (optional) the camera moves from the slicing view to the final
   view.
3. *reveal* - the layers fade in one after another, each with a legend entry.
4. *outro*  - spin or rock of the finished scene, then a short hold.
"""
from __future__ import annotations

import math

from dataclasses import dataclass, field, fields, asdict
from typing import List, Optional, Sequence, Tuple

AXES = "xyz"
SWEEPS = ("through", "bounce", "once")
#: Camera presets, as (tilt, turn) in degrees away from looking straight down
#: the sweep axis ("top", face-on to the slices).  Tilt leans the scene back
#: about the horizontal screen axis; turn then swings it about the vertical one.
VIEW_PRESETS = {
    "top": (0.0, 0.0),
    "bottom": (180.0, 0.0),
    "oblique": (55.0, 20.0),
    "oblique-left": (55.0, -20.0),
    "oblique-right": (55.0, 60.0),
    "high": (30.0, 20.0),
    "low": (75.0, 20.0),
    "front": (90.0, 0.0),
    "side": (90.0, 90.0),
}
INTRO_VIEWS = ("session",) + tuple(VIEW_PRESETS)  # or "TILT,TURN" in degrees
OUTROS = ("spin", "rock", "none")
REVEALS = ("fade", "pop")
#: when the layers appear: after the slicing, or during its last leg, as the
#: slice retreats to its resting plane
REVEAL_WHENS = ("after", "retreat")
LAYER_KINDS = ("volume", "object", "mixed")

#: what the ``transparency`` command acts on for a non-volume layer: atoms,
#: cartoons, surfaces, bonds, pseudobonds, rings and whole models
OBJECT_TARGETS = "acsbpfm"

#: Encoder quality levels, lowest to highest (ChimeraX's own scale).
QUALITIES = ("low", "fair", "medium", "good", "high", "higher", "highest")
#: Movie formats and the file suffix each is written with.
FORMATS = {"h264": "mp4", "vp8": "webm", "theora": "ogv", "mov": "mov",
           "avi": "avi", "wmv": "wmv", "apng": "png"}
FRAME_FORMATS = ("ppm", "png", "jpeg")
#: One word for size, smoothing, frame rate and quality together.  Anything
#: given alongside a preset overrides that part of it.
PRESETS = {
    "draft": dict(width=640, height=360, supersample=1, fps=15, quality="medium"),
    "standard": dict(width=1280, height=720, supersample=3, fps=25, quality="high"),
    "hd": dict(width=1920, height=1080, supersample=3, fps=30, quality="higher"),
    "4k": dict(width=3840, height=2160, supersample=2, fps=30, quality="highest"),
}

#: Suffixes that mark a layer name as a file name (a model is named after the
#: file it was opened from until someone renames it).
FILE_SUFFIXES = frozenset(
    "mrc mrcs rec map ccp4 em st ali hdf h5 hdf5 tif tiff nrrd am vtk zarr n5 cmap "
    "mod cmm star tbl stl obj ply glb gltf pdb cif mmcif ent mol2 sdf gz bz2 xz zst".split())

SESSION_VIEW = "tomoreveal_session"
#: hide / show again the scale bar a session came with
SCALEBAR_HIDE = "2dlabels scalebar visibility false"
SCALEBAR_SHOW = "2dlabels scalebar visibility true"
STEP_KINDS = ("hold", "sweep", "view", "reveal", "hide", "spin", "rock", "command")


class StoryboardError(ValueError):
    """A scene or option that cannot be turned into a movie."""


@dataclass
class Tomogram:
    """The greyscale volume that is sliced through.

    ``region`` is the displayed sub-region as inclusive voxel indices
    ``(imin, jmin, kmin, imax, jmax, kmax)``; the sweep keeps the in-plane
    extents and moves only along the sweep axis.
    """

    spec: str
    size: Tuple[int, int, int]
    region: Optional[Tuple[int, int, int, int, int, int]] = None
    rest_plane: Optional[int] = None  # plane shown in the session, if a single plane
    voxel: Optional[float] = None  # voxel size in scene units; exactly 1 means uncalibrated
    #: How the session draws the image, when known (see :func:`opaque_look`):
    #: ``[(value, brightness), ...]`` and one ``(r, g, b[, a])`` in 0..1 per level.
    image_levels: Optional[List[Tuple[float, float]]] = None
    image_colors: Optional[List[Tuple[float, ...]]] = None
    color_mode: str = ""  # ChimeraX colorMode, e.g. "auto8"
    transparency_depth: float = 0.5
    dim_transparent_voxels: bool = True
    brightness: float = 1.0
    data_min: Optional[float] = None

    def full_region(self) -> Tuple[int, int, int, int, int, int]:
        if self.region is not None:
            return tuple(self.region)
        nx, ny, nz = self.size
        return (0, 0, 0, nx - 1, ny - 1, nz - 1)


@dataclass
class Layer:
    """One thing that fades in: a segmentation class, a particle set, a model."""

    name: str
    spec: str
    kind: str = "volume"  # volume | object | mixed
    color: str = "#ffffff"  # used for the legend entry
    opacity: float = 1.0  # opacity the layer ends at
    recolor: bool = False  # apply ``color`` to the model, not only to the legend
    volume_style: str = "surface"  # which display style of a volume fades: surface | image

    def __post_init__(self):
        if self.kind not in LAYER_KINDS:
            raise StoryboardError(f"layer {self.name!r}: unknown kind {self.kind!r}")
        if self.volume_style not in ("surface", "image"):
            raise StoryboardError(f"layer {self.name!r}: unknown volume style {self.volume_style!r}")
        if not 0.0 < self.opacity <= 1.0:
            raise StoryboardError(f"layer {self.name!r}: opacity must be in (0, 1]")


@dataclass
class Scene:
    tomogram: Tomogram
    layers: List[Layer] = field(default_factory=list)
    background: Optional[Tuple[float, float, float]] = None  # the view's r, g, b in 0..1
    scalebar: Optional[float] = None  # length of the session's own scale bar, if it has one

    def text_color(self) -> str:
        """White on a dark background, black on a light one (unknown counts as dark)."""
        if self.background is None:
            return "white"
        r, g, b = self.background[:3]
        return "black" if 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.5 else "white"


@dataclass
class Options:
    """Everything adjustable about the movie.  All times are in seconds."""

    fps: int = 25
    width: int = 1280
    height: int = 720
    supersample: int = 3
    quality: str = "high"  # low | fair | medium | good | high | higher | highest
    bitrate: Optional[int] = None  # constant bit rate in kbit/s, instead of quality
    format: str = ""  # h264 | vp8 | theora | mov | avi | wmv | apng; default: from the file suffix
    frame_format: str = "ppm"  # ppm (fastest) | png (smaller, lossless) | jpeg (smallest, lossy)
    round_trip: bool = False  # append the frames in reverse, so the movie loops smoothly
    preset: str = ""  # draft | standard | hd | 4k
    frames_dir: str = ""  # where the uncompressed frames go while recording; default: the temp dir

    axis: str = "z"  # sweep axis
    sweep: str = "through"  # through: first->last->rest; bounce: rest->last->first->rest; once: first->last
    sweep_seconds: float = 8.0
    first_plane: Optional[int] = None  # default: start of the displayed region
    last_plane: Optional[int] = None  # default: end of the displayed region
    rest_plane: Optional[int] = None  # default: the session's plane, else the middle
    lead_in_seconds: float = 0.5  # still frames before the sweep starts

    intro_view: str = "session"  # camera while slicing: session, a preset, or "TILT,TURN"
    final_view: str = "session"  # camera for the reveal and outro: session, a preset, or "TILT,TURN"
    fly_seconds: float = 2.0  # camera move from the intro view to the final view

    reveal: str = "fade"  # fade | pop
    reveal_when: str = "after"  # after (the slicing) | retreat (while the slice moves back)
    retreat_seconds: Optional[float] = None  # how long the retreat takes; default: the slice's own speed
    fade_seconds: float = 1.5
    hold_seconds: float = 1.0  # pause after each layer

    outro: str = "spin"  # spin | rock | none
    outro_seconds: float = 8.0
    rock_degrees: float = 30.0
    end_hold_seconds: float = 1.0

    opaque_tomogram: bool = True  # draw the slice opaque so fading layers blend over it

    legend: bool = True  # legend entry per layer
    legend_filenames: bool = False  # also list layers whose name is only a file name
    scalebar: str = "none"  # none | auto (the session's bar, if any) | a length in scene units
    scalebar_label: str = ""  # text beside the bar; "" = its length, "none" = no text
    scalebar_color: str = "white"
    title: str = ""  # caption shown for the whole movie
    label_size: Optional[int] = None  # legend text height in movie pixels; default height / 30

    def validate(self) -> None:
        def choice(name, allowed):
            if getattr(self, name) not in allowed:
                raise StoryboardError(
                    f"{name} must be one of {', '.join(allowed)}; got {getattr(self, name)!r}"
                )

        choice("axis", tuple(AXES))
        choice("sweep", SWEEPS)
        view_angles(self.intro_view)
        view_angles(self.final_view)
        choice("outro", OUTROS)
        choice("reveal", REVEALS)
        choice("reveal_when", REVEAL_WHENS)
        choice("quality", QUALITIES)
        choice("frame_format", FRAME_FORMATS)
        if self.format:
            choice("format", tuple(FORMATS))
        if self.preset:
            choice("preset", tuple(PRESETS))
        if self.bitrate is not None and self.bitrate < 1:
            raise StoryboardError("bitrate must be at least 1 kbit/s")
        if self.fps < 1:
            raise StoryboardError("fps must be at least 1")
        if self.width < 2 or self.height < 2:
            raise StoryboardError("width and height must be at least 2")
        if self.width % 2 or self.height % 2:
            raise StoryboardError("width and height must be even (H.264 requires it)")
        if self.supersample < 1:
            raise StoryboardError("supersample must be at least 1")
        for f in fields(self):
            value = getattr(self, f.name)
            if f.name.endswith("_seconds") and value is not None and value < 0:
                raise StoryboardError(f"{f.name} must not be negative")

    def updated(self, **changes) -> "Options":
        """A copy with ``changes`` applied; unknown names are an error."""
        known = {f.name: f for f in fields(self)}
        values = asdict(self)
        preset = changes.get("preset")
        if preset:  # the preset first, so anything given with it overrides it
            if preset not in PRESETS:
                raise StoryboardError(
                    f"unknown preset {preset!r}; use one of {', '.join(PRESETS)}")
            values.update(PRESETS[preset])
        for key, value in changes.items():
            if key not in known:
                raise StoryboardError(
                    f"unknown option {key!r}; known options: {', '.join(sorted(known))}"
                )
            if value is not None:
                values[key] = value
        return Options(**values)


@dataclass
class Act:
    """One named stretch of the movie; ``frames`` is how long it lasts."""

    name: str
    frames: int
    commands: List[str] = field(default_factory=list)


@dataclass
class Storyboard:
    setup: List[str]
    acts: List[Act]
    finish: List[str]
    fps: int
    steps: List[dict] = field(default_factory=list)  # the editable sequence it was compiled from
    scene: Optional["Scene"] = None
    options: Optional["Options"] = None

    def toml(self) -> str:
        """The storyboard as an editable file: movie settings, layers, steps."""
        return storyboard_toml(self.scene, self.options, self.steps)

    @property
    def frames(self) -> int:
        return sum(a.frames for a in self.acts)

    @property
    def seconds(self) -> float:
        return self.frames / self.fps

    def commands(self) -> List[str]:
        out = list(self.setup)
        for act in self.acts:
            out.append(f"# --- {act.name}: {act.frames} frames")
            out.extend(act.commands)
        out.extend(self.finish)
        return out

    def summary(self) -> str:
        lines = []
        t = 0
        for act in self.acts:
            lines.append(
                f"{t / self.fps:7.2f} s  {act.frames:5d} frames  {act.name}"
            )
            t += act.frames
        lines.append(f"{t / self.fps:7.2f} s  {t:5d} frames  total")
        return "\n".join(lines)

    def cxc(self) -> str:
        head = [
            "# ChimeraX command script written by tomo-reveal.",
            "# Open the same session (same model numbers), then: open thisfile.cxc",
            "",
        ]
        return "\n".join(head + self.commands()) + "\n"


# ---------------------------------------------------------------------------
# helpers


def n_frames(seconds: float, fps: int) -> int:
    return int(round(seconds * fps))


def smoothstep(t: float) -> float:
    t = min(1.0, max(0.0, t))
    return t * t * (3.0 - 2.0 * t)


def sweep_planes(waypoints: Sequence[int], frames: int) -> List[int]:
    """Plane index for each of ``frames`` frames, moving at constant speed
    through ``waypoints``.  The first frame shows the first waypoint and the
    last frame the last one."""
    if frames <= 0:
        return []
    pts = list(waypoints)
    if len(pts) == 1 or frames == 1:
        return [pts[-1]] * frames
    legs = [abs(b - a) for a, b in zip(pts, pts[1:])]
    total = sum(legs)
    if total == 0:
        return [pts[0]] * frames
    planes = []
    for f in range(frames):
        d = total * f / (frames - 1)
        for (a, b), leg in zip(zip(pts, pts[1:]), legs):
            if d <= leg or (a, b) == (pts[-2], pts[-1]):
                frac = 0.0 if leg == 0 else min(1.0, d / leg)
                planes.append(int(round(a + (b - a) * frac)))
                break
            d -= leg
    return planes


def looks_like_file_name(name: str) -> bool:
    """True for "membranes.mrc" or "map.mrc.gz"; False for "Membranes" or "class 2"."""
    stem, dot, suffix = name.strip().rpartition(".")
    return bool(dot and stem) and suffix.lower() in FILE_SUFFIXES


def scalebar_text(length: float, voxel: Optional[float]) -> str:
    """The bar's length in words.  Scene units are angstroms when the volume
    is calibrated; a voxel size of exactly 1 means nobody set it, and the
    length is then only a count of voxels."""
    if voxel is not None and abs(voxel - 1.0) < 1e-9:
        return f"{length:g} px"
    if length >= 10000:
        return f"{length / 10000:g} \u00b5m"
    if length >= 100:
        return f"{length / 10:g} nm"
    return f"{length:g} \u00c5"


def scalebar_commands(scene: Scene, scalebar="none", label: str = "", color: str = "white",
                      size: int = 16) -> Tuple[List[str], List[str]]:
    """(place, hide): the commands that put the scale bar, with its length
    written above it in bold, in the bottom right corner of the tomogram as
    it is seen now, and those that hide it while the camera moves.  Both are
    empty when there is no bar; with the bar off, ``place`` is
    ``[SCALEBAR_HIDE]`` if the session has a bar of its own to put away.  ``tomoscalebar`` is this package's command:
    where the corner is on screen is only known once the view is set."""
    tomo = scene.tomogram
    wanted = str(scalebar).strip().lower()
    if wanted in ("none", "off", "false"):
        return ([SCALEBAR_HIDE] if scene.scalebar else []), []
    if wanted == "auto":
        length = scene.scalebar
        if not length:
            return [], []
    else:
        try:
            length = float(wanted)
        except ValueError:
            raise StoryboardError(
                f"scalebar must be auto, none or a length, not {scalebar!r}") from None
        if length <= 0:
            raise StoryboardError("the scale bar's length must be positive")
    text = "" if label.strip().lower() == "none" else (label or scalebar_text(length, tomo.voxel))
    place = f"tomoscalebar {tomo.spec} length {length:g} color {color} size {size}"
    if text:
        place += f" label {_quote(text)}"
    return [place], [f"tomoscalebar {tomo.spec} hide true"]


def view_angles(view: str) -> Optional[Tuple[float, float]]:
    """(tilt, turn) in degrees for a camera preset or a "TILT,TURN" string;
    None for "session" (keep the camera the session has)."""
    if view == "session":
        return None
    if view in VIEW_PRESETS:
        return VIEW_PRESETS[view]
    try:
        tilt, turn = (float(v) for v in view.split(","))
    except ValueError:
        raise StoryboardError(
            f"unknown view {view!r}; use session, {', '.join(VIEW_PRESETS)}, "
            'or "TILT,TURN" in degrees'
        ) from None
    return tilt, turn


def fly_waypoints(start: str, end: str, frames: int, step: float = 12.0) -> List[Tuple[str, int]]:
    """The camera's path from view ``start`` to view ``end`` over ``frames``,
    as (view, frames to reach it) pairs ending at ``end``.

    Going straight from one fitted view to another is not enough: both ends
    fit the frame, but half way round the near edge of the volume swings
    towards the camera and is cut off by the frame.  So the turn is broken
    into legs of at most ``step`` degrees through intermediate views, each of
    which is itself fitted.  A view without angles (the session's own camera)
    cannot be interpolated and is flown to directly.
    """
    a, b = view_angles(start), view_angles(end)
    if a is None or b is None or frames < 2:
        return [(end, frames)]
    legs = max(1, min(frames, math.ceil(max(abs(b[0] - a[0]), abs(b[1] - a[1])) / step)))
    out = []
    for i in range(1, legs + 1):
        t = i / legs
        view = end if i == legs else f"{a[0] + t * (b[0] - a[0]):.5g},{a[1] + t * (b[1] - a[1]):.5g}"
        out.append((view, round(i * frames / legs) - round((i - 1) * frames / legs)))
    return out


def view_commands(view: str, axis: str, fit: str, shown: float, name: str) -> List[str]:
    """Commands that point the camera at preset ``view``, fit it to ``fit``
    (a model spec, or "" for everything displayed) and save it as ``name``."""
    tilt, turn = view_angles(view)
    out = ["view orient"]  # look down z
    if axis == "x":
        out.append("turn y 90")
    elif axis == "y":
        out.append("turn x 90")
    if tilt:
        out.append(f"turn x {-tilt:g}")
    if turn:
        out.append(f"turn y {turn:g}")
    out.append(f"view {fit}".rstrip())
    if shown < 0.999:  # the frame shows less height than the window: back off to fit
        out.append(f"zoom {shown:.4f}")
    out.append(f"view name {name}")
    return out


def volume_box(tomo: Tomogram) -> Tuple[int, int, int, int, int, int]:
    """The displayed region, with any axis shown as a single plane opened up
    to its whole length."""
    box = list(tomo.full_region())
    for a in range(3):
        if box[a] == box[a + 3]:
            box[a], box[a + 3] = 0, tomo.size[a] - 1
    return tuple(box)


def region_command(tomo: Tomogram, axis: str, plane: int) -> str:
    lo = list(volume_box(tomo)[:3])
    hi = list(volume_box(tomo)[3:])
    a = AXES.index(axis)
    lo[a] = hi[a] = plane
    return f"volume {tomo.spec} region {','.join(str(v) for v in lo + hi)}"


def _hex01(rgb) -> str:
    return "#%02x%02x%02x" % tuple(min(255, max(0, round(255 * float(c)))) for c in rgb[:3])


def opaque_look(tomo: Tomogram, background, samples: int = 8) -> Optional[Tuple[str, str]]:
    """Options for ``volume`` that draw the image opaque yet looking as the
    session shows it, and the options that put the session's look back.

    ChimeraX's default image mode is translucent: a voxel's opacity rises with
    its brightness, so a single plane lets the background through and reads
    much lighter than its colours say (a dim grey plane over white is light
    grey).  Drawn opaque with the same levels, the plane turns dark.  This
    works out the colour each data value ends up with over ``background`` and
    writes it as an opaque colour ramp.

    For one plane, ChimeraX gives a voxel of brightness ``b`` the opacity
    ``1 - (1 - b) ** (1 / transparency_depth)``.  Returns ``None`` when the
    session's look is unknown or is already opaque.
    """
    if not tomo.image_levels or not tomo.image_colors or background is None:
        return None
    if len(tomo.image_levels) != len(tomo.image_colors):
        return None
    if not tomo.color_mode.startswith("auto"):
        return None  # opaque, or a mode whose blending is not modelled here
    bg = [float(c) for c in background[:3]]
    pairs = sorted(zip(tomo.image_levels, tomo.image_colors), key=lambda lc: lc[0][0])
    depth = tomo.transparency_depth

    def shown(brightness, color):
        alpha0 = min(1.0, max(0.0, brightness * (color[3] if len(color) > 3 else 1.0)))
        alpha = 1.0 if depth <= 0 or alpha0 >= 1 else 1.0 - (1.0 - alpha0) ** (1.0 / depth)
        out = []
        for c, b in zip(color[:3], bg):
            lit = float(c) * brightness * tomo.brightness
            out.append(min(1.0, (alpha * lit if tomo.dim_transparent_voxels else lit) + (1.0 - alpha) * b))
        return out

    ramp = []  # (value, colour), ascending
    for ((v0, b0), c0), ((v1, b1), c1) in zip(pairs, pairs[1:]):
        for k in range(samples):
            t = k / samples
            color = [x + t * (y - x) for x, y in zip(c0, c1)]
            ramp.append((v0 + t * (v1 - v0), shown(b0 + t * (b1 - b0), color)))
    (v_last, b_last), c_last = pairs[-1]
    ramp.append((v_last, shown(b_last, c_last)))
    # Below the lowest level the session shows nothing, so the background.
    v_low = pairs[0][0][0]
    span = (v_last - v_low) or 1.0
    far = min(v_low - span, (tomo.data_min if tomo.data_min is not None else v_low) - span)
    ramp = [(far, bg), (v_low - 1e-4 * span, bg)] + ramp
    look = "colorMode opaque8 brightness 1 " + " ".join(
        f"level {v:.9g},1 color {_hex01(c)}" for v, c in ramp)
    restore = f"colorMode {tomo.color_mode} brightness {tomo.brightness:g} " + " ".join(
        f"level {v:.9g},{b:.6g} color {_hex01(c)}" for (v, b), c in zip(tomo.image_levels, tomo.image_colors))
    return look, restore


def alpha_commands(layer: Layer, alpha: float) -> List[str]:
    """Commands that set a layer's opacity to ``alpha`` (0 hidden .. 1 opaque)."""
    alpha = min(1.0, max(0.0, alpha))
    out = []
    if layer.kind in ("volume", "mixed"):
        # "change <style>" keeps the command valid when a volume shows both styles
        out.append(f"volume {layer.spec} change {layer.volume_style} "
                   f"transparency {1.0 - alpha:.3f}")
    if layer.kind in ("object", "mixed"):
        out.append(f"transparency {layer.spec} {100.0 * (1.0 - alpha):.1f} target {OBJECT_TARGETS}")
    return out


def movie_format(output: str, format: str = "") -> str:
    """The format ``output`` will be written in; refuses a suffix that does
    not belong to it, so a file is never mislabelled."""
    suffix = output.rsplit(".", 1)[-1].lower() if "." in output else ""
    by_suffix = {v: k for k, v in FORMATS.items()}
    listing = ", ".join(f".{v} ({k})" for k, v in FORMATS.items())
    if not format:
        if suffix not in by_suffix:
            raise StoryboardError(
                f"cannot tell the movie format from {output!r}; use one of {listing}")
        return by_suffix[suffix]
    if FORMATS[format] != suffix:
        raise StoryboardError(
            f"format {format} is written as .{FORMATS[format]}, but the output is {output!r}")
    return format


def _quote(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', "'") + '"'


def _sweep_range(tomo: Tomogram, o: Options) -> Tuple[int, int, int]:
    a = AXES.index(o.axis)
    region = tomo.full_region()
    lo, hi = region[a], region[a + 3]
    n = tomo.size[a]
    single_plane = lo == hi
    if single_plane:  # the session shows one plane: sweep the whole axis
        session_plane = lo
        lo, hi = 0, n - 1
    else:
        session_plane = tomo.rest_plane
    first = lo if o.first_plane is None else o.first_plane
    last = hi if o.last_plane is None else o.last_plane
    for name, v in (("first_plane", first), ("last_plane", last)):
        if not 0 <= v < n:
            raise StoryboardError(f"{name} {v} is outside the volume (0..{n - 1} along {o.axis})")
    if o.rest_plane is not None:
        rest = o.rest_plane
    elif session_plane is not None and min(first, last) <= session_plane <= max(first, last):
        rest = session_plane
    else:
        rest = (first + last) // 2
    if not 0 <= rest < n:
        raise StoryboardError(f"rest_plane {rest} is outside the volume (0..{n - 1} along {o.axis})")
    return first, last, rest


# ---------------------------------------------------------------------------
# steps: the editable sequence
#
# A movie is a list of steps, each a small dict with a "do" key:
#
#   hold     seconds
#   sweep    planes = [a, b, ...] (waypoints), seconds, axis
#   view     view = session | preset | "TILT,TURN", seconds (0 = cut), fit = all | tomogram
#   reveal   layer, fade, hold, opacity, legend
#   hide     layer, fade, hold
#   spin     degrees, seconds, axis
#   rock     degrees, seconds, axis
#   command  run = "one ChimeraX command" or [several], seconds
#
# Any step may carry a "name" that is shown in the storyboard listing.
# The options that describe the acts (sweep, intro_view, outro, ...) are only
# a short way of writing the default list; see default_steps().

_STEP_KEYS = {
    "hold": {"seconds"},
    "sweep": {"planes", "seconds", "axis", "reveal", "fade", "legend"},
    "view": {"view", "seconds", "fit"},
    "reveal": {"layer", "fade", "hold", "opacity", "legend"},
    "hide": {"layer", "fade", "hold"},
    "spin": {"degrees", "seconds", "axis"},
    "rock": {"degrees", "seconds", "axis"},
    "command": {"run", "seconds"},
}


def default_steps(scene: Scene, options: Options) -> List[dict]:
    """The sequence the options describe: sweep, fly, reveal each layer, outro."""
    o = options
    first, last, rest = _sweep_range(scene.tomogram, o)
    if o.sweep == "through":
        waypoints = [first, last, rest]
    elif o.sweep == "bounce":
        waypoints = [rest, last, first, rest]
    else:  # once
        waypoints = [first, last]
    steps: List[dict] = []
    fly = o.intro_view != "session" and o.intro_view != o.final_view
    if fly:
        steps.append({"do": "view", "view": o.intro_view, "seconds": 0, "fit": "tomogram"})
    elif o.final_view != "session":
        steps.append({"do": "view", "view": o.final_view, "seconds": 0})
    if o.lead_in_seconds:
        steps.append({"do": "hold", "seconds": o.lead_in_seconds, "name": "lead-in"})
    sweep_seconds = max(o.sweep_seconds, 1.0 / o.fps)
    names = [layer.name for layer in scene.layers]
    if o.reveal_when == "retreat":
        # the last leg that moves is the retreat; the time is shared by distance,
        # so the slice keeps one speed through both steps
        legs = [abs(b - a) for a, b in zip(waypoints, waypoints[1:])]
        moving = [i for i, d in enumerate(legs) if d]
        if not moving:
            raise StoryboardError("the slice does not move, so there is no retreat to reveal during")
        k = moving[-1]
        back = sweep_seconds * legs[k] / sum(legs)
        if k > 0:
            steps.append({"do": "sweep", "axis": o.axis, "planes": waypoints[:k + 1],
                          "seconds": max(sweep_seconds - back, 1.0 / o.fps)})
        if o.retreat_seconds is not None:  # a slower retreat leaves room for a slower fade
            back = o.retreat_seconds
        retreat = {"do": "sweep", "axis": o.axis, "planes": waypoints[k:k + 2],
                   "seconds": max(back, 1.0 / o.fps), "reveal": names,
                   "fade": o.fade_seconds if o.reveal == "fade" else 0,
                   "name": "retreat, layers fading in"}
        steps.append(retreat)
    else:
        steps.append({"do": "sweep", "axis": o.axis, "planes": waypoints, "seconds": sweep_seconds})
    if fly:
        steps.append({"do": "view", "view": o.final_view,
                      "seconds": max(o.fly_seconds, 1.0 / o.fps), "name": "fly to final view"})
    for layer in scene.layers if o.reveal_when == "after" else []:
        fade = o.fade_seconds if o.reveal == "fade" else 0
        hold = o.hold_seconds
        if n_frames(fade, o.fps) + n_frames(hold, o.fps) == 0:
            hold = 1.0 / o.fps  # a layer occupies at least one frame
        steps.append({"do": "reveal", "layer": layer.name, "fade": fade, "hold": hold})
    if o.outro == "spin" and o.outro_seconds:
        steps.append({"do": "spin", "degrees": 360, "seconds": o.outro_seconds})
    elif o.outro == "rock" and o.outro_seconds:
        steps.append({"do": "rock", "degrees": o.rock_degrees, "seconds": o.outro_seconds})
    if o.end_hold_seconds:
        steps.append({"do": "hold", "seconds": o.end_hold_seconds, "name": "end hold"})
    return steps


def check_steps(steps: Sequence[dict]) -> None:
    """Refuse a step list with unknown kinds or keys, naming what is allowed."""
    if not steps:
        raise StoryboardError("the storyboard has no steps")
    for n, step in enumerate(steps, 1):
        if not isinstance(step, dict) or "do" not in step:
            raise StoryboardError(f'step {n} has no "do" entry')
        kind = step["do"]
        if kind not in STEP_KINDS:
            raise StoryboardError(
                f'step {n}: unknown do = {kind!r}; use one of {", ".join(STEP_KINDS)}')
        unknown = set(step) - _STEP_KEYS[kind] - {"do", "name"}
        if unknown:
            raise StoryboardError(
                f"step {n} ({kind}): unknown entry {', '.join(sorted(unknown))}; "
                f"allowed: {', '.join(sorted(_STEP_KEYS[kind]))}")
        for key in ("seconds", "fade", "hold"):
            if key in step and not (isinstance(step[key], (int, float)) and step[key] >= 0):
                raise StoryboardError(f"step {n} ({kind}): {key} must be a number, 0 or more")


def find_layer(layers: Sequence[Layer], wanted, n: int) -> Layer:
    """The layer a step names: by name (case does not matter) or by model spec."""
    if wanted is None:
        raise StoryboardError(f'step {n} has no "layer" entry')
    text = str(wanted)
    for layer in layers:
        if layer.name == text or layer.spec == text:
            return layer
    matches = [layer for layer in layers if layer.name.lower() == text.lower()]
    if len(matches) == 1:
        return matches[0]
    known = ", ".join(f"{layer.name!r} ({layer.spec})" for layer in layers)
    raise StoryboardError(f"step {n}: no layer {text!r}; the layers are {known}")


def _axis_of(step: dict, default: str, n: int) -> str:
    axis = step.get("axis", default)
    if axis not in AXES:
        raise StoryboardError(f"step {n}: axis must be x, y or z; got {axis!r}")
    return axis


def _toml_value(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return f"{value:g}" if isinstance(value, float) else str(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def storyboard_toml(scene: Scene, options: Options, steps: Sequence[dict]) -> str:
    """An editable storyboard file: the movie settings, what is what, and the
    sequence of steps.  Reading it back gives the same movie."""
    o = options
    out = [
        "# tomo-reveal storyboard.  Edit, then record with:",
        "#     tomo-reveal movie ... --storyboard thisfile.toml",
        "#     tomoreveal movie.mp4 storyboard thisfile.toml        (inside ChimeraX)",
        "",
        "# --- the movie file",
    ]
    for key in ("fps", "width", "height", "supersample", "quality"):
        out.append(f"{key} = {_toml_value(getattr(o, key))}")
    out.append("# quality: " + " | ".join(QUALITIES) + ";  preset: " + " | ".join(PRESETS))
    if o.bitrate:
        out.append(f"bitrate = {o.bitrate}")
    else:
        out.append("# bitrate = 8000        # constant kbit/s, instead of quality")
    for key, default in (("format", ""), ("frame_format", "ppm"), ("round_trip", False),
                         ("frames_dir", "")):
        if getattr(o, key) != default:
            out.append(f"{key} = {_toml_value(getattr(o, key))}")
    out += ["", "# --- caption and legend",
            f"title = {_toml_value(o.title)}",
            f"legend = {_toml_value(o.legend)}",
            f"legend_filenames = {_toml_value(o.legend_filenames)}",
            f"scalebar = {_toml_value(str(o.scalebar))}"
            "   # none | auto (the session's own) | a length in scene units",
            f"scalebar_label = {_toml_value(o.scalebar_label)}"
            '   # "" = the length, "none" = no text',
            f"scalebar_color = {_toml_value(o.scalebar_color)}"]
    if o.label_size:
        out.append(f"label_size = {o.label_size}")
    else:
        out.append(f"# label_size = {max(8, o.height // 30)}     # text height in movie pixels")
    out.append(f"opaque_tomogram = {_toml_value(o.opaque_tomogram)}")
    out += ["", "# --- what is what.  Steps refer to a layer by its name.",
            f"tomogram = {_toml_value(scene.tomogram.spec)}"]
    for layer in scene.layers:
        out += ["", "[[layer]]",
                f"name = {_toml_value(layer.name)}",
                f"models = {_toml_value(layer.spec)}",
                f"opacity = {_toml_value(round(layer.opacity, 3))}",
                f"# color = {_toml_value(layer.color)}      # uncomment to recolour the models"]
    n = scene.tomogram.size
    out += [
        "",
        "# --- the sequence.  Steps run in order; reorder, repeat, delete or add them.",
        "# All times are seconds.  Every layer starts hidden.",
        "#",
        '#   do = "hold"     seconds',
        f'#   do = "sweep"    planes = [first, ..., last] (0..{n[2] - 1} along z; x {n[0]}, y {n[1]}),',
        '#                   seconds, axis = "x" | "y" | "z";  reveal = ["layer", ...] fades',
        '#                   those layers in while the slice moves, one after another',
        '#                   (fade = seconds each; default: they share the sweep)',
        '#   do = "view"     view = "session" | "' + '" | "'.join(VIEW_PRESETS) + '" | "TILT,TURN",',
        '#                   seconds (0 = cut), fit = "all" | "tomogram"',
        '#   do = "reveal"   layer, fade, hold, opacity, legend = true | false',
        '#   do = "hide"     layer, fade, hold',
        '#   do = "spin"     degrees, seconds, axis',
        '#   do = "rock"     degrees, seconds, axis',
        '#   do = "command"  run = "any ChimeraX command" (or a list of them), seconds',
        "#",
        '# Any step may have name = "..." to label it in the storyboard listing.',
    ]
    order = ("do", "name", "layer", "view", "fit", "axis", "planes", "reveal", "degrees", "run",
             "fade", "hold", "opacity", "legend", "seconds")
    for step in steps:
        out += ["", "[[step]]"]
        for key in sorted(step, key=lambda k: order.index(k) if k in order else len(order)):
            out.append(f"{key} = {_toml_value(step[key])}")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------------------
# the compiler


def compile_storyboard(scene: Scene, options: Options, output: str,
                       window: Optional[Tuple[int, int]] = None,
                       steps: Optional[Sequence[dict]] = None) -> Storyboard:
    """Turn ``scene`` + ``options`` into a :class:`Storyboard` that records
    ``output`` (the suffix picks the format: .mp4, .webm, .mov, ...).

    ``steps`` is the sequence to record; without it the options are expanded
    by :func:`default_steps`.

    ``window`` is the size of the graphics window when it is not the movie's
    size (a desktop window is limited by the screen and is left alone).
    ChimeraX renders a frame of another shape by keeping the horizontal field
    of view and cropping or extending vertically, and it scales 2D label text
    by the width ratio; the legend and the fitted views are compensated so the
    movie looks the same whatever the window.
    """
    o = options
    o.validate()
    fmt = movie_format(output, o.format)
    win_w, win_h = window or (o.width, o.height)
    if win_w < 1 or win_h < 1:
        raise StoryboardError(f"bad window size {win_w}x{win_h}")
    same_window = (win_w, win_h) == (o.width, o.height)
    # fraction of the window's height that the movie frame shows
    shown = (win_w / win_h) / (o.width / o.height)
    label_size = o.label_size or max(8, o.height // 30)  # in movie pixels
    label_px = max(1, round(label_size * win_w / o.width))  # in window pixels
    title_px = max(1, round((label_size + 4) * win_w / o.width))

    def win_y(y_movie: float) -> float:
        """Window fraction that lands at height ``y_movie`` of the movie frame."""
        return 0.5 + (y_movie - 0.5) * shown

    tomo = scene.tomogram
    layers = scene.layers
    if not layers:
        raise StoryboardError("no segmentation layers to reveal")
    if tomo.spec in [layer.spec for layer in layers]:
        raise StoryboardError(f"{tomo.spec} is both the tomogram and a layer")
    steps = [dict(step) for step in (steps if steps is not None else default_steps(scene, o))]
    check_steps(steps)

    # ---- first pass: the planes swept and the camera views used
    box = list(volume_box(tomo))
    swept = {}
    first_plane = None
    for n, step in enumerate(steps, 1):
        if step["do"] != "sweep":
            continue
        axis = _axis_of(step, o.axis, n)
        planes = step.get("planes")
        if not planes or not all(isinstance(p, int) and not isinstance(p, bool) for p in planes):
            raise StoryboardError(f"step {n} (sweep): planes must be a list of plane numbers")
        size = tomo.size[AXES.index(axis)]
        for plane in planes:
            if not 0 <= plane < size:
                raise StoryboardError(
                    f"step {n} (sweep): plane {plane} is outside the volume (0..{size - 1} along {axis})")
        swept.setdefault(axis, []).extend(planes)
        if first_plane is None:
            first_plane = (axis, planes[0])
    for axis, planes in swept.items():
        a = AXES.index(axis)
        box[a], box[a + 3] = min(planes), max(planes)
    if first_plane is None:  # no sweep at all: rest on the usual plane
        first_plane = (o.axis, _sweep_range(tomo, o)[2])
    fit_axis = first_plane[0]
    box_region = f"volume {tomo.spec} region {','.join(str(v) for v in box)}"

    views = {}  # (view, fit) -> saved view name

    def view_name(step: dict, n: int) -> str:
        view = str(step.get("view", "session"))
        fit = step.get("fit", "all")
        if fit not in ("all", "tomogram"):
            raise StoryboardError(f'step {n} (view): fit must be "all" or "tomogram"')
        if view_angles(view) is None:
            return SESSION_VIEW
        return views.setdefault((view, fit), f"tomoreveal_view{len(views) + 1}")

    paths = {}  # step number -> [(saved view name, frames)] for a camera move
    at = "session"  # the view the camera is in as the steps go by
    for n, step in enumerate(steps, 1):
        if step["do"] == "view":
            try:
                saved = view_name(step, n)
                target = str(step.get("view", "session"))
                frames = n_frames(step.get("seconds", 0), o.fps)
                path = fly_waypoints(at, target, frames)
                paths[n] = [(view_name({"view": v}, n), f) for v, f in path[:-1]] + [(saved, path[-1][1])]
                at = target
            except StoryboardError as e:
                raise StoryboardError(f"step {n}: {e}") from None

    # ---- setup: remember the session's look, define the views, strip the scene back
    look = opaque_look(tomo, scene.background) if o.opaque_tomogram else None
    setup = [
        "# --- setup",
        f"windowsize {win_w} {win_h}" if same_window
        else f"# compiled for a {win_w} x {win_h} graphics window",
        f"view name {SESSION_VIEW}",
        f"volume {tomo.spec} show style image maximumIntensityProjection false"
        + (" " + (look[0] if look else "colorMode opaque8") if o.opaque_tomogram else ""),
    ]
    # Views are fitted to the whole swept box, not to one plane of it: in a
    # perspective view the planes nearer the camera would overflow the frame.
    # Those fitted to everything are defined while the layers are displayed.
    if views:
        setup.append(box_region)
    for (view, fit), name in views.items():
        if fit == "all":
            setup += view_commands(view, fit_axis, "", shown, name)
    for layer in layers:
        if layer.recolor:
            if layer.kind in ("volume", "mixed"):
                setup.append(f"volume {layer.spec} change {layer.volume_style} color {layer.color}")
            if layer.kind in ("object", "mixed"):
                setup.append(f"color {layer.spec} {layer.color}")
        setup.append(f"hide {layer.spec} models")
    for (view, fit), name in views.items():
        if fit == "tomogram":
            setup += view_commands(view, fit_axis, tomo.spec, shown, name)
    if views:
        setup.append(f"view {SESSION_VIEW}")
    setup.append(region_command(tomo, *first_plane))

    # legend layout: positions are fractions of the window, text sizes are pixels
    line = 1.45 * label_size / o.height
    y = 1.0 - 0.03
    if o.title:
        y -= 1.2 * (label_size + 4) / o.height
        setup.append(
            f"2dlabels text {_quote(o.title)} color {scene.text_color()} size {title_px} "
            f"xpos 0.03 ypos {win_y(y):.3f}"
        )
        y -= 0.4 * line

    bar_place, bar_hide = scalebar_commands(scene, o.scalebar, o.scalebar_label,
                                            o.scalebar_color, title_px)
    bar_put_away = bar_place == [SCALEBAR_HIDE]
    if bar_put_away:  # once, and shown again when the movie is done
        setup.append(SCALEBAR_HIDE)
        bar_place = []

    # ---- second pass: the steps.  Anything before the first frame is setup.
    acts: List[Act] = []
    current = {first_plane[0]: first_plane[1]}
    in_legend = set()
    recording = False

    def legend_entry(layer: Layer, wanted) -> List[str]:
        """The legend line for ``layer``, the first time it is asked for."""
        nonlocal y
        listed = o.legend and (o.legend_filenames or not looks_like_file_name(layer.name))
        if not (listed if wanted is None else wanted) or layer.spec in in_legend:
            return []
        in_legend.add(layer.spec)
        y -= line
        return [f"2dlabels text {_quote(layer.name)} color {layer.color} "
                f"size {label_px} xpos 0.03 ypos {win_y(y):.3f}"]

    def emit(name: str, frames: int, cmds: List[str]) -> None:
        nonlocal recording
        if frames == 0 and not recording:
            setup.extend(cmds)  # e.g. a starting view: no frames, so part of the setup
            return
        if not recording:
            setup.extend(bar_place)  # for the view the movie opens on
            setup.append(
                f"movie record size {o.width},{o.height} supersample {o.supersample}"
                + (f" format {o.frame_format}" if o.frame_format != "ppm" else "")
                + (f" directory {_quote(o.frames_dir)}" if o.frames_dir else ""))
            recording = True
        acts.append(Act(name, frames, cmds))

    for n, step in enumerate(steps, 1):
        kind = step["do"]
        frames = n_frames(step.get("seconds", 0), o.fps)
        cmds: List[str] = []
        if kind == "hold":
            name = "hold"
            if frames:
                cmds.append(f"wait {frames}")
        elif kind == "sweep":
            axis = _axis_of(step, o.axis, n)
            planes = step["planes"]
            name = f"sweep {axis} {' > '.join(str(p) for p in planes)}"
            sequence = sweep_planes(planes, frames) if frames else [planes[-1]]
            wanted = step.get("reveal") or []
            if isinstance(wanted, str):
                wanted = [wanted]
            fading = [find_layer(layers, w, n) for w in wanted]
            if fading:
                name += f", {len(fading)} layer{'s' if len(fading) > 1 else ''} fading in"
            # Each layer fades for ``fade`` (by default an equal share of the sweep, so
            # they follow one another).  The starts are spread evenly so that the last
            # fade ends with the sweep: a fade longer than a share overlaps the next.
            share = max(1, frames // max(1, len(fading)))
            fade = share if "fade" not in step else n_frames(step["fade"], o.fps)
            fade = min(fade, frames)
            room = frames - fade
            starts = [round(i * room / max(1, len(fading) - 1)) for i in range(len(fading))]
            pending = 0
            for f, plane in enumerate(sequence):
                change = []
                if current.get(axis) != plane or set(current) != {axis}:
                    change.append(region_command(tomo, axis, plane))
                    current = {axis: plane}
                for layer, start in zip(fading, starts):
                    length = min(fade, frames - start) if frames else 0
                    if f == start:  # shown before this frame is drawn
                        change += alpha_commands(layer, 0.0 if length else layer.opacity)
                        change.append(f"show {layer.spec} models")
                        change += legend_entry(layer, step.get("legend"))
                    if length and start <= f < start + length:
                        change += alpha_commands(
                            layer, layer.opacity * smoothstep((f - start + 1) / length))
                if change:
                    if pending:
                        cmds.append(f"wait {pending}")
                        pending = 0
                    cmds += change
                pending += 1 if frames else 0
            if pending:
                cmds.append(f"wait {pending}")
        elif kind == "view":
            saved = view_name(step, n)
            name = f"view {step.get('view', 'session')}"
            if frames:  # the bar belongs to one view: off while the camera travels
                cmds += bar_hide
                for leg, leg_frames in paths[n]:
                    cmds += [f"view {leg} {leg_frames}", f"wait {leg_frames}"]
                cmds += bar_place
            else:
                cmds.append(f"view {saved}")
                if recording:
                    cmds += bar_place
        elif kind in ("reveal", "hide"):
            layer = find_layer(layers, step.get("layer"), n)
            name = f"{kind} {layer.name} ({layer.spec})"
            fade = n_frames(step.get("fade", 0), o.fps)
            hold = n_frames(step.get("hold", 0), o.fps)
            top = float(step.get("opacity", layer.opacity))
            if not 0.0 < top <= 1.0:
                raise StoryboardError(f"step {n} ({kind}): opacity must be in (0, 1]")
            if kind == "reveal":
                cmds += alpha_commands(layer, 0.0 if fade else top)
                cmds.append(f"show {layer.spec} models")
                cmds += legend_entry(layer, step.get("legend"))
                for f in range(1, fade + 1):
                    cmds += alpha_commands(layer, top * smoothstep(f / fade))
                    cmds.append("wait 1")
            else:
                for f in range(1, fade + 1):
                    cmds += alpha_commands(layer, top * (1.0 - smoothstep(f / fade)))
                    cmds.append("wait 1")
                cmds.append(f"hide {layer.spec} models")
                cmds += alpha_commands(layer, top)  # leave the model as it was, only hidden
            if hold:
                cmds.append(f"wait {hold}")
            frames = fade + hold
        elif kind in ("spin", "rock"):
            axis = _axis_of(step, "y", n)
            degrees = float(step.get("degrees", 360 if kind == "spin" else o.rock_degrees))
            name = kind
            if frames:
                if kind == "spin":
                    cmds.append(f"turn {axis} {degrees / frames:.5f} {frames} center {tomo.spec}")
                else:
                    cmds.append(f"rock {axis} {degrees:g} {frames} center {tomo.spec}")
                cmds.append(f"wait {frames}")
        else:  # command
            run = step.get("run")
            run = [run] if isinstance(run, str) else list(run or [])
            if not run or not all(isinstance(c, str) and c.strip() for c in run):
                raise StoryboardError(f'step {n} (command): "run" must be a command or a list of commands')
            name = "command " + run[0][:40]
            cmds += run
            if frames:
                cmds.append(f"wait {frames}")
        if cmds:
            emit(str(step.get("name", name)), frames, cmds)

    if not acts or sum(a.frames for a in acts) == 0:
        raise StoryboardError("the storyboard records no frames")

    finish = [
        "# --- finish",
        f"movie encode {_quote(output)} format {fmt} framerate {o.fps} "
        + (f"bitrate {o.bitrate}" if o.bitrate else f"quality {o.quality}")
        + (" roundTrip true" if o.round_trip else "") + " wait true",
        f"view {SESSION_VIEW}",
    ] + ([f"volume {tomo.spec} {look[1]}"] if look else []) + ([SCALEBAR_SHOW] if bar_put_away else [])
    return Storyboard(setup=setup, acts=acts, finish=finish, fps=o.fps,
                      steps=steps, scene=scene, options=o)
