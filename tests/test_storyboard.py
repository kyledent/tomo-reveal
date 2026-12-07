# Copyright (c) 2026, Kyle Dent
# SPDX-License-Identifier: Apache-2.0
import re

import pytest

from tomoreveal.storyboard import (
    default_steps, storyboard_toml, VIEW_PRESETS, view_angles, view_commands, Layer, Options, Scene, StoryboardError, Tomogram, alpha_commands,
    compile_storyboard, region_command, smoothstep, sweep_planes,
)


def scene(n_layers=2, **tomo):
    t = Tomogram(spec="#1", size=(200, 100, 50), **tomo)
    layers = [Layer(name=f"class {i}", spec=f"#{i + 2}", color="#112233") for i in range(n_layers)]
    return Scene(tomogram=t, layers=layers)


def waited(commands):
    """Frames a command list renders: the sum of its ``wait N``."""
    return sum(int(m.group(1)) for c in commands if (m := re.fullmatch(r"wait (\d+)", c)))


def test_sweep_planes_ends_and_length():
    planes = sweep_planes([0, 49, 25], 100)
    assert len(planes) == 100
    assert planes[0] == 0 and planes[-1] == 25
    assert max(planes) == 49
    # constant speed: no step larger than one plane when frames outnumber planes
    assert max(abs(b - a) for a, b in zip(planes, planes[1:])) <= 1


def test_sweep_planes_degenerate():
    assert sweep_planes([3, 3], 4) == [3, 3, 3, 3]
    assert sweep_planes([0, 9], 1) == [9]
    assert sweep_planes([0, 9], 0) == []


def test_region_command_moves_only_the_sweep_axis():
    t = Tomogram(spec="#1", size=(200, 100, 50), region=(10, 20, 0, 150, 90, 49))
    assert region_command(t, "z", 7) == "volume #1 region 10,20,7,150,90,7"
    assert region_command(t, "x", 30) == "volume #1 region 30,20,0,30,90,49"


def test_alpha_commands_by_kind():
    assert alpha_commands(Layer("a", "#2", kind="volume"), 0.25) == [
        "volume #2 change surface transparency 0.750"]
    assert alpha_commands(Layer("a", "#2", kind="object"), 0.25) == [
        "transparency #2 75.0 target acsbpfm"]
    assert len(alpha_commands(Layer("a", "#2", kind="mixed"), 1.0)) == 2


def test_image_style_volume_layer_fades_its_image():
    layer = Layer("a", "#2", kind="volume", volume_style="image")
    assert alpha_commands(layer, 1.0) == ["volume #2 change image transparency 0.000"]


def test_smoothstep_is_monotonic_and_clamped():
    values = [smoothstep(i / 20) for i in range(-2, 24)]
    assert values[0] == 0.0 and values[-1] == 1.0
    assert all(b >= a for a, b in zip(values, values[1:]))


def test_frame_count_matches_waits():
    board = compile_storyboard(scene(3), Options(), "/tmp/out.mp4")
    assert waited(board.commands()) == board.frames
    for act in board.acts:
        assert waited(act.commands) == act.frames, act.name
    # each act is rounded to whole frames on its own (25 fps defaults)
    assert [a.frames for a in board.acts] == [12, 200, 63, 63, 63, 200, 25]
    assert board.seconds == pytest.approx(board.frames / 25)


@pytest.mark.parametrize("changes", [
    dict(intro_view="top"), dict(outro="none"), dict(outro="rock"), dict(reveal="pop"),
    dict(reveal="pop", hold_seconds=0), dict(sweep="bounce"), dict(sweep="once"),
    dict(axis="x"), dict(axis="y", intro_view="top"), dict(lead_in_seconds=0, end_hold_seconds=0),
    dict(fps=60, sweep_seconds=0.01),
])
def test_every_variant_keeps_frames_consistent(changes):
    board = compile_storyboard(scene(), Options().updated(**changes), "out.mp4")
    assert waited(board.commands()) == board.frames
    assert all(act.frames > 0 for act in board.acts)


def test_layers_hidden_before_recording_and_shown_in_order():
    cmds = compile_storyboard(scene(3), Options(), "out.mp4").commands()
    record = next(i for i, c in enumerate(cmds) if c.startswith("movie record"))
    for spec in ("#2", "#3", "#4"):
        assert cmds.index(f"hide {spec} models") < record
    shows = [cmds.index(f"show {spec} models") for spec in ("#2", "#3", "#4")]
    assert shows == sorted(shows) and shows[0] > record
    assert cmds[-2].startswith("movie encode") and cmds[-1].startswith("view ")


