"""Settings panel: all compression options as a PySide6 form widget."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSpinBox,
    QSlider,
    QFormLayout,
    QWidget,
)

from src.models import Settings

VIDEO_CODECS = [
    ("NVENC H.264", "h264_nvenc"),
    ("NVENC HEVC", "hevc_nvenc"),
    ("NVENC AV1", "av1_nvenc"),
    ("x264 (CPU)", "libx264"),
    ("x265 (CPU)", "libx265"),
    ("SVT-AV1 (CPU)", "libsvtav1"),
]

CONTAINERS = [
    ("Keep original", "keep"),
    ("MP4", "mp4"),
    ("MOV", "mov"),
    ("MKV", "mkv"),
]

QUALITY_PRESETS = [
    ("High", "high"),
    ("Balanced", "balanced"),
    ("Smallest", "smallest"),
]

IMAGE_OUTPUTS = [
    ("Keep original", "keep"),
    ("PNG", "png"),
    ("JPG", "jpg"),
]


def _section_header(text: str) -> QWidget:
    """A horizontal rule with a section label, spanning the full form width."""
    frame = QFrame()
    frame.setFrameShape(QFrame.HLine)
    frame.setFrameShadow(QFrame.Sunken)
    layout = QHBoxLayout(frame)
    layout.setContentsMargins(0, 0, 0, 0)
    label = QLabel(text)
    layout.addWidget(label)
    return frame


class SettingsPanel(QWidget):
    """Form of all compression settings; get_settings() reads current values."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        # --- Video ---
        self.video_codec_combo = QComboBox()
        for label, value in VIDEO_CODECS:
            self.video_codec_combo.addItem(label, value)
        self.video_codec_combo.setCurrentIndex(0)

        self.container_combo = QComboBox()
        for label, value in CONTAINERS:
            self.container_combo.addItem(label, value)
        self.container_combo.setCurrentIndex(0)

        self.quality_combo = QComboBox()
        for label, value in QUALITY_PRESETS:
            self.quality_combo.addItem(label, value)
        self.quality_combo.setCurrentIndex(1)  # "Balanced"

        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Quality (CRF)", "crf")
        self.mode_combo.addItem("Target bitrate", "bitrate")
        self.mode_combo.addItem("Percent of original", "percent")
        self.mode_combo.setCurrentIndex(0)

        self.target_bitrate_spin = QDoubleSpinBox()
        self.target_bitrate_spin.setDecimals(2)
        self.target_bitrate_spin.setRange(0.10, 100)
        self.target_bitrate_spin.setSingleStep(0.10)
        self.target_bitrate_spin.setValue(8)
        self.target_bitrate_spin.setSuffix(" Mbps")
        self.target_bitrate_spin.setVisible(False)

        self.target_percent_spin = QSpinBox()
        self.target_percent_spin.setRange(5, 100)
        self.target_percent_spin.setValue(50)
        self.target_percent_spin.setSuffix(" %")
        self.target_percent_spin.setVisible(False)

        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)

        # --- Image ---
        self.image_out_combo = QComboBox()
        for label, value in IMAGE_OUTPUTS:
            self.image_out_combo.addItem(label, value)
        self.image_out_combo.setCurrentIndex(0)

        self.image_quality_slider = QSlider(Qt.Horizontal)
        self.image_quality_slider.setRange(1, 100)
        self.image_quality_slider.setValue(95)
        self.image_quality_label = QLabel("95")
        slider_row = QWidget()
        slider_layout = QHBoxLayout(slider_row)
        slider_layout.setContentsMargins(0, 0, 0, 0)
        slider_layout.addWidget(self.image_quality_slider, 1)
        slider_layout.addWidget(self.image_quality_label)
        self.image_quality_slider.valueChanged.connect(
            lambda v: self.image_quality_label.setText(str(v))
        )

        # PNG lossy strength: 0 = 無損, 1-9 = 有損強度.
        self.png_lossy_strength_spin = QSpinBox()
        self.png_lossy_strength_spin.setRange(0, 9)
        self.png_lossy_strength_spin.setValue(0)
        self.png_lossy_strength_spin.setSuffix("  (0=無損)")
        self.png_lossy_strength_spin.setToolTip(
            "0 = 無損（不壓縮，保留全部顏色，檔案不會變小）\n"
            "1-9 = 有損壓縮（量化顏色）：數字越大檔案越小、但顏色越糊\n"
            "  1 = 最輕（256色）  5 = 中等（64色）  9 = 最狠（16色）"
        )

        # --- Workers / options ---
        self.video_workers_spin = QSpinBox()
        self.video_workers_spin.setRange(1, 8)
        self.video_workers_spin.setValue(3)

        self.image_workers_spin = QSpinBox()
        self.image_workers_spin.setRange(1, 32)
        self.image_workers_spin.setValue(16)

        self.backup_check = QCheckBox("Backup originals to __backup__/")
        self.backup_check.setChecked(False)

        self.recursive_check = QCheckBox("Scan subdirectories")
        self.recursive_check.setChecked(True)

        self.skip_larger_check = QCheckBox("Skip if result is not smaller")
        self.skip_larger_check.setChecked(True)

        self.remove_metadata_check = QCheckBox("Strip image metadata (EXIF/XMP)")
        self.remove_metadata_check.setChecked(False)

        # --- Custom output name ---
        self.output_template_edit = QLineEdit()
        self.output_template_edit.setPlaceholderText(
            "e.g. {stem}_compressed.{ext}  (empty = keep original name)")
        self.output_template_edit.setToolTip(
            "Template for the output file name. Placeholders:\n"
            "  {stem} = original file name without extension\n"
            "  {ext}  = output extension (without dot)\n"
            "Example: {stem}_compressed.{ext}  ->  photo_compressed.jpg\n"
            "Empty = keep the original name (only the extension may change)."
        )

        # --- Fine video tuning ---
        # Custom CRF: checkbox + spinbox on one row.
        self.custom_crf_check = QCheckBox("Custom CRF")
        self.custom_crf_spin = QSpinBox()
        self.custom_crf_spin.setRange(0, 63)
        self.custom_crf_spin.setValue(23)
        self.custom_crf_spin.setEnabled(False)
        self.custom_crf_check.toggled.connect(self.custom_crf_spin.setEnabled)
        self.custom_crf_row = QWidget()
        crf_layout = QHBoxLayout(self.custom_crf_row)
        crf_layout.setContentsMargins(0, 0, 0, 0)
        crf_layout.addWidget(self.custom_crf_check)
        crf_layout.addWidget(self.custom_crf_spin)
        crf_layout.addStretch(1)
        self.custom_crf_row.setToolTip(
            "Override the quality preset with your own CRF value "
            "(lower = better quality / bigger file).")

        self.preset_combo = QComboBox()
        for name in ("ultrafast", "superfast", "veryfast", "faster", "fast",
                     "medium", "slower", "slow", "veryslow"):
            self.preset_combo.addItem(name)
        self.preset_combo.setCurrentText("medium")
        self.preset_combo.setToolTip(
            "x264/x265 speed preset (CPU codecs only). "
            "Faster = quicker but bigger file; slower = smaller file.")

        self.audio_bitrate_spin = QSpinBox()
        self.audio_bitrate_spin.setRange(32, 512)
        self.audio_bitrate_spin.setValue(192)
        self.audio_bitrate_spin.setSuffix(" kbps")
        self.audio_bitrate_spin.setSingleStep(32)
        self.audio_bitrate_spin.setToolTip(
            "Audio bitrate used when the audio must be re-encoded "
            "(e.g. opus in mp4). Copied audio is unaffected.")

        self.max_height_spin = QSpinBox()
        self.max_height_spin.setRange(0, 2160)
        self.max_height_spin.setValue(0)
        self.max_height_spin.setSingleStep(144)
        self.max_height_spin.setSuffix(" px")
        self.max_height_spin.setToolTip(
            "Scale the video down to this height (width keeps aspect "
            "ratio). 0 = no limit. Never upscales.")

        # --- Filters (applied when files are loaded) ---
        self.include_video_check = QCheckBox("Include videos")
        self.include_video_check.setChecked(True)

        self.include_image_check = QCheckBox("Include images")
        self.include_image_check.setChecked(True)

        self.ext_filter_edit = QLineEdit()
        self.ext_filter_edit.setPlaceholderText("e.g. .png,.jpg,.webp (empty = all)")
        self.ext_filter_edit.setToolTip(
            "Only files with these extensions are loaded. Comma-separated, "
            "empty means all."
        )

        # --- Layout ---
        form = QFormLayout(self)
        form.addRow(_section_header("Video"))
        form.addRow("Video codec", self.video_codec_combo)
        form.addRow("Container", self.container_combo)
        form.addRow("Mode", self.mode_combo)
        form.addRow("Quality preset", self.quality_combo)
        form.addRow("Custom CRF", self.custom_crf_row)
        form.addRow("Encoder preset", self.preset_combo)
        form.addRow("Target bitrate", self.target_bitrate_spin)
        form.addRow("Percent of original", self.target_percent_spin)
        form.addRow("Audio bitrate", self.audio_bitrate_spin)
        form.addRow("Max height", self.max_height_spin)
        form.addRow(_section_header("Image"))
        form.addRow("Image output", self.image_out_combo)
        form.addRow("Image quality", slider_row)
        form.addRow("PNG 壓縮 (0=無損 / 1-9=有損)", self.png_lossy_strength_spin)
        form.addRow(_section_header("Output"))
        form.addRow("Output name template", self.output_template_edit)
        form.addRow("Video workers", self.video_workers_spin)
        form.addRow("Image workers", self.image_workers_spin)
        form.addRow(self.backup_check)
        form.addRow(self.recursive_check)
        form.addRow(self.skip_larger_check)
        form.addRow(self.remove_metadata_check)
        form.addRow(_section_header("Filters (on load)"))
        form.addRow(self.include_video_check)
        form.addRow(self.include_image_check)
        form.addRow("Extension filter", self.ext_filter_edit)

        # Initial visibility state
        self._on_mode_changed(0)

    def _on_mode_changed(self, index: int) -> None:
        mode = self.mode_combo.currentData()
        self.quality_combo.setEnabled(mode == "crf")
        self.target_bitrate_spin.setVisible(mode == "bitrate")
        self.target_percent_spin.setVisible(mode == "percent")

    def get_settings(self) -> Settings:
        return Settings(
            video_codec=self.video_codec_combo.currentData(),
            container=self.container_combo.currentData(),
            quality=self.quality_combo.currentData(),
            mode=self.mode_combo.currentData(),
            target_bitrate=self.target_bitrate_spin.value(),
            target_percent=self.target_percent_spin.value(),
            custom_crf_enabled=self.custom_crf_check.isChecked(),
            custom_crf=self.custom_crf_spin.value(),
            encoder_preset=self.preset_combo.currentText(),
            audio_bitrate=self.audio_bitrate_spin.value(),
            max_height=self.max_height_spin.value(),
            image_out=self.image_out_combo.currentData(),
            image_quality=self.image_quality_slider.value(),
            png_lossy=self.png_lossy_strength_spin.value(),
            output_template=self.output_template_edit.text().strip(),
            video_workers=self.video_workers_spin.value(),
            image_workers=self.image_workers_spin.value(),
            backup=self.backup_check.isChecked(),
            recursive=self.recursive_check.isChecked(),
            skip_larger=self.skip_larger_check.isChecked(),
            remove_metadata=self.remove_metadata_check.isChecked(),
            include_video=self.include_video_check.isChecked(),
            include_image=self.include_image_check.isChecked(),
            ext_filter=self.ext_filter_edit.text().strip(),
        )
