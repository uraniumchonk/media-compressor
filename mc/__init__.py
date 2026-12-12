"""Media Compressor v2 — batch video/image compression engine + GUI.

Rewrite of the v1 ``src/`` package with a decision/execution split:
:mod:`mc.plans` resolves every compression decision purely (argv in,
nothing executed), :mod:`mc.ffmpeg_runner` / :mod:`mc.images` execute,
:mod:`mc.safety` owns the data-loss contracts, :mod:`mc.pipeline`
orchestrates, and :mod:`mc.cli` + :mod:`mc.gui` are the two front ends.
"""
__version__ = "2.0.0"
