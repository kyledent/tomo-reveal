# Copyright (c) 2026, Diamond Light Source
# SPDX-License-Identifier: Apache-2.0
"""``tomo-reveal`` command line.

    tomo-reveal movie --session scene.cxs -o reveal.mp4
    tomo-reveal movie --tomogram t.mrc --seg membranes=m.mrc --seg ribosomes=r.mrc -o reveal.mp4
    tomo-reveal movie --tomogram t.mrc --labels labels.mrc --label-name 1=membrane -o reveal.mp4
    tomo-reveal views --session scene.cxs -o views.png
    tomo-reveal split-labels labels.mrc -o masks/
    tomo-reveal phantom -o phantom/
    tomo-reveal sheet reveal.mp4 -o sheet.png
    tomo-reveal shrink reveal.mp4 -o reveal.png --max-size 1MB

``movie`` and ``views`` start ChimeraX (headless by default) and need nothing
but the standard library on this side.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import fields

from . import __version__
from .storyboard import Options


def _abs(path):
    return os.path.abspath(os.path.expanduser(path)) if path else path


def _add_option_arguments(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group("movie options (override the storyboard file)")
    for f in fields(Options):
        flag = "--" + f.name.replace("_", "-")
        if f.type == "bool":
            group.add_argument(flag, action=argparse.BooleanOptionalAction, default=None,
                               help=f"default {f.default}")
        else:
            kind = {"int": int, "Optional[int]": int, "float": float,
                    "Optional[float]": float}.get(f.type, str)
            group.add_argument(flag, type=kind, default=None, metavar=kind.__name__.upper(),
                               help=f"default {f.default!r}")


def _parse_seg(text: str) -> dict:
    """NAME=FILE[,color=#rrggbb][,level=0.5]  (or just FILE)."""
    head, *extras = text.split(",")
    name, sep, path = head.partition("=")
    if not sep:
        name, path = "", head
    seg = {"path": _abs(path)}
    if name:
        seg["name"] = name
    for extra in extras:
        key, sep, value = extra.partition("=")
        if key not in ("color", "level") or not sep:
            raise argparse.ArgumentTypeError(f"bad --seg extra {extra!r}; use color=... or level=...")
        seg[key] = float(value) if key == "level" else value
    return seg


def _parse_label_name(text: str):
    value, sep, name = text.partition("=")
    if not sep or not value.isdigit():
        raise argparse.ArgumentTypeError(f"bad --label-name {text!r}; use VALUE=NAME")
    return int(value), name


def _source_job(args) -> dict:
    """The part of a job that says what to show: a session, or files to open."""
    if bool(args.session) == bool(args.tomogram):
        raise SystemExit("tomo-reveal: give either --session or --tomogram")
    if args.session and (args.seg or args.labels):
        raise SystemExit("tomo-reveal: --seg/--labels go with --tomogram, not --session")
    if args.tomogram and not (args.seg or args.labels):
        raise SystemExit("tomo-reveal: --tomogram needs at least one --seg or --labels")
    segs = list(args.seg or [])
    if args.labels:
        segs.append({"path": _abs(args.labels)})
    return {
        "session": _abs(args.session),
        "tomogram": _abs(args.tomogram),
        "tomogram_spec": args.tomogram_model,
        "segs": segs,
        "seg_step": args.seg_step,
        "label_names": dict(args.label_name or []),
        "commands": list(args.command or []),
        "storyboard": _abs(args.storyboard),
        "include_hidden": args.include_hidden,
        "output": _abs(args.output),
        "cxc": _abs(args.emit_cxc),
        "dry_run": args.dry_run,
    }


def build_job(args) -> dict:
    """The JSON job handed to ChimeraX (see ``_cx_job.py``) for a movie."""
    job = _source_job(args)
    options = {f.name: getattr(args, f.name) for f in fields(Options)
               if getattr(args, f.name) is not None}
    if args.tomogram and not args.storyboard:  # no session, so no camera to keep
        options.setdefault("intro_view", "top")
        options.setdefault("final_view", "oblique")
    job.update(write_storyboard=_abs(args.write_storyboard),
               save_session=_abs(args.save_session), options=options)
    return job


def build_views_job(args) -> dict:
    """The job for a gallery of camera views."""
    from .gallery import check_image_name, default_views
    from .storyboard import StoryboardError, view_angles

    job = _source_job(args)
    views = list(args.view or default_views(session_camera=bool(args.session)))
    try:
        check_image_name(job["output"])
        for view in views:
            view_angles(view)
    except StoryboardError as e:
        raise SystemExit(f"tomo-reveal: {e}")
    job["gallery"] = {
        "views": views, "columns": args.columns, "width": args.width, "height": args.height,
        "supersample": args.supersample, "axis": args.axis, "rest_plane": args.rest_plane,
        "fit": args.fit, "label_size": args.label_size, "tiles_dir": _abs(args.tiles_dir),
        "scalebar": args.scalebar, "scalebar_label": args.scalebar_label,
        "scalebar_color": args.scalebar_color,
    }
    return job


def chimerax_command(chimerax: str, job_path: str, gui: bool) -> list:
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_cx_job.py")
    command = [chimerax]
    if not gui:
        command += ["--nogui", "--offscreen"]
    return command + ["--exit", "--script", f"{script} {job_path}"]


def clean_env(env=None) -> dict:
    """The environment for a GUI ChimeraX.  A shell inside a snap-packaged
    application (an IDE terminal, say) exports GTK/GIO paths into the snap;
    a non-snap GUI program that inherits them fails to start."""
    env = dict(os.environ if env is None else env)
    for key in list(env):
        if key.startswith(("GTK_", "GDK_PIXBUF_", "GIO_")) or key == "LOCPATH":
            if "/snap/" in env[key]:
                del env[key]
    if "LD_LIBRARY_PATH" in env:
        kept = [p for p in env["LD_LIBRARY_PATH"].split(":") if p and "/snap/" not in p]
        if kept:
            env["LD_LIBRARY_PATH"] = ":".join(kept)
        else:
            del env["LD_LIBRARY_PATH"]
    return env


def cmd_movie(args) -> int:
    return _run_job(build_job(args), args)


def cmd_views(args) -> int:
    return _run_job(build_views_job(args), args)


def _run_job(job: dict, args) -> int:
    chimerax = args.chimerax or os.environ.get("CHIMERAX") or shutil.which("chimerax") \
        or shutil.which("ChimeraX")
    if not chimerax:
        raise SystemExit("tomo-reveal: ChimeraX not found; use --chimerax or set CHIMERAX")
    with tempfile.NamedTemporaryFile("w", suffix=".json", prefix="tomoreveal_", delete=False) as f:
        json.dump(job, f, indent=1)
    try:
        command = chimerax_command(chimerax, f.name, args.gui)
        if args.verbose:
            print(" ".join(command), file=sys.stderr)
        code = subprocess.run(command, env=clean_env() if args.gui else None).returncode
    finally:
        os.unlink(f.name)
    if code:
        return code
    if not args.dry_run and not os.path.exists(job["output"]):
        print(f"tomo-reveal: ChimeraX exited without writing {job['output']}", file=sys.stderr)
        return 1
    return 0


def sheet_command(movie: str, out: str, frames: int, columns: int, width: int,
                  total: int, ffmpeg: str = "ffmpeg") -> list:
    """ffmpeg command that tiles ``frames`` evenly spaced frames of ``movie``."""
    if frames < 1 or columns < 1:
        raise ValueError("frames and columns must be at least 1")
    every = max(1, total // frames)
    rows = -(-frames // columns)
    chain = f"select='not(mod(n\\,{every}))',scale={width}:-2,tile={columns}x{rows}"
    return [ffmpeg, "-loglevel", "error", "-y", "-i", movie, "-vf", chain,
            "-frames:v", "1", out]


def cmd_sheet(args) -> int:
    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not (ffmpeg and ffprobe):
        raise SystemExit("tomo-reveal: sheet needs ffmpeg and ffprobe on PATH")
    if not os.path.isfile(args.movie):
        raise SystemExit(f"tomo-reveal: no such movie: {args.movie}")
    probe = subprocess.run(
        [ffprobe, "-v", "error", "-select_streams", "v:0", "-count_packets",
         "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", args.movie],
        capture_output=True, text=True, check=True)
    total = int(probe.stdout.strip().rstrip(","))
    command = sheet_command(args.movie, args.out, args.frames, args.columns, args.width,
                            total, ffmpeg)
    return subprocess.run(command).returncode


def cmd_shrink(args) -> int:
    from . import share

    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        raise SystemExit("tomo-reveal: shrink needs ffmpeg and ffprobe on PATH")
    if not os.path.isfile(args.movie):
        raise SystemExit(f"tomo-reveal: no such movie: {args.movie}")
    try:
        limit = share.parse_size(args.max_size)
        best = share.shrink(
            args.movie, args.out, limit, format=args.format or "",
            max_width=args.max_width, min_width=args.min_width, max_fps=args.max_fps,
            min_fps=args.min_fps, colors=args.colors, quality=args.quality, trim=args.trim,
            log=(lambda line: print(line, file=sys.stderr)) if args.verbose else None)
    except share.ShareError as e:
        raise SystemExit(f"tomo-reveal: {e}")
    print(f"{args.out}: {best.size / 1e6:.2f} MB, {best.setting} "
          f"({len(best.tried)} encodings tried)")
    if not best.fits:
        print(f"tomo-reveal: {args.out} is over the {args.max_size} limit even at the smallest "
              "setting; lower --min-width or --min-fps, use --format webp, or shorten the movie",
              file=sys.stderr)
        return 1
    return 0


def cmd_split_labels(args) -> int:
    from .volumes import split_labels

    for path in split_labels(args.labels, args.out, dict(args.label_name or [])):
        print(path)
    return 0


def cmd_phantom(args) -> int:
    from .volumes import make_phantom

    for name, path in make_phantom(args.out, seed=args.seed).items():
        print(f"{name}\t{path}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="tomo-reveal", description=__doc__.split("\n\n")[0])
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    m = sub.add_parser("movie", help="record the reveal movie",
                       formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    _add_source_arguments(m)
    out = m.add_argument_group("output")
    out.add_argument("-o", "--output", required=True, help="movie file (.mp4, .webm, .mov, ...)")
    out.add_argument("--storyboard", help="storyboard file (.toml or .json)")
    out.add_argument("--write-storyboard", metavar="FILE",
                     help="write the sequence as an editable storyboard file (.toml); "
                          "edit it and pass it back with --storyboard")
    out.add_argument("--emit-cxc", metavar="FILE", help="also write the ChimeraX command script")
    out.add_argument("--save-session", metavar="FILE", help="save the final scene as a session")
    out.add_argument("--dry-run", action="store_true", help="print the storyboard, record nothing")
    _add_run_arguments(m)
    _add_option_arguments(m)
    m.set_defaults(func=cmd_movie)

    v = sub.add_parser("views", help="gallery of camera views of the finished scene, as one image",
                       formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    _add_source_arguments(v)
    out = v.add_argument_group("output")
    out.add_argument("-o", "--output", required=True, help="gallery image (.png or .jpg)")
    out.add_argument("--view", action="append", metavar="VIEW",
                     help="a view to include: session, a preset or TILT,TURN in degrees; repeat "
                          "(write --view=-10,20 when the tilt is negative). Default: the "
                          "session's camera, if there is a session, and every preset")
    out.add_argument("--columns", type=int, default=0, help="tiles per row (0: a near-square grid)")
    out.add_argument("--width", type=int, default=640, help="width of each tile in pixels")
    out.add_argument("--height", type=int, default=360, help="height of each tile in pixels")
    out.add_argument("--supersample", type=int, default=3, help="edge smoothing")
    out.add_argument("--axis", choices="xyz", default="z", help="the axis the movie slices along")
    out.add_argument("--rest-plane", type=int, default=None,
                     help="tomogram plane shown (default: the session's, else the middle)")
    out.add_argument("--fit", choices=("all", "tomogram"), default="all",
                     help="frame everything shown, or the tomogram alone")
    out.add_argument("--label-size", type=int, default=0, help="caption size in pixels (0: automatic)")
    out.add_argument("--tiles-dir", metavar="DIR", help="also keep the single stills here")
    out.add_argument("--scalebar", default="none",
                     help="scale bar: none, auto (the session's own, labelled), or a length in scene units")
    out.add_argument("--scalebar-label", default="", help='text beside the bar; "none" for no text')
    out.add_argument("--scalebar-color", default="white")
    out.add_argument("--storyboard", help="storyboard file: only its tomogram and [[layer]] "
                                          "entries are used")
    out.add_argument("--emit-cxc", metavar="FILE", help="also write the ChimeraX command script")
    out.add_argument("--dry-run", action="store_true", help="list the views, render nothing")
    _add_run_arguments(v)
    v.set_defaults(func=cmd_views)

    s = sub.add_parser("split-labels", help="write one binary mask per class of a label volume")
    s.add_argument("labels")
    s.add_argument("-o", "--out", required=True, help="output directory")
    s.add_argument("--label-name", action="append", type=_parse_label_name, metavar="VALUE=NAME")
    s.set_defaults(func=cmd_split_labels)

    p = sub.add_parser("phantom", help="write a small synthetic tomogram with three classes")
    p.add_argument("-o", "--out", required=True, help="output directory")
    p.add_argument("--seed", type=int, default=0)
    p.set_defaults(func=cmd_phantom)

    c = sub.add_parser("sheet", help="contact sheet of evenly spaced frames of a movie (needs ffmpeg)")
    c.add_argument("movie")
    c.add_argument("-o", "--out", required=True, help="image file, e.g. sheet.png")
    c.add_argument("--frames", type=int, default=12)
    c.add_argument("--columns", type=int, default=4)
    c.add_argument("--width", type=int, default=480, help="width of each tile in pixels")
    c.set_defaults(func=cmd_sheet)

    k = sub.add_parser(
        "shrink", formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        help="looping animation (animated PNG, GIF or WebP) of a movie, fitted to a file size "
             "by lowering frame size and frame rate together (needs ffmpeg)")
    k.add_argument("movie")
    k.add_argument("-o", "--out", required=True, help="animation file: .png (animated PNG), .gif or .webp")
    k.add_argument("--max-size", default="1MB", help="largest file allowed, e.g. 1MB, 750k, 2.5MiB")
    k.add_argument("--format", choices=("apng", "gif", "webp"), help="default: from the file suffix")
    k.add_argument("--max-width", type=int, default=640, help="widest frame tried, in pixels")
    k.add_argument("--min-width", type=int, default=160, help="narrowest frame tried")
    k.add_argument("--max-fps", type=float, default=15.0, help="highest frame rate tried")
    k.add_argument("--min-fps", type=float, default=5.0, help="lowest frame rate tried")
    k.add_argument("--colors", type=int, default=256, help="palette size for animated PNG and GIF")
    k.add_argument("--quality", type=int, default=70, help="WebP quality, 0-100")
    k.add_argument("--trim", action=argparse.BooleanOptionalAction, default=True,
                   help="cut off plain margins left and right of the picture")
    k.add_argument("-v", "--verbose", action="store_true", help="list each encoding tried")
    k.set_defaults(func=cmd_shrink)

    args = parser.parse_args(argv)
    return args.func(args)


def _add_run_arguments(parser: argparse.ArgumentParser) -> None:
    run = parser.add_argument_group("running ChimeraX")
    run.add_argument("--chimerax", help="ChimeraX executable (default: $CHIMERAX, then PATH)")
    run.add_argument("--gui", action="store_true", help="render in a ChimeraX window instead of headless")
    run.add_argument("-v", "--verbose", action="store_true")


def _add_source_arguments(m: argparse.ArgumentParser) -> None:
    src = m.add_argument_group("what to show")
    src.add_argument("--session", help="ChimeraX session (.cxs) holding the tomogram and its segmentations")
    src.add_argument("--tomogram", help="tomogram volume file (instead of --session)")
    src.add_argument("--seg", action="append", type=_parse_seg, metavar="NAME=FILE[,color=C][,level=L]",
                     help="a segmentation: a mask volume, surface or model file; repeat, in reveal order")
    src.add_argument("--labels", help="label volume: one layer per non-zero value")
    src.add_argument("--label-name", action="append", type=_parse_label_name, metavar="VALUE=NAME",
                     help="name for a label value; repeat")
    src.add_argument("--seg-step", type=int, default=1, help="subsampling step for mask surfaces")
    src.add_argument("--tomogram-model", metavar="SPEC",
                     help="model spec of the tomogram, e.g. '#1' (default: the largest density volume)")
    src.add_argument("--include-hidden", action="store_true",
                     help="also reveal models that are hidden in the session")
    src.add_argument("--command", action="append", metavar="CMD",
                     help="extra ChimeraX command to run first; repeat")


if __name__ == "__main__":
    sys.exit(main())
