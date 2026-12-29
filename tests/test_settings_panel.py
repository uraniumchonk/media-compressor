"""Tests for src.gui.settings_panel: SettingsPanel widget and get_settings()."""
from __future__ import annotations

import os
import sys

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from src.gui.settings_panel import SettingsPanel  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication(sys.argv)
    yield app


@pytest.fixture
def panel(qapp):
    return SettingsPanel()


def test_defaults(panel):
    s = panel.get_settings()
    assert s.video_codec == "h264_nvenc"
    assert s.container == "keep"
    assert s.quality == "balanced"
    assert s.image_out == "keep"
    assert s.image_quality == 95
    assert s.video_workers == 3
    assert s.image_workers == 16
    assert s.backup is False  # 預設不備份
    assert s.remove_metadata is False  # 預設不移除 metadata
    assert s.recursive is True
    assert s.output_template == ""
    assert s.custom_crf_enabled is False
    assert s.custom_crf == 23
    assert s.encoder_preset == "medium"
    assert s.audio_bitrate == 192
    assert s.max_height == 0


def test_change_video_codec(panel):
    panel.video_codec_combo.setCurrentIndex(2)  # NVENC AV1
    assert panel.get_settings().video_codec == "av1_nvenc"


def test_change_container(panel):
    panel.container_combo.setCurrentIndex(1)  # MP4
    assert panel.get_settings().container == "mp4"


def test_target_bitrate_accepts_fractional_mbps(panel):
    panel.target_bitrate_spin.setValue(0.48)
    assert panel.get_settings().target_bitrate == 0.48


def test_change_image_quality_slider(panel):
    panel.image_quality_slider.setValue(50)
    assert panel.get_settings().image_quality == 50


def test_backup_default_off(panel):
    assert panel.backup_check.isChecked() is False
    assert panel.get_settings().backup is False


def test_check_backup(panel):
    panel.backup_check.setChecked(True)
    assert panel.get_settings().backup is True


def test_custom_crf_toggle(panel):
    assert panel.custom_crf_spin.isEnabled() is False
    panel.custom_crf_check.setChecked(True)
    panel.custom_crf_spin.setValue(28)
    s = panel.get_settings()
    assert s.custom_crf_enabled is True
    assert s.custom_crf == 28


def test_output_template(panel):
    panel.output_template_edit.setText("  {stem}_small.{ext}  ")
    assert panel.get_settings().output_template == "{stem}_small.{ext}"


def test_fine_video_options(panel):
    panel.preset_combo.setCurrentText("veryfast")
    panel.audio_bitrate_spin.setValue(128)
    panel.max_height_spin.setValue(1080)
    s = panel.get_settings()
    assert s.encoder_preset == "veryfast"
    assert s.audio_bitrate == 128
    assert s.max_height == 1080
