"""Media Compressor v2 — GUI entry point.

CLI (scriptable, same engine): ``python -m mc --help``.
"""
from __future__ import annotations

import sys

from mc.gui.app import create_app
from mc.gui.main_window import MainWindow


def main() -> None:
    app = create_app()
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
