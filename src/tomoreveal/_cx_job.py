# Copyright (c) 2026, Diamond Light Source
# SPDX-License-Identifier: Apache-2.0
"""Run inside ChimeraX by the ``tomo-reveal`` command line:

    chimerax --script "_cx_job.py job.json"

The job file names either a session or a set of files to open, the options,
and the output.  This file is the only one executed as a script by ChimeraX.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from chimerax.core.commands import run  # noqa: E402

from tomoreveal import cx  # noqa: E402


def _open(session, path):
    before = set(session.models.list())
    run(session, 'open "%s"' % path, log=False)
    return [m for m in session.models.list() if m not in before and len(m.id) == 1]


def main(session, job):
    label_names = {int(k): v for k, v in (job.get("label_names") or {}).items()}
    layers = None
    if job.get("session"):
        run(session, 'open "%s"' % job["session"], log=False)
    else:
        tomo = _open(session, job["tomogram"])[0]
        run(session, f"volume {cx._spec(tomo)} style image showOutlineBox true", log=False)
        n = 0
        step = int(job.get("seg_step") or 1)
        for seg in job.get("segs") or []:
            for m in _open(session, seg["path"]):
                spec = cx._spec(m)
                if cx._is_volume(m):
                    if cx.volume_kind(m) == "labels":
                        continue  # split per class by inspect_session
                    color = seg.get("color") or cx.PALETTE[n % len(cx.PALETTE)]
                    cx.show_mask_as_surface(session, m, color, seg.get("level", 0.5), step)
                elif seg.get("color"):
                    run(session, f"color {spec} {seg['color']}", log=False)
                if seg.get("name"):
                    run(session, 'rename %s "%s"' % (spec, seg["name"]), log=False)
                n += 1
        run(session, f"volume {cx._spec(tomo)} region all", log=False)
        run(session, "view", log=False)
        run(session, "lighting soft; lighting depthCue false", log=False)
    for command in job.get("commands") or []:
        run(session, command, log=False)

    if job.get("gallery") is not None:
        board = cx.make_gallery(
            session, job["output"], cxc=job.get("cxc"), dry_run=bool(job.get("dry_run")),
            tomogram=job.get("tomogram_spec"), storyboard=job.get("storyboard"),
            include_hidden=bool(job.get("include_hidden")), label_names=label_names,
            **job["gallery"],
        )
        print(board.summary(), file=sys.__stdout__, flush=True)
        return
    board = cx.make_movie(
        session, job["output"], cxc=job.get("cxc"),
        write_storyboard=job.get("write_storyboard"), dry_run=bool(job.get("dry_run")),
        tomogram=job.get("tomogram_spec"), layers=layers,
        storyboard=job.get("storyboard"), include_hidden=bool(job.get("include_hidden")),
        label_names=label_names, **(job.get("options") or {}),
    )
    print(board.summary(), file=sys.__stdout__, flush=True)
    if job.get("save_session"):
        run(session, 'save "%s"' % job["save_session"], log=False)


try:
    with open(sys.argv[1]) as _f:
        main(session, json.load(_f))  # noqa: F821  (ChimeraX provides ``session``)
except BaseException:
    # A GUI ChimeraX shows errors in its log panel and still exits 0, so the
    # caller would see nothing: print the traceback and exit non-zero here.
    import traceback

    traceback.print_exc(file=sys.__stderr__)
    sys.__stderr__.flush()
    os._exit(1)