def test_fade_ends_exactly_at_layer_opacity():
    s = scene(1)
    s.layers[0].opacity = 0.6
    cmds = compile_storyboard(s, Options(), "out.mp4").commands()
    alphas = [c for c in cmds if c.startswith("volume #2 change surface transparency")]
    assert alphas[0].endswith("transparency 1.000")
    assert alphas[-1].endswith("transparency 0.400")


def test_sweep_uses_session_region_and_rest_plane():
    s = scene(region=(0, 0, 20, 199, 99, 20), rest_plane=20)  # session shows plane 20
    board = compile_storyboard(s, Options(), "out.mp4")
    assert board.acts[1].name == "sweep z 0 > 49 > 20"
    s = scene(region=(0, 0, 10, 199, 99, 40))  # a z sub-range: stay inside it
    board = compile_storyboard(s, Options(), "out.mp4")
    assert board.acts[1].name == "sweep z 10 > 40 > 25"


def test_explicit_planes_and_bounds():
    o = Options().updated(first_plane=5, last_plane=45, rest_plane=30)
    assert compile_storyboard(scene(), o, "o.mp4").acts[1].name == "sweep z 5 > 45 > 30"
    with pytest.raises(StoryboardError):
        compile_storyboard(scene(), Options().updated(last_plane=50), "o.mp4")


def test_top_view_only_when_asked():
    plain = compile_storyboard(scene(), Options(), "o.mp4").commands()
    assert "view orient" not in plain
    top = compile_storyboard(scene(), Options().updated(intro_view="top"), "o.mp4")
    assert "view orient" in top.commands()
    assert any(a.name == "fly to final view" for a in top.acts)


def test_legend_and_title():
    o = Options().updated(title='A "quoted" title')
    cmds = compile_storyboard(scene(2), o, "o.mp4").commands()
    labels = [c for c in cmds if c.startswith("2dlabels")]
    assert len(labels) == 3 and "'quoted'" in labels[0]
    ys = [float(re.search(r"ypos ([\d.]+)", c).group(1)) for c in labels]
    assert ys == sorted(ys, reverse=True) and min(ys) > 0
    none = compile_storyboard(scene(2), Options().updated(legend=False), "o.mp4").commands()
    assert not [c for c in none if c.startswith("2dlabels")]


def test_recolor_only_when_requested():
    s = scene(1)
    assert "volume #2 change surface color #112233" not in compile_storyboard(s, Options(), "o.mp4").commands()
    s.layers[0].recolor = True
    assert "volume #2 change surface color #112233" in compile_storyboard(s, Options(), "o.mp4").commands()


@pytest.mark.parametrize("changes", [
    dict(axis="w"), dict(sweep="sideways"), dict(intro_view="upside"), dict(final_view="1,2,3"), dict(outro="explode"), dict(width=641),
    dict(fps=0), dict(fade_seconds=-1), dict(supersample=0),
])
def test_bad_options_rejected(changes):
    with pytest.raises(StoryboardError):
        compile_storyboard(scene(), Options().updated(**changes), "o.mp4")


def test_unknown_option_names_the_known_ones():
    with pytest.raises(StoryboardError, match="known options"):
        Options().updated(sweep_second=3)


def test_scene_errors():
    with pytest.raises(StoryboardError):
        compile_storyboard(scene(0), Options(), "o.mp4")
    s = scene(1)
    s.layers[0].spec = "#1"
    with pytest.raises(StoryboardError):
        compile_storyboard(s, Options(), "o.mp4")
    with pytest.raises(StoryboardError):
        Layer("x", "#2", kind="hologram")
    with pytest.raises(StoryboardError):
        Layer("x", "#2", opacity=0)


def test_cxc_is_the_command_list():
    board = compile_storyboard(scene(), Options(), "o.mp4")
    lines = [line for line in board.cxc().splitlines() if line and not line.startswith("#")]
    assert lines == [c for c in board.commands() if not c.startswith("#")]


def labels_of(cmds):
    return [(int(re.search(r"size (\d+)", c).group(1)), float(re.search(r"ypos ([\d.]+)", c).group(1)))
            for c in cmds if c.startswith("2dlabels")]


