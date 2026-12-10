#!/usr/bin/env python3
"""Development entry point: ``python3 main.py`` from the source tree.

Python puts this file's directory on ``sys.path``, so the package imports
directly. The installed launcher (see meson.build) calls the same ``main``.
"""

import sys

from ytdlp_gui.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
