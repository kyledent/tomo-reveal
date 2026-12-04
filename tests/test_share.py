# Copyright (c) 2026, Diamond Light Source
# SPDX-License-Identifier: Apache-2.0
import shutil

import pytest

from tomoreveal import cli
from tomoreveal.share import (
    Setting, ShareError, animation_format, encode_command, fit, ladder, parse_size, shrink,
)


@pytest.mark.parametrize("text, size", [
    ("1MB", 1_000_000), ("750k", 750_000), ("2.5MiB", 2_621_440), (" 1.5 mb ", 1_500_000),
    ("4096", 4096), (2000, 2000),
])
def test_parse_size(text, size):
    assert parse_size(text) == size


@pytest.mark.parametrize("text", ["", "big", "1XB", "-1MB", "0"])
def test_parse_size_refuses(text):
    with pytest.raises(ShareError):
        parse_size(text)


def test_animation_format():
    assert animation_format("a.png") == "apng" and animation_format("a.APNG") == "apng"
    assert animation_format("a.gif") == "gif" and animation_format("a.webp") == "webp"
    assert animation_format("a.png", "apng") == "apng"
    for output, fmt in [("a.mp4", ""), ("a.gif", "apng"), ("a.png", "tiff")]:
        with pytest.raises(ShareError):
            animation_format(output, fmt)


def test_ladder_falls_together_and_never_upscales():
    steps = ladder(1280, 25)
    assert steps[0] == Setting(640, 15) and steps[-1] == Setting(160, 5)
    assert all(a.width >= b.width and a.fps >= b.fps for a, b in zip(steps, steps[1:]))
    assert len(set(steps)) == len(steps) and all(s.width % 2 == 0 for s in steps)
    small = ladder(320, 10)
    assert small[0] == Setting(320, 10) and small[-1] == Setting(160, 5)
    tiny = ladder(100, 4)  # already under both floors: one setting, the movie's own
    assert tiny == [Setting(100, 4)]


def test_encode_commands():
    s = Setting(320, 7.5)
    apng = encode_command("in.mp4", "out.png", "apng", s, colors=64)
    assert apng[-3:] == ["-f", "apng", "out.png"] and "-plays" in apng
    chain = apng[apng.index("-filter_complex") + 1]
    assert chain.startswith("fps=7.5,scale=320:-2") and "max_colors=64" in chain
    gif = encode_command("in.mp4", "out.gif", "gif", s)
    assert gif[-3:] == ["-f", "gif", "out.gif"] and "palettegen" in " ".join(gif)
    webp = encode_command("in.mp4", "out.webp", "webp", s, quality=40)
    assert "libwebp" in webp and webp[webp.index("-q:v") + 1] == "40"
    with pytest.raises(ShareError):
        encode_command("in.mp4", "out.gif", "gif", s, colors=1)


def sizes_by_pixel_rate(setting):
    return int(setting.width ** 2 * setting.fps)


def test_fit_picks_the_best_that_fits_in_few_encodings():
    steps = ladder(1280, 25)
    limit = sizes_by_pixel_rate(steps[9])
    got = fit(sizes_by_pixel_rate, steps, limit)
    assert got.fits and got.setting == steps[9] and got.size == limit
    assert len(got.tried) <= 8 < len(steps)
    assert fit(sizes_by_pixel_rate, steps, 10 ** 12).setting == steps[0]


def test_fit_reports_when_nothing_fits():
    steps = ladder(1280, 25)
    got = fit(sizes_by_pixel_rate, steps, 10)
    assert not got.fits and got.setting == steps[-1] and len(got.tried) == 1


def test_fit_answer_sits_just_below_a_setting_that_was_too_big():
    steps = ladder(1280, 25)
    limit = sizes_by_pixel_rate(steps[5]) - 1
    got = fit(sizes_by_pixel_rate, steps, limit)
    assert got.setting == steps[6]
    assert (steps[5], sizes_by_pixel_rate(steps[5])) in got.tried


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs ffmpeg")
@pytest.mark.parametrize("suffix", ["png", "gif", "webp"])
def test_shrink_a_real_movie(tmp_path, suffix):
    import subprocess

    movie = tmp_path / "in.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=640x360:rate=25:duration=2", "-pix_fmt", "yuv420p", str(movie)],
                   check=True)
    out = tmp_path / f"out.{suffix}"
    got = shrink(str(movie), str(out), 150_000)
    assert got.fits and out.stat().st_size == got.size <= 150_000
    assert got.setting.width < 640  # it had to give something up
    assert [p.name for p in tmp_path.iterdir() if p.name.endswith(".part")] == []
    impossible = shrink(str(movie), str(out), 1000)
    assert not impossible.fits and impossible.setting == Setting(160, 5)


def test_cli_refuses_a_missing_movie(tmp_path):
    with pytest.raises(SystemExit):
        cli.main(["shrink", str(tmp_path / "none.mp4"), "-o", str(tmp_path / "a.png")])
