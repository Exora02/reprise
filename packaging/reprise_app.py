"""Entry point for the standalone apps built with PyInstaller (see .github/workflows/release.yml)."""

import multiprocessing

from reprise.cli import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
