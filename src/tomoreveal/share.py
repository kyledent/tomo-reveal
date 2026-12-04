# Copyright (c) 2026, Diamond Light Source
# SPDX-License-Identifier: Apache-2.0
"""Shrink a movie into a looping animation that fits a file size.

An animated PNG, GIF or WebP plays where a video does not: in a chat, an
e-mail, a slide, a web page.  They are far bigger than video, so the way to
make one small enough to send is to give up frame size and frame rate.
:func:`fit` finds the largest frame size and rate, lowered together, whose
file is within the limit; the encoding itself is ffmpeg's.

Pure Python apart from the ffmpeg and ffprobe calls in :func:`shrink`.
"""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from typing import Callable, List, Optional, Sequence, Tuple

#: animation formats and the file suffixes each is written with (the first is the default)
ANIMATIONS = {"apng": ("png", "apng"), "gif": ("gif",), "webp": ("webp",)}
_UNITS = {"": 1, "b": 1, "k": 1000, "kb": 1000, "m": 1000 ** 2, "mb": 1000 ** 2,
          "g": 1000 ** 3, "gb": 1000 ** 3, "kib": 1024, "mib": 1024 ** 2, "gib": 1024 ** 3}


class ShareError(ValueError):
    """A request that cannot be met."""


@dataclass(frozen=True)
class Setting:
    """One way of encoding: frame width in pixels and frames per second."""

    width: int
    fps: float

    def __str__(self) -> str:
        return f"{self.width} px wide, {self.fps:g} fps"


def parse_size(text) -> int:
    """Bytes in "1MB", "750k", "1.5 MiB" or a plain number of bytes (MB = 1,000,000)."""
    m = re.fullmatch(r"\s*([0-9]*\.?[0-9]+)\s*([A-Za-z]*)\s*", str(text))
    if not m or m.group(2).lower() not in _UNITS:
        raise ShareError(f"cannot read the size {text!r}; write it like 1MB, 750k or 2.5MiB")
    size = int(float(m.group(1)) * _UNITS[m.group(2).lower()])
    if size < 1:
        raise ShareError("the size must be positive")
    return size


def animation_format(output: str, format: str = "") -> str:
    """The format ``output`` is written in, from ``format`` or the file suffix."""
    suffix = output.rsplit(".", 1)[-1].lower() if "." in output else ""
    listing = ", ".join(f".{s[0]} ({k})" for k, s in ANIMATIONS.items())
    if format:
        if format not in ANIMATIONS:
            raise ShareError(f"unknown format {format!r}; use one of {', '.join(ANIMATIONS)}")
        if suffix not in ANIMATIONS[format]:
            raise ShareError(f"format {format} is written as .{ANIMATIONS[format][0]}, "
                             f"but the output is {output!r}")
        return format
    for name, suffixes in ANIMATIONS.items():
        if suffix in suffixes:
            return name
    raise ShareError(f"cannot tell the animation format from {output!r}; use one of {listing}")


def ladder(width: int, fps: float, max_width: int = 640, min_width: int = 160,
           max_fps: float = 15.0, min_fps: float = 5.0, steps: int = 24) -> List[Setting]:
    """Settings from best to smallest: frame width and frame rate fall together,
    in equal ratios, from (max_width, max_fps) to (min_width, min_fps).  Neither
    ever exceeds the movie's own."""
    if min_width < 2 or min_fps <= 0:
        raise ShareError("min_width must be at least 2 and min_fps positive")
    top_w, top_f = min(width, max_width), min(fps, max_fps)
    low_w, low_f = min(min_width, top_w), min(min_fps, top_f)
    out: List[Setting] = []
    for i in range(steps):
        t = i / (steps - 1) if steps > 1 else 0.0
        w = int(round(top_w * (low_w / top_w) ** t / 2)) * 2  # even
        f = round(top_f * (low_f / top_f) ** t, 1)
        f = int(f) if f >= 10 else f  # whole frames per second where it matters little
        setting = Setting(max(2, w), f)
        if not out or setting != out[-1]:
            out.append(setting)
    return out


