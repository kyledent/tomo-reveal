# Copyright (c) 2026, Diamond Light Source
# SPDX-License-Identifier: Apache-2.0
"""Open this file in ChimeraX to add the ``tomoreveal`` and ``tomoviews`` commands:

    open /path/to/tomo-reveal/chimerax/tomoreveal_cmd.py

To have it in every ChimeraX, put that line in
Favorites > Settings > Startup > "Execute these commands at startup".
"""
import os
import sys

_src = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
if _src not in sys.path:
    sys.path.insert(0, _src)

from tomoreveal.cx import register_command  # noqa: E402

register_command(session.logger)  # noqa: F821  (ChimeraX provides ``session``)
session.logger.info(  # noqa: F821
    "tomoreveal and tomoviews commands registered; try: tomoreveal ~/reveal.mp4 dryRun true"
)