def test_smaller_window_of_same_shape_scales_text_not_layout():
    o = Options().updated(title="T")  # 1280 x 720, label 24 px
    full = compile_storyboard(scene(1), o, "o.mp4").commands()
    half = compile_storyboard(scene(1), o, "o.mp4", window=(640, 360)).commands()
    assert "windowsize 1280 720" in full
    assert not [c for c in half if c.startswith("windowsize")]  # a desktop window is left alone
    assert "movie record size 1280,720 supersample 3" in half  # the movie keeps its size
    assert [size for size, _ in labels_of(full)] == [28, 24]
    assert [size for size, _ in labels_of(half)] == [14, 12]
    assert [y for _, y in labels_of(full)] == [y for _, y in labels_of(half)]


def test_taller_window_is_compensated():
    # a 1269 x 804 window recording 1280 x 720: the frame shows 88.8 % of the window's height
    o = Options().updated(title="T", intro_view="top")
    full = compile_storyboard(scene(1), o, "o.mp4").commands()
    tall = compile_storyboard(scene(1), o, "o.mp4", window=(1269, 804)).commands()
    shown = (1269 / 804) / (1280 / 720)
    for (_, y_movie), (_, y_win) in zip(labels_of(full), labels_of(tall)):
        assert y_win == pytest.approx(0.5 + (y_movie - 0.5) * shown, abs=1e-3)
        assert y_win < y_movie  # pulled towards the centre, inside the cropped frame
    assert f"zoom {shown:.4f}" in tall and not [c for c in full if c.startswith("zoom")]
    assert tall.index(f"zoom {shown:.4f}") < tall.index("view name tomoreveal_view1")


def test_wider_window_needs_no_zoom():
    cmds = compile_storyboard(scene(1), Options().updated(intro_view="top"), "o.mp4",
                              window=(2560, 1000)).commands()
    assert not [c for c in cmds if c.startswith("zoom")]


def test_label_size_follows_movie_height():
    o = Options().updated(width=1920, height=1080)
    cmds = compile_storyboard(scene(1), o, "o.mp4").commands()
    assert any("size 36 " in c for c in cmds if c.startswith("2dlabels"))


def test_frames_dir_goes_to_movie_record():
    plain = compile_storyboard(scene(1), Options(), "o.mp4").commands()
    assert "movie record size 1280,720 supersample 3" in plain
    cmds = compile_storyboard(scene(1), Options().updated(frames_dir="/big/disk"), "o.mp4").commands()
    assert 'movie record size 1280,720 supersample 3 directory "/big/disk"' in cmds


def test_view_angles():
    assert view_angles("session") is None
    assert view_angles("top") == (0.0, 0.0)
    assert view_angles("40,-15") == (40.0, -15.0)
    for name in VIEW_PRESETS:
        assert len(view_angles(name)) == 2


def test_view_commands_orient_tilt_fit_and_name():
    assert view_commands("oblique", "z", "", 1.0, "v") == [
        "view orient", "turn x -55", "turn y 20", "view", "view name v"]
    assert view_commands("top", "x", "#1", 0.9, "v") == [
        "view orient", "turn y 90", "view #1", "zoom 0.9000", "view name v"]


@pytest.mark.parametrize("view", list(VIEW_PRESETS) + ["35,10"])
def test_every_preset_works_as_intro_and_final(view):
    for changes in (dict(intro_view=view), dict(final_view=view), dict(intro_view=view, final_view=view)):
        board = compile_storyboard(scene(), Options().updated(**changes), "o.mp4")
        assert waited(board.commands()) == board.frames


def test_final_view_preset_is_fitted_before_layers_are_hidden():
    cmds = compile_storyboard(scene(2), Options().updated(final_view="oblique"), "o.mp4").commands()
    named = cmds.index("view name tomoreveal_view1")
    assert named < cmds.index("hide #2 models")
    assert cmds[named - 1] == "view"  # fitted to everything displayed
    assert "volume #1 region 0,0,0,199,99,49" in cmds[:named]  # with the whole box shown


def test_fly_only_when_intro_and_final_differ():
    def flies(**changes):
        board = compile_storyboard(scene(), Options().updated(**changes), "o.mp4")
        return any(a.name == "fly to final view" for a in board.acts)

    assert flies(intro_view="top", final_view="oblique")
    assert flies(intro_view="top")  # to the session's view
    assert not flies(final_view="oblique")  # slices in the final view
    assert not flies(intro_view="low", final_view="low")
    assert not flies()


# --- the editable sequence


def test_default_steps_are_what_the_options_describe():
    steps = default_steps(scene(2), Options().updated(intro_view="top", final_view="oblique"))
    assert [s["do"] for s in steps] == [
        "view", "hold", "sweep", "view", "reveal", "reveal", "spin", "hold"]
    assert steps[2]["planes"] == [0, 49, 24]
    assert steps[4]["layer"] == "class 0"