def side_margins(rows: Sequence[bytes], tolerance: int = 14) -> Optional[Tuple[int, int]]:
    """(left, right): the first and last column that holds anything but
    background, over grey-scale ``rows`` of equal length from any number of
    frames.  The background is the value the left and right edges agree on;
    None when they do not (there is no plain margin to speak of) or when
    every row is background."""
    if not rows:
        return None
    width = len(rows[0])
    edge = sorted(r[0] for r in rows) + sorted(r[-1] for r in rows)
    background = sorted(edge)[len(edge) // 2]
    off = sum(abs(v - background) > tolerance for v in edge)
    if off > len(edge) // 20:  # the edges are not one plain colour
        return None
    plain = bytes(0 if abs(v - background) <= tolerance else 1 for v in range(256))
    left, right = width, -1
    for row in rows:
        marks = row.translate(plain)
        inner = marks.lstrip(b"\0")
        if not inner:
            continue
        left = min(left, width - len(inner))
        right = max(right, len(marks.rstrip(b"\0")) - 1)
    return (left, right) if right >= left else None


def crop_for(width: int, margins: Optional[Tuple[int, int]], sample_width: int,
             keep: float = 0.03, worthwhile: float = 0.06) -> Optional[Tuple[int, int]]:
    """(x, w) in movie pixels that trims plain side margins, keeping a border
    of ``keep`` of the content's width on each side; None when that would
    remove less than ``worthwhile`` of the frame."""
    if margins is None:
        return None
    scale = width / sample_width
    lo, hi = margins[0] * scale, (margins[1] + 1) * scale
    border = keep * (hi - lo)
    x = max(0, int(lo - border) // 2 * 2)
    w = min(width - x, int(hi + border - x + 1) // 2 * 2)
    if w < 2 or (width - w) < worthwhile * width:
        return None
    return x, w


def measure_margins(source: str, width: int, height: int, sample_width: int = 320,
                    sample_fps: float = 4.0, ffmpeg: str = "ffmpeg") -> Optional[Tuple[int, int]]:
    """Side margins of ``source``, measured on small grey frames a few times a second."""
    sw = min(sample_width, width)
    sh = max(2, round(height * sw / width))
    done = subprocess.run(
        [ffmpeg, "-loglevel", "error", "-i", source, "-vf",
         f"fps={sample_fps:g},scale={sw}:{sh},format=gray", "-f", "rawvideo", "-"],
        capture_output=True)
    if done.returncode or not done.stdout:
        return None
    data = done.stdout
    rows = [data[i:i + sw] for i in range(0, len(data) - sw + 1, sw)]
    return side_margins(rows)


def encode_command(source: str, output: str, format: str, setting: Setting,
                   colors: int = 256, quality: int = 70, ffmpeg: str = "ffmpeg",
                   crop: Optional[Tuple[int, int]] = None) -> List[str]:
    """The ffmpeg command that writes ``source`` as a looping animation;
    ``crop`` is (x, w), a band of columns to keep."""
    if not 2 <= colors <= 256:
        raise ShareError("colors must be between 2 and 256")
    if not 0 <= quality <= 100:
        raise ShareError("quality must be between 0 and 100")
    head = [ffmpeg, "-loglevel", "error", "-y", "-i", source]
    sized = f"fps={setting.fps:g},scale={setting.width}:-2:flags=lanczos"
    if crop:
        sized = f"crop={crop[1]}:ih:{crop[0]}:0," + sized
    if format == "webp":  # lossy, full colour
        return head + ["-vf", sized, "-an", "-c:v", "libwebp", "-q:v", str(quality),
                       "-loop", "0", "-f", "webp", output]
    # APNG and GIF: one palette for the whole movie, chosen from the frames themselves;
    # ordered dither, which compresses far better than error diffusion
    chain = (f"{sized},split[a][b];[a]palettegen=max_colors={colors}:stats_mode=diff[p];"
             "[b][p]paletteuse=dither=bayer:bayer_scale=4")
    tail = ["-plays", "0", "-f", "apng"] if format == "apng" else ["-loop", "0", "-f", "gif"]
    return head + ["-filter_complex", chain, "-an"] + tail + [output]


@dataclass
class Fit:
    setting: Setting
    size: int
    fits: bool
    tried: List[Tuple[Setting, int]]  # in the order they were encoded


def fit(sizes: Callable[[Setting], int], settings: Sequence[Setting], limit: int) -> Fit:
    """The first (best) of ``settings`` whose file is at most ``limit`` bytes.

    ``sizes(setting)`` encodes and returns the file size.  The size is taken to
    fall along the ladder, so a bisection finds the place in a handful of
    encodings (the setting just above the answer is always one that was
    encoded and found too big).  If even the
    last setting is too big, that one is returned with ``fits`` False.
    """
    if not settings:
        raise ShareError("no settings to try")
    known = {}
    tried: List[Tuple[Setting, int]] = []

    def size(i: int) -> int:
        if i not in known:
            known[i] = sizes(settings[i])
            tried.append((settings[i], known[i]))
        return known[i]

    lo, hi = 0, len(settings) - 1
    if size(hi) > limit:
        return Fit(settings[hi], known[hi], False, tried)
    while lo < hi:  # invariant: settings[hi] fits
        mid = (lo + hi) // 2
        if size(mid) <= limit:
            hi = mid
        else:
            lo = mid + 1
    return Fit(settings[hi], known[hi], True, tried)


def probe(source: str, ffprobe: str = "ffprobe") -> Tuple[int, int, float, float]:
    """(width, height, frames per second, seconds) of a movie's video stream."""
    done = subprocess.run(
        [ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=width,height,r_frame_rate:format=duration", "-of", "default=nw=1", source],
        capture_output=True, text=True)
    if done.returncode:
        raise ShareError(f"cannot read {source!r}: {done.stderr.strip()}")
    info = dict(line.split("=", 1) for line in done.stdout.split() if "=" in line)
    try:
        num, _, den = info["r_frame_rate"].partition("/")
        return (int(info["width"]), int(info["height"]), float(num) / float(den or 1),
                float(info.get("duration", 0) or 0))
    except (KeyError, ValueError, ZeroDivisionError):
        raise ShareError(f"{source!r} has no video stream that can be read") from None


def shrink(source: str, output: str, limit: int, format: str = "",
           max_width: int = 640, min_width: int = 160, max_fps: float = 15.0,
           min_fps: float = 5.0, colors: int = 256, quality: int = 70, trim: bool = True,
           log: Optional[Callable[[str], None]] = None,
           ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe") -> Fit:
    """Write ``source`` as the best looping animation of at most ``limit`` bytes.

    With ``trim``, plain margins left and right of the picture (the same
    columns in every frame) are cut off first, so the bytes go to the subject.
    """
    format = animation_format(output, format)
    width, height, fps, _seconds = probe(source, ffprobe)
    crop = None
    if trim:
        sample = min(320, width)
        crop = crop_for(width, measure_margins(source, width, height, sample, ffmpeg=ffmpeg), sample)
        if crop and log:
            log(f"  trimmed to columns {crop[0]}..{crop[0] + crop[1] - 1} of {width}")
    settings = ladder(crop[1] if crop else width, fps, max_width, min_width, max_fps, min_fps)
    folder = os.path.dirname(os.path.abspath(output))
    files = {}

    def sizes(setting: Setting) -> int:
        path = os.path.join(folder, f".{os.path.basename(output)}.{setting.width}x{setting.fps:g}.part")
        done = subprocess.run(encode_command(source, path, format, setting, colors, quality, ffmpeg, crop),
                              capture_output=True, text=True)
        if done.returncode:
            raise ShareError(f"ffmpeg failed: {done.stderr.strip()[-400:]}")
        files[setting] = path
        n = os.path.getsize(path)
        if log:
            log(f"  {setting}: {n / 1e6:.2f} MB")
        return n

    try:
        best = fit(sizes, settings, limit)
        os.replace(files.pop(best.setting), output)
    finally:
        for path in files.values():
            if os.path.exists(path):
                os.unlink(path)
    return best
