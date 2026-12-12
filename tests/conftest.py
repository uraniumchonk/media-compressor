"""Shared pytest setup: offscreen Qt for the GUI tests.

Only sets the environment here; PySide6 is imported by the GUI modules
themselves, so the core (headless) test run works even without Qt installed.
"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
