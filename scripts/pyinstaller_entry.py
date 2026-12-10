"""Точка входа для сборки автономного бинарника через PyInstaller."""

from __future__ import annotations

import io
import sys

if sys.platform == "win32":
    for _stream in (sys.stdout, sys.stderr):
        if isinstance(_stream, io.TextIOWrapper):
            _stream.reconfigure(encoding="utf-8", errors="replace")

from code_reviewer.cli.app import run  # noqa: E402

if __name__ == "__main__":
    run()