def test_explicit_default_steps_compile_to_the_same_movie():
    o = Options().updated(intro_view="top", title="T")
    plain = compile_storyboard(scene(3), o, "o.mp4")
    again = compile_storyboard(scene(3), o, "o.mp4", steps=default_steps(scene(3), o))
    assert again.commands() == plain.commands()


def test_storyboard_file_round_trip():
    tomllib = pytest.importorskip("tomllib")
    o = Options().updated(intro_view="top", final_view="low", title='A "T"', fps=30)
    board = compile_storyboard(scene(2), o, "o.mp4")
    data = tomllib.loads(board.toml())
    steps = data.pop("step")
    layers = data.pop("layer")
    assert data.pop("tomogram") == "#1"
    assert [(entry["name"], entry["models"]) for entry in layers] == [("class 0", "#2"), ("class 1", "#3")]
    assert all("color" not in entry for entry in layers)  # reading it back must not recolour
    again = compile_storyboard(scene(2), Options().updated(**data), "o.mp4", steps=steps)
    assert again.commands() == board.commands()


def test_edited_sequence_second_sweep_hide_and_command():
    steps = [
        {"do": "view", "view": "top", "seconds": 0, "fit": "tomogram"},
        {"do": "sweep", "planes": [0, 49], "seconds": 2},
        {"do": "reveal", "layer": "CLASS 1", "fade": 1, "hold": 0.2, "opacity": 0.5},
        {"do": "command", "run": ["lighting soft", "set bgColor white"], "seconds": 0.4},
        {"do": "sweep", "planes": [49, 0], "seconds": 2, "name": "back down, layers on"},
        {"do": "sweep", "axis": "x", "planes": [0, 199], "seconds": 1},
        {"do": "hide", "layer": "#3", "fade": 1},
        {"do": "reveal", "layer": "class 0", "legend": False},
        {"do": "spin", "degrees": 90, "seconds": 2, "axis": "z"},
    ]
    board = compile_storyboard(scene(2), Options(), "o.mp4", steps=steps)
    cmds = board.commands()
    assert waited(cmds) == board.frames == 50 + 30 + 10 + 50 + 25 + 25 + 50
    assert [a.name for a in board.acts][3] == "back down, layers on"
    assert "volume #3 change surface transparency 0.500" in cmds  # the step's opacity
    assert "lighting soft" in cmds and "set bgColor white" in cmds
    assert "volume #1 region 0,0,0,0,99,49" in cmds  # an x slice spans the whole of y and z
    assert "turn z 1.80000 50 center #1" in cmds
    assert cmds.index("show #3 models") < cmds.index("hide #3 models", cmds.index("movie record size 1280,720 supersample 3"))
    assert len([c for c in cmds if c.startswith("2dlabels")]) == 1  # class 0 asked for no legend
    # the starting view has no frames, so it is applied before recording starts
    record = next(i for i, c in enumerate(cmds) if c.startswith("movie record"))
    assert "view tomoreveal_view1" in cmds[:record]


def test_hide_fades_out_then_restores_opacity_while_hidden():
    steps = [{"do": "reveal", "layer": "class 0", "hold": 0.2}, {"do": "hide", "layer": "class 0", "fade": 0.4}]
    cmds = compile_storyboard(scene(1), Options(), "o.mp4", steps=steps).commands()
    i = cmds.index("hide #2 models", cmds.index("show #2 models"))
    assert cmds[i - 2] == "volume #2 change surface transparency 1.000"
    assert cmds[i + 1] == "volume #2 change surface transparency 0.000"


@pytest.mark.parametrize("steps, message", [
    ([], "no steps"),
    ([{"seconds": 1}], 'no "do"'),
    ([{"do": "explode"}], "unknown do"),
    ([{"do": "hold", "second": 1}], "unknown entry second"),
    ([{"do": "hold", "seconds": -1}], "0 or more"),
    ([{"do": "sweep", "planes": [0, 50], "seconds": 1}], "outside the volume"),
    ([{"do": "sweep", "planes": [], "seconds": 1}], "list of plane numbers"),
    ([{"do": "sweep", "planes": [0, 5], "seconds": 1, "axis": "w"}], "axis"),
    ([{"do": "reveal", "layer": "nucleus", "hold": 1}], "the layers are"),
    ([{"do": "reveal", "hold": 1}], 'no "layer"'),
    ([{"do": "reveal", "layer": "class 0", "hold": 1, "opacity": 2}], "opacity"),
    ([{"do": "view", "view": "sideways", "seconds": 1}], "unknown view"),
    ([{"do": "view", "view": "top", "fit": "half", "seconds": 1}], "fit"),
    ([{"do": "command", "run": "", "seconds": 1}], "command"),
    ([{"do": "view", "view": "top"}], "records no frames"),
])
def test_bad_steps_say_what_is_wrong(steps, message):
    with pytest.raises(StoryboardError, match=message):
        compile_storyboard(scene(1), Options(), "o.mp4", steps=steps)


