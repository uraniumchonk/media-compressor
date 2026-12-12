"""python -m mc.gui — launch the desktop GUI."""
from __future__ import annotations

import sys

from .app import create_app
from .main_window import MainWindow


def main() -> None:
    app = create_app()
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
