# Copyright (c) 2026, Diamond Light Source
# SPDX-License-Identifier: Apache-2.0
import argparse

import pytest

from tomoreveal import cli


def parse(*argv):
    """Parse a ``movie`` command line the way main() does, without running it."""
    captured = {}
    original = cli.cmd_movie
    cli.cmd_movie = lambda args: captured.setdefault("args", args) and 0
    try:
        cli.main(["movie", *argv])
    finally:
        cli.cmd_movie = original
    return captured["args"]


def test_job_from_files_defaults_to_top_view(tmp_path):
    args = parse("--tomogram", "t.mrc", "--seg", "Membranes=m.mrc,color=#ff0000",
                 "--seg", "r.mrc,level=0.3", "-o", str(tmp_path / "o.mp4"), "--fps", "30")
    job = cli.build_job(args)
    assert job["options"] == {"fps": 30, "intro_view": "top", "final_view": "oblique"}
    assert job["segs"][0]["name"] == "Membranes" and job["segs"][0]["color"] == "#ff0000"
    assert "name" not in job["segs"][1] and job["segs"][1]["level"] == 0.3
    assert job["session"] is None and job["tomogram"].endswith("t.mrc")


def test_job_from_session_keeps_session_view(tmp_path):
    job = cli.build_job(parse("--session", "s.cxs", "-o", "o.mp4", "--no-legend",
                              "--label-name", "2=ribosome"))
    assert job["options"] == {"legend": False}
    assert job["label_names"] == {2: "ribosome"}


@pytest.mark.parametrize("argv", [
    ["-o", "o.mp4"],
    ["--session", "s.cxs", "--tomogram", "t.mrc", "-o", "o.mp4"],
    ["--session", "s.cxs", "--seg", "m.mrc", "-o", "o.mp4"],
    ["--tomogram", "t.mrc", "-o", "o.mp4"],
])
def test_inconsistent_sources_refused(argv):
    with pytest.raises(SystemExit):
        cli.build_job(parse(*argv))


def test_bad_seg_extra():
    with pytest.raises(argparse.ArgumentTypeError):
        cli._parse_seg("a=b.mrc,colour=red")


def test_chimerax_command_headless_and_gui():
    headless = cli.chimerax_command("chimerax", "/j.json", gui=False)
    assert "--offscreen" in headless and headless[-1].endswith("_cx_job.py /j.json")
    assert "--offscreen" not in cli.chimerax_command("chimerax", "/j.json", gui=True)


def test_phantom_and_split_labels_round_trip(tmp_path):
    np = pytest.importorskip("numpy")
    mrcfile = pytest.importorskip("mrcfile")
    from tomoreveal.volumes import make_phantom, split_labels

    paths = make_phantom(str(tmp_path / "p"), shape=(24, 48, 48), voxel=7.5)
    names = {1: "membranes", 2: "particles", 3: "filament"}
    out = split_labels(paths["labels"], str(tmp_path / "split"), names)
    assert [p.rsplit("/", 1)[1] for p in out] == ["membranes.mrc", "particles.mrc", "filament.mrc"]
    with mrcfile.open(paths["labels"]) as lab:
        labels = lab.data.copy()
    total = np.zeros(labels.shape, int)
    for value, path in zip((1, 2, 3), out):
        with mrcfile.open(path) as m, mrcfile.open(paths[names[value]]) as ref:
            assert set(np.unique(m.data)) <= {0, 1}
            assert np.array_equal(m.data, labels == value)
            assert np.array_equal(m.data, ref.data)  # same as the phantom's own mask
            assert float(m.voxel_size.x) == pytest.approx(7.5)
            total += m.data
    assert total.max() == 1  # classes do not overlap


def test_clean_env_drops_only_snap_paths():
    env = {"GTK_PATH": "/snap/code/1/usr/lib/gtk", "GTK_THEME": "Adwaita", "PATH": "/usr/bin",
           "LD_LIBRARY_PATH": "/snap/core20/lib:/opt/lib", "LOCPATH": "/snap/x/locale"}
    assert cli.clean_env(env) == {"GTK_THEME": "Adwaita", "PATH": "/usr/bin",
                                  "LD_LIBRARY_PATH": "/opt/lib"}


def test_sheet_command_spacing_and_grid():
    command = cli.sheet_command("m.mp4", "s.png", frames=12, columns=4, width=320, total=626)
    chain = command[command.index("-vf") + 1]
    assert "mod(n\\,52)" in chain and "tile=4x3" in chain and "scale=320:-2" in chain
    chain = cli.sheet_command("m.mp4", "s.png", 5, 4, 320, total=3)[7]
    assert "mod(n\\,1)" in chain and "tile=4x2" in chain
    with pytest.raises(ValueError):
        cli.sheet_command("m.mp4", "s.png", 0, 4, 320, total=10)