def test_shipped_sequence_example_compiles():
    tomllib = pytest.importorskip("tomllib")
    import pathlib

    path = pathlib.Path(__file__).parent.parent / "examples" / "sequence.toml"
    data = tomllib.loads(path.read_text())
    steps = data.pop("step")
    s = Scene(tomogram=Tomogram(spec="#1", size=(192, 192, 96)),
              layers=[Layer("Membranes", "#2"), Layer("Particles", "#3")])
    board = compile_storyboard(s, Options().updated(**data), "o.mp4", steps=steps)
    assert waited(board.commands()) == board.frames
    assert "second sweep, layers on" in [a.name for a in board.acts]


# --- quality and encoding


def encode_line(**changes):
    out = changes.pop("output", "o.mp4")
    cmds = compile_storyboard(scene(1), Options().updated(**changes), out).commands()
    return next(c for c in cmds if c.startswith("movie encode"))


def record_line(**changes):
    cmds = compile_storyboard(scene(1), Options().updated(**changes), "o.mp4").commands()
    return next(c for c in cmds if c.startswith("movie record"))


def test_encode_defaults_and_quality():
    assert encode_line() == 'movie encode "o.mp4" format h264 framerate 25 quality high wait true'
    assert "quality highest" in encode_line(quality="highest")


def test_bitrate_replaces_quality():
    line = encode_line(bitrate=8000)
    assert "bitrate 8000" in line and "quality" not in line


def test_format_follows_suffix_or_is_checked_against_it():
    assert "format vp8" in encode_line(output="o.webm")
    assert "format mov" in encode_line(output="/a.b/o.MOV")
    assert "format h264" in encode_line(format="h264")
    with pytest.raises(StoryboardError, match="written as .webm"):
        encode_line(format="vp8")
    with pytest.raises(StoryboardError, match="cannot tell the movie format"):
        encode_line(output="o.mkv")
    with pytest.raises(StoryboardError, match="cannot tell"):
        encode_line(output="noext")


def test_round_trip_and_frame_format():
    assert "roundTrip true" in encode_line(round_trip=True)
    assert record_line() == "movie record size 1280,720 supersample 3"
    assert record_line(frame_format="png") == "movie record size 1280,720 supersample 3 format png"


def test_presets_and_overrides():
    o = Options().updated(preset="draft")
    assert (o.width, o.height, o.supersample, o.fps, o.quality) == (640, 360, 1, 15, "medium")
    o = Options().updated(preset="4k", quality="good", fps=24)  # given with it: overrides it
    assert (o.width, o.height, o.fps, o.quality) == (3840, 2160, 24, "good")
    assert Options().updated(preset="standard") == Options().updated(preset="standard", width=1280)
    with pytest.raises(StoryboardError, match="unknown preset"):
        Options().updated(preset="imax")


@pytest.mark.parametrize("changes", [
    dict(quality="ultra"), dict(format="gif"), dict(frame_format="bmp"), dict(bitrate=0)])
def test_bad_encoding_options(changes):
    with pytest.raises(StoryboardError):
        compile_storyboard(scene(1), Options().updated(**changes), "o.mp4")


def test_storyboard_file_keeps_encoding_choices():
    tomllib = pytest.importorskip("tomllib")
    o = Options().updated(preset="hd", bitrate=6000, round_trip=True, frame_format="png")
    board = compile_storyboard(scene(1), o, "o.mp4")
    data = tomllib.loads(board.toml())
    assert (data["width"], data["height"], data["fps"]) == (1920, 1080, 30)
    assert data["bitrate"] == 6000 and data["round_trip"] is True and data["frame_format"] == "png"
    assert "preset" not in data  # written out as the settings it stands for


