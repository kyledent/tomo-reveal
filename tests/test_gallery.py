# Copyright (c) 2026, Diamond Light Source
# SPDX-License-Identifier: Apache-2.0
import os

import pytest

from tomoreveal import cli
from tomoreveal.gallery import (
    check_image_name, compile_gallery, default_views, grid_columns, tile_images,
)
from tomoreveal.storyboard import (
    SESSION_VIEW, VIEW_PRESETS, Layer, Scene, StoryboardError, Tomogram,
)


def scene(**tomo):
    t = Tomogram(spec="#1", size=(200, 100, 50), **tomo)
    layers = [Layer(name="a", spec="#2"), Layer(name="b", spec="#3", color="#112233", recolor=True)]
    return Scene(tomogram=t, layers=layers)


def test_default_views_lead_with_the_session_camera():
    assert default_views() == ["session", *VIEW_PRESETS]
    assert default_views(session_camera=False) == list(VIEW_PRESETS)


@pytest.mark.parametrize("n, columns", [(1, 1), (2, 2), (4, 2), (5, 3), (9, 3), (10, 4)])
def test_grid_columns(n, columns):
    assert grid_columns(n) == columns


def test_one_still_per_view_in_order():
    g = compile_gallery(scene(), ["session", "top", "40,-35"], "/out", width=320, height=180)
    assert [v for v, _ in g.tiles] == ["session", "top", "40,-35"]
    assert [os.path.basename(p) for _, p in g.tiles] == ["01_session.png", "02_top.png", "03_40_-35.png"]
    saves = [c for c in g.commands if c.startswith("save ")]
    assert len(saves) == 3
    assert all("width 320 height 180 supersample 3" in c for c in saves)
    # each still is saved straight after its own view is set
    for (view, path), save in zip(g.tiles, saves):
        before = g.commands[g.commands.index(save) - 1]
        assert before.startswith("view ") and path in save
        assert (before == f"view {SESSION_VIEW}") == (view == "session")


def test_scene_is_the_finished_one_and_camera_is_restored():
    g = compile_gallery(scene(), ["top", "oblique"], "/out")
    c = g.commands
    assert "show #2 models" in c and "show #3 models" in c
    assert "volume #3 change surface color #112233" in c
    assert not any("#2 change surface color" in x for x in c)  # not recoloured
    # views are fitted on the whole volume, the stills show the middle plane
    whole = c.index("volume #1 region 0,0,0,199,99,49")
    plane = c.index("volume #1 region 0,0,24,199,99,24")
    assert whole < c.index("view name tomoreveal_view1") < plane < c.index("view tomoreveal_view1")
    assert c[2] == f"view name {SESSION_VIEW}" and c[-1] == f"view {SESSION_VIEW}"


def test_rest_plane_axis_and_fit():
    g = compile_gallery(scene(), ["top"], "/out", axis="x", rest_plane=7, fit="tomogram")
    assert "volume #1 region 7,0,0,7,99,49" in g.commands
    assert "turn y 90" in g.commands and "view #1" in g.commands


def test_window_of_another_shape_backs_off():
    same = compile_gallery(scene(), ["top"], "/out", width=640, height=360)
    assert "windowsize 640 360" in same.commands
    assert not any(c.startswith("zoom") for c in same.commands)
    tall = compile_gallery(scene(), ["top"], "/out", width=640, height=360, window=(640, 720))
    assert not any(c.startswith("windowsize") for c in tall.commands)
    assert "zoom 0.5000" in tall.commands


@pytest.mark.parametrize("kw", [
    dict(views=[]), dict(views=["top", "top"]), dict(views=["sideways"]),
    dict(views=["top"], fit="half"), dict(views=["top"], rest_plane=50),
    dict(views=["top"], width=1), dict(views=["top"], supersample=0),
])
def test_bad_requests_refused(kw):
    views = kw.pop("views")
    with pytest.raises(StoryboardError):
        compile_gallery(scene(), views, "/out", **kw)


def test_image_name():
    check_image_name("a/views.PNG")
    with pytest.raises(StoryboardError):
        check_image_name("views.mp4")


def test_tile_images(tmp_path):
    Image = pytest.importorskip("PIL.Image")
    tiles = []
    for n, view in enumerate(["session", "top", "40,-35", "side", "low"]):
        path = tmp_path / f"{n}.png"
        Image.new("RGB", (64, 36), (40 * n, 0, 0)).save(path)
        tiles.append((view, str(path)))
    out = tmp_path / "gallery.png"
    assert tile_images(tiles, str(out), gap=4) == (3 * 64 + 4 * 4, 2 * 36 + 3 * 4)
    assert tile_images(tiles, str(out), columns=5, gap=0) == (5 * 64, 36)
    sheet = Image.open(out)
    assert sheet.getpixel((4 * 64 + 60, 30)) == (160, 0, 0)  # the fifth tile, clear of its caption


def views_job(*argv):
    captured = {}
    original = cli._run_job
    cli._run_job = lambda job, args: captured.setdefault("job", job) and 0
    try:
        cli.main(["views", *argv])
    finally:
        cli._run_job = original
    return captured["job"]


def test_views_job_defaults(tmp_path):
    job = views_job("--session", "s.cxs", "-o", str(tmp_path / "v.png"))
    assert job["gallery"]["views"] == ["session", *VIEW_PRESETS]
    assert job["gallery"]["width"] == 640 and job["gallery"]["fit"] == "all"
    job = views_job("--tomogram", "t.mrc", "--labels", "l.mrc", "-o", "v.png")
    assert job["gallery"]["views"] == list(VIEW_PRESETS)  # files have no camera of their own
    job = views_job("--session", "s.cxs", "-o", "v.png", "--view", "top", "--view=-10,20")
    assert job["gallery"]["views"] == ["top", "-10,20"]


@pytest.mark.parametrize("argv", [
    ["--session", "s.cxs", "-o", "v.mp4"],
    ["--session", "s.cxs", "-o", "v.png", "--view", "sideways"],
])
def test_views_job_refuses(argv):
    with pytest.raises(SystemExit):
        views_job(*argv)


def test_gallery_scale_bar_is_off_by_default():
    s = scene()
    s.scalebar = 200.0
    off = compile_gallery(s, ["top", "oblique"], "/out").commands
    assert off.count("2dlabels scalebar visibility false") == 1
    assert off[-1] == "2dlabels scalebar visibility true"
    assert not any(c.startswith("tomoscalebar") for c in off)
    on = compile_gallery(s, ["top", "oblique"], "/out", scalebar="auto").commands
    assert len([c for c in on if c.startswith("tomoscalebar #1 length 200")]) == 2  # one per view
    plain = compile_gallery(scene(), ["top"], "/out").commands
    assert not any("scalebar" in c for c in plain)