def test_title_contrasts_with_the_background():
    def title(background):
        s = scene()
        s.background = background
        board = compile_storyboard(s, Options(title="T"), "/tmp/o.mp4")
        return next(c for c in board.commands() if c.startswith('2dlabels text "T"'))

    assert " color white " in title(None) and " color white " in title((0.0, 0.0, 0.1))
    assert " color black " in title((1.0, 1.0, 1.0)) and " color black " in title((0.9, 0.9, 0.6))


def test_file_names_stay_out_of_the_legend_unless_asked():
    from tomoreveal.storyboard import looks_like_file_name

    assert all(looks_like_file_name(n) for n in ("membranes.mrc", "3.rec", "map.MRC.gz", "a b.em"))
    assert not any(looks_like_file_name(n) for n in ("Membranes", "class 2", "v1.2", ".mrc", "label 3"))

    s = scene(2)
    s.layers[0].name, s.layers[1].name = "membranes.mrc", "Ribosomes"

    def legend(**options):
        cmds = compile_storyboard(s, Options().updated(**options), "o.mp4").commands()
        return [c for c in cmds if c.startswith("2dlabels text")]

    assert len(legend()) == 1 and '"Ribosomes"' in legend()[0]
    assert len(legend(legend_filenames=True)) == 2
    assert legend(legend=False, legend_filenames=True) == []
    # a step that asks for its entry gets it, file name or not
    steps = [{"do": "sweep", "planes": [0, 49], "seconds": 1},
             {"do": "reveal", "layer": "membranes.mrc", "legend": True}]
    cmds = compile_storyboard(s, Options(), "o.mp4", steps=steps).commands()
    assert any('2dlabels text "membranes.mrc"' in c for c in cmds)
    assert "legend_filenames = false" in compile_storyboard(s, Options(), "o.mp4").toml()


def test_scalebar_text_and_commands():
    from tomoreveal.storyboard import scalebar_commands, scalebar_text

    assert scalebar_text(200, 1.0) == "200 px"  # voxel size 1: uncalibrated
    assert scalebar_text(200, 13.6) == "20 nm" and scalebar_text(50, 2.0) == "50 Å"
    assert scalebar_text(20000, 13.6) == "2 µm" and scalebar_text(500, None) == "50 nm"

    s = scene()
    assert scalebar_commands(s) == ([], [])  # off by default
    assert scalebar_commands(s, "auto") == ([], [])  # the session has no bar of its own
    place, hide = scalebar_commands(s, "500", size=20)
    assert place == ['tomoscalebar #1 length 500 color white size 20 label "50 nm"']
    assert hide == ["tomoscalebar #1 hide true"]
    s.scalebar, s.tomogram.voxel = 200.0, 1.0
    assert scalebar_commands(s) == (["2dlabels scalebar visibility false"], [])  # off by default
    assert scalebar_commands(s, "auto")[0] == ['tomoscalebar #1 length 200 color white size 16 label "200 px"']
    assert scalebar_commands(s, "auto", label="100 nm", color="black")[0] == [
        'tomoscalebar #1 length 200 color black size 16 label "100 nm"']
    assert scalebar_commands(s, "auto", label="none")[0] == ["tomoscalebar #1 length 200 color white size 16"]
    assert scalebar_commands(s, "none") == (["2dlabels scalebar visibility false"], [])
    for bad in ("long", "-5", "0"):
        with pytest.raises(StoryboardError):
            scalebar_commands(s, bad)


def test_scalebar_is_placed_per_view_and_hidden_while_the_camera_travels():
    s = scene()
    s.scalebar = 200.0
    cmds = compile_storyboard(s, Options().updated(intro_view="top", final_view="oblique",
                                                   scalebar="auto"),
                              "o.mp4").commands()
    place = [i for i, c in enumerate(cmds) if c.startswith("tomoscalebar #1 length 200")]
    hide = [i for i, c in enumerate(cmds) if c == "tomoscalebar #1 hide true"]
    record = next(i for i, c in enumerate(cmds) if c.startswith("movie record"))
    fly = next(i for i, c in enumerate(cmds) if re.fullmatch(r"view tomoreveal_view\d+ \d+", c))
    assert place[0] == record - 1  # placed for the opening view, before the first frame
    legs = [i for i, c in enumerate(cmds) if re.fullmatch(r"view tomoreveal_view\d+ \d+", c)]
    # off, then the legs of the fly (each "view" + "wait"), then on again
    assert len(hide) == 1 and hide[0] == fly - 1 and place[1] == legs[-1] + 2
    none = compile_storyboard(scene(), Options(), "o.mp4").commands()
    assert not any("scalebar" in c for c in none)
    off = compile_storyboard(s, Options(), "o.mp4")  # default: the session's bar is removed
    hides = [c for c in off.commands() if c == "2dlabels scalebar visibility false"]
    assert len(hides) == 1 and off.commands()[-1] == "2dlabels scalebar visibility true"
    assert not any("tomoscalebar" in c for c in off.commands())
    assert 'scalebar = "none"' in off.toml()


def test_reveal_while_the_slice_retreats():
    s = scene(2)
    o = Options().updated(reveal_when="retreat", sweep_seconds=6, lead_in_seconds=0, outro="none",
                          end_hold_seconds=0, fps=10)
    steps = default_steps(s, o)
    sweeps = [st for st in steps if st["do"] == "sweep"]
    assert [st["planes"] for st in sweeps] == [[0, 49], [49, 24]]  # forward, then the retreat
    assert "reveal" not in sweeps[0] and sweeps[1]["reveal"] == ["class 0", "class 1"]
    # one speed throughout: the time is shared by distance (49 and 25 planes of 74)
    assert sweeps[0]["seconds"] == pytest.approx(6 * 49 / 74) and sweeps[1]["seconds"] == pytest.approx(6 * 25 / 74)
    assert not any(st["do"] == "reveal" for st in steps)

    board = compile_storyboard(s, o, "o.mp4")
    cmds = board.commands()
    assert waited(cmds) == board.frames == 60
    retreat = next(a for a in board.acts if "fading in" in a.name)
    assert retreat.frames == 20
    body = retreat.commands
    shows = [i for i, c in enumerate(body) if c.startswith("show ")]
    assert [body[i] for i in shows] == ["show #2 models", "show #3 models"]
    # each fade takes fade_seconds (15 frames of the 20), so the second starts 5 frames in
    # and overlaps the first; both end fully opaque as the slice comes to rest
    assert waited(body[:shows[1]]) == 5
    assert body[shows[0] - 1] == "volume #2 change surface transparency 1.000"
    last = {spec: [c for c in body if c.startswith(f"volume {spec} change")][-1] for spec in ("#2", "#3")}
    assert all(c.endswith("transparency 0.000") for c in last.values())
    # the slice is still moving while they fade
    regions = [c for c in body if c.startswith("volume #1 region")]
    assert len(regions) >= 15 and regions[-1] == "volume #1 region 0,0,24,199,99,24"
    assert 'reveal = ["class 0", "class 1"]' in board.toml() and 'reveal_when' not in board.toml().split("[[step]]")[1]


def test_retreat_variants():
    s = scene(2)
    pop = default_steps(s, Options().updated(reveal_when="retreat", reveal="pop"))
    assert next(st for st in pop if st.get("reveal"))["fade"] == 0
    cmds = compile_storyboard(s, Options().updated(reveal_when="retreat", reveal="pop"), "o.mp4").commands()
    assert "volume #2 change surface transparency 0.000" in cmds
    assert not any("transparency 0.5" in c for c in cmds)  # no intermediate steps
    once = default_steps(s, Options().updated(reveal_when="retreat", sweep="once"))
    sweeps = [st for st in once if st["do"] == "sweep"]
    assert len(sweeps) == 1 and sweeps[0]["reveal"]  # a single leg: reveal during it
    still = Options().updated(reveal_when="retreat", sweep="once", first_plane=5, last_plane=5)
    with pytest.raises(StoryboardError):
        default_steps(s, still)
    with pytest.raises(StoryboardError):
        Options().updated(reveal_when="sometimes").validate()
    with pytest.raises(StoryboardError):  # a sweep cannot reveal a layer that does not exist
        compile_storyboard(s, Options(), "o.mp4", steps=[
            {"do": "sweep", "planes": [0, 9], "seconds": 1, "reveal": ["nothing"]}])


def test_gradual_fade_slower_retreat_and_overlap():
    s = scene(3)
    o = Options().updated(reveal_when="retreat", sweep_seconds=6, retreat_seconds=8, fade_seconds=4,
                          lead_in_seconds=0, outro="none", end_hold_seconds=0, fps=10)
    sweeps = [st for st in default_steps(s, o) if st["do"] == "sweep"]
    assert sweeps[0]["seconds"] == pytest.approx(6 * 49 / 74)  # the forward leg is not changed
    assert sweeps[1]["seconds"] == 8 and sweeps[1]["fade"] == 4
    body = next(a for a in compile_storyboard(s, o, "o.mp4").acts if "fading in" in a.name).commands
    shows = [i for i, c in enumerate(body) if c.startswith("show ")]
    # 80 frames, 40-frame fades: starts at 0, 20 and 40, the last ending with the sweep
    assert [waited(body[:i]) for i in shows] == [0, 20, 40]

    def alphas(spec):
        return [1 - float(c.rsplit(" ", 1)[1]) for c in body if c.startswith(f"volume {spec} change")]

    for spec in ("#2", "#3", "#4"):
        a = alphas(spec)
        assert len(a) == 41 and a[0] == 0 and a[-1] == 1  # hidden, then 40 steps up
        assert all(y >= x for x, y in zip(a, a[1:])) and max(y - x for x, y in zip(a, a[1:])) < 0.05
    # a fade longer than the sweep is the whole sweep, all layers together
    long = Options().updated(reveal_when="retreat", retreat_seconds=2, fade_seconds=30, fps=10,
                             lead_in_seconds=0, outro="none", end_hold_seconds=0)
    body = next(a for a in compile_storyboard(s, long, "o.mp4").acts if "fading in" in a.name).commands
    shows = [i for i, c in enumerate(body) if c.startswith("show ")]
    assert [waited(body[:i]) for i in shows] == [0, 0, 0]


def test_fly_goes_through_fitted_intermediate_views():
    from tomoreveal.storyboard import fly_waypoints

    path = fly_waypoints("top", "low", 30)  # 75 degrees of tilt, 20 of turn: 7 legs of under 12
    assert len(path) == 7 and path[-1][0] == "low" and sum(f for _, f in path) == 30
    tilts = [float(v.split(",")[0]) for v, _ in path[:-1]]
    assert tilts == sorted(tilts) and 0 < tilts[0] < 12 and tilts[-1] < 75
    assert fly_waypoints("top", "high", 3) == [("10,6.6667", 1), ("20,13.333", 1), ("high", 1)]
    assert fly_waypoints("session", "low", 30) == [("low", 30)]  # no angles to interpolate from
    assert fly_waypoints("top", "top", 30) == [("top", 30)] and fly_waypoints("top", "low", 1) == [("low", 1)]

    o = Options().updated(intro_view="top", final_view="low", fly_seconds=2, fps=15)
    board = compile_storyboard(scene(), o, "o.mp4")
    fly = next(a for a in board.acts if a.name == "fly to final view")
    moves = [c for c in fly.commands if c.startswith("view ")]
    assert len(moves) == 7 and fly.frames == 30 == waited(fly.commands)
    # every intermediate view is defined, fitted, in the setup
    for move in moves:
        assert f"view name {move.split()[1]}" in board.setup


# ---- the opaque tomogram keeps the session's look

def _session_tomogram(**kw):
    from tomoreveal.storyboard import Tomogram
    base = dict(spec="#1", size=(64, 64, 32), image_levels=[(1.0, 0.0), (-3.0, 1.0)],
                image_colors=[(0.5, 0.5, 0.5, 1.0)] * 2, color_mode="auto8")
    base.update(kw)
    return Tomogram(**base)


def test_opaque_look_blends_the_background_in():
    from tomoreveal.storyboard import opaque_look
    look, restore = opaque_look(_session_tomogram(), (1.0, 1.0, 1.0))
    assert look.startswith("colorMode opaque8 brightness 1 level ")
    # brightness 0 lets the white background through; brightness 1 is the plain colour
    assert look.endswith("level 1,1 color #ffffff")
    assert "level -3,1 color #808080" in look
    # half brightness: opacity 1 - 0.5**2 = 0.75, so 0.75 * 0.25 + 0.25 * 1 = 0.4375
    assert "level -1,1 color #707070" in look
    # nothing is drawn below the lowest level, so the background shows there too
    assert look.split(" level ")[1].endswith("color #ffffff")
    assert restore == "colorMode auto8 brightness 1 level 1,0 color #808080 level -3,1 color #808080"


def test_opaque_look_follows_a_dark_background():
    from tomoreveal.storyboard import opaque_look
    look, _ = opaque_look(_session_tomogram(), (0.0, 0.0, 0.0))
    assert look.endswith("level 1,1 color #000000")


def test_opaque_look_is_skipped_when_the_look_is_unknown_or_opaque():
    from tomoreveal.storyboard import Tomogram, opaque_look
    assert opaque_look(Tomogram(spec="#1", size=(8, 8, 8)), (1, 1, 1)) is None
    assert opaque_look(_session_tomogram(color_mode="opaque8"), (1, 1, 1)) is None
    assert opaque_look(_session_tomogram(), None) is None
