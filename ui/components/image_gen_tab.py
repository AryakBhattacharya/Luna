import os
import subprocess
from PyQt6.QtCore import QSettings, Qt, pyqtSignal
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from services.comfy_client import ComfyClient
from services.image_generator import (
    ASPECT_RATIOS,
    ImageGenResult,
    default_image_output_dir,
)
from ui.worker import ImageGenWorker


class _ImageHistoryCard(QFrame):
    """Card displaying a generated image result."""

    use_for_video = pyqtSignal(str)

    def __init__(self, result: ImageGenResult, parent=None):
        super().__init__(parent)
        self.setObjectName("downloadCard")
        self._file_path = result.file_path

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(10)

        if result.success and result.file_path and os.path.exists(result.file_path):
            thumb = QLabel()
            thumb.setFixedSize(64, 64)
            thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
            pix = QPixmap(result.file_path).scaled(
                64, 64, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
            thumb.setPixmap(pix)
            layout.addWidget(thumb)

        info_col = QVBoxLayout()
        info_col.setSpacing(3)

        top_row = QHBoxLayout()
        top_row.setSpacing(8)
        badge = QLabel(result.model or "Image")
        badge.setObjectName("platformBadge")
        top_row.addWidget(badge)

        prompt_lbl = QLabel(result.prompt)
        prompt_lbl.setStyleSheet("font-weight: 600; color: #E5E7EB;")
        prompt_lbl.setWordWrap(True)
        top_row.addWidget(prompt_lbl, 1)
        info_col.addLayout(top_row)

        if result.success:
            sub = QLabel(f"{result.width}×{result.height} | Seed {result.seed} | {result.file_path}")
            sub.setStyleSheet("color: #9CA3AF; font-size: 8.5pt;")
            sub.setWordWrap(True)
            info_col.addWidget(sub)
        else:
            err = QLabel(result.error or "Image generation failed")
            err.setStyleSheet("color: #F87171; font-size: 8.5pt;")
            err.setWordWrap(True)
            info_col.addWidget(err)

        layout.addLayout(info_col, 1)

        if result.success and result.file_path and os.path.exists(result.file_path):
            video_btn = QPushButton("To Video")
            video_btn.setObjectName("secondaryBtn")
            video_btn.setToolTip("Use this image as the starting frame in Video Generation")
            video_btn.clicked.connect(lambda: self.use_for_video.emit(self._file_path))
            layout.addWidget(video_btn)

            open_btn = QPushButton("Open")
            open_btn.setObjectName("secondaryBtn")
            open_btn.clicked.connect(self._open_file)
            layout.addWidget(open_btn)

            folder_btn = QPushButton("Folder")
            folder_btn.setObjectName("secondaryBtn")
            folder_btn.clicked.connect(self._open_folder)
            layout.addWidget(folder_btn)

    def _open_file(self):
        if self._file_path and os.path.exists(self._file_path):
            os.startfile(self._file_path)

    def _open_folder(self):
        if self._file_path and os.path.exists(self._file_path):
            subprocess.Popen(["explorer", "/select,", os.path.normpath(self._file_path)])


class ImageGenTab(QWidget):
    """Dedicated local image generation tab backed by ComfyUI."""

    status_changed = pyqtSignal(str)
    send_to_video_requested = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._settings = QSettings("Luna", "ImageGen")
        self._worker: ImageGenWorker | None = None
        self._client = ComfyClient()

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 12, 20, 12)
        root.setSpacing(12)

        # Header
        hdr_row = QHBoxLayout()
        hdr_col = QVBoxLayout()
        title = QLabel("Image Generation (Local ComfyUI)")
        title.setStyleSheet("font-size: 16pt; font-weight: 700; color: #F9FAFB;")
        subtitle = QLabel("Uncensored local generation via F:\\Luna Models\\ComfyUI (SDXL & FLUX)")
        subtitle.setStyleSheet("color: #9CA3AF; font-size: 9.5pt;")
        hdr_col.addWidget(title)
        hdr_col.addWidget(subtitle)
        hdr_row.addLayout(hdr_col, 1)

        self.refresh_btn = QPushButton("Refresh Models")
        self.refresh_btn.setObjectName("secondaryBtn")
        self.refresh_btn.clicked.connect(self.refresh_models)
        hdr_row.addWidget(self.refresh_btn)

        self.open_models_btn = QPushButton("Models Folder")
        self.open_models_btn.setObjectName("secondaryBtn")
        self.open_models_btn.clicked.connect(self._open_models_folder)
        hdr_row.addWidget(self.open_models_btn)
        root.addLayout(hdr_row)

        # Prompt Box
        prompt_card = QFrame()
        prompt_card.setObjectName("downloadCard")
        p_layout = QVBoxLayout(prompt_card)
        p_layout.setContentsMargins(14, 14, 14, 14)
        p_layout.setSpacing(10)

        self.prompt_input = QPlainTextEdit()
        self.prompt_input.setObjectName("chatInput")
        self.prompt_input.setPlaceholderText("Describe the image you want to generate...")
        self.prompt_input.setFixedHeight(78)
        p_layout.addWidget(self.prompt_input)

        self.neg_input = QLineEdit()
        self.neg_input.setObjectName("urlInput")
        self.neg_input.setPlaceholderText("Negative prompt (SDXL only, e.g., blurry, watermark, low quality)")
        p_layout.addWidget(self.neg_input)

        # Row 1: Pipeline, Model, Aspect Ratio
        row1 = QHBoxLayout()
        row1.setSpacing(10)

        row1.addWidget(QLabel("Pipeline:"))
        self.pipeline_combo = QComboBox()
        self.pipeline_combo.addItem("SDXL / Checkpoint", "sdxl")
        self.pipeline_combo.addItem("FLUX (GGUF / FP8)", "flux")
        self.pipeline_combo.currentIndexChanged.connect(self.refresh_models)
        row1.addWidget(self.pipeline_combo)

        row1.addWidget(QLabel("Model:"))
        self.model_combo = QComboBox()
        self.model_combo.setMinimumWidth(220)
        row1.addWidget(self.model_combo, 1)

        row1.addWidget(QLabel("Size:"))
        self.size_combo = QComboBox()
        for label in ASPECT_RATIOS:
            self.size_combo.addItem(label)
        row1.addWidget(self.size_combo)
        p_layout.addLayout(row1)

        # Row 2: Steps, CFG, Seed, Save To, Generate
        row2 = QHBoxLayout()
        row2.setSpacing(10)

        row2.addWidget(QLabel("Steps:"))
        self.steps_spin = QSpinBox()
        self.steps_spin.setRange(1, 100)
        self.steps_spin.setValue(25)
        row2.addWidget(self.steps_spin)

        row2.addWidget(QLabel("CFG:"))
        self.cfg_spin = QDoubleSpinBox()
        self.cfg_spin.setRange(1.0, 20.0)
        self.cfg_spin.setSingleStep(0.5)
        self.cfg_spin.setValue(6.5)
        row2.addWidget(self.cfg_spin)

        row2.addWidget(QLabel("Seed (-1=rand):"))
        self.seed_spin = QSpinBox()
        self.seed_spin.setRange(-1, 2147483647)
        self.seed_spin.setValue(-1)
        row2.addWidget(self.seed_spin)

        row2.addStretch()

        self.generate_btn = QPushButton("Generate Image")
        self.generate_btn.setObjectName("sendBtn")
        self.generate_btn.setMinimumWidth(130)
        self.generate_btn.clicked.connect(self.start_generation)
        row2.addWidget(self.generate_btn)

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setObjectName("secondaryBtn")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self.cancel_generation)
        row2.addWidget(self.cancel_btn)
        p_layout.addLayout(row2)

        # Output folder row
        dir_row = QHBoxLayout()
        dir_row.setSpacing(8)
        dir_lbl = QLabel("Save to:")
        dir_lbl.setStyleSheet("color: #9CA3AF;")
        dir_row.addWidget(dir_lbl)

        saved_dir = self._settings.value("output_dir", default_image_output_dir())
        self.dir_input = QLineEdit(saved_dir)
        self.dir_input.setObjectName("urlInput")
        self.dir_input.setReadOnly(True)
        dir_row.addWidget(self.dir_input, 1)

        browse_btn = QPushButton("Browse")
        browse_btn.setObjectName("secondaryBtn")
        browse_btn.clicked.connect(self._browse_dir)
        dir_row.addWidget(browse_btn)
        p_layout.addLayout(dir_row)

        root.addWidget(prompt_card)

        # Status + Progress
        self.status_label = QLabel("Ready")
        self.status_label.setStyleSheet("color: #9CA3AF; font-size: 9pt;")
        root.addWidget(self.status_label)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(6)
        root.addWidget(self.progress_bar)

        # Preview + History split
        content_row = QHBoxLayout()
        content_row.setSpacing(12)

        self.preview_label = QLabel("Generated image preview will appear here")
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setMinimumSize(280, 260)
        self.preview_label.setStyleSheet(
            "background-color: #111827; border: 1px solid #374151; border-radius: 8px; color: #6B7280;"
        )
        content_row.addWidget(self.preview_label, 1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.history_container = QWidget()
        self.history_layout = QVBoxLayout(self.history_container)
        self.history_layout.setContentsMargins(0, 0, 0, 0)
        self.history_layout.setSpacing(8)
        self.history_layout.addStretch()
        scroll.setWidget(self.history_container)
        content_row.addWidget(scroll, 1)

        root.addLayout(content_row, 1)
        self.refresh_models()

    def refresh_models(self):
        pipeline = self.pipeline_combo.currentData()
        self.model_combo.clear()
        if pipeline == "flux":
            models = self._client.list_models("diffusion_models") + self._client.list_models("unet")
        else:
            models = self._client.list_models("checkpoints")

        if models:
            for m in models:
                self.model_combo.addItem(m, m)
        else:
            folder = "diffusion_models" if pipeline == "flux" else "checkpoints"
            self.model_combo.addItem(f"(No models found in models/{folder})", "")

    def _open_models_folder(self):
        pipeline = self.pipeline_combo.currentData()
        sub = "diffusion_models" if pipeline == "flux" else "checkpoints"
        target = os.path.join(self._client.comfy_dir, "models", sub)
        os.makedirs(target, exist_ok=True)
        os.startfile(target)

    def _browse_dir(self):
        chosen = QFileDialog.getExistingDirectory(self, "Choose Output Folder", self.dir_input.text())
        if chosen:
            self.dir_input.setText(chosen)
            self._settings.setValue("output_dir", chosen)

    def start_generation(self):
        if self._worker and self._worker.isRunning():
            return

        prompt = self.prompt_input.toPlainText().strip()
        model_name = self.model_combo.currentData() or ""
        if not prompt:
            self.status_label.setText("Please enter an image prompt.")
            return

        width, height = ASPECT_RATIOS[self.size_combo.currentText()]
        pipeline = self.pipeline_combo.currentData()

        self.generate_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self.progress_bar.setRange(0, 0)
        self.status_label.setText("Preparing generation...")
        self.status_changed.emit("Generating image...")

        self._worker = ImageGenWorker(
            prompt=prompt,
            model_name=model_name,
            pipeline_type=pipeline,
            negative_prompt=self.neg_input.text().strip(),
            width=width,
            height=height,
            steps=self.steps_spin.value(),
            cfg=self.cfg_spin.value(),
            seed=self.seed_spin.value(),
            output_dir=self.dir_input.text(),
        )
        self._worker.status_updated.connect(self._on_status)
        self._worker.finished.connect(self._on_finished)
        self._worker.start()

    def cancel_generation(self):
        if self._worker and self._worker.isRunning():
            self._worker.cancel()
            self.status_label.setText("Cancelling...")

    def _on_status(self, msg: str):
        self.status_label.setText(msg)
        self.status_changed.emit(msg)

    def _on_finished(self, result: ImageGenResult):
        self.generate_btn.setEnabled(True)
        self.cancel_btn.setEnabled(False)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100 if result.success else 0)

        if result.success:
            self.status_label.setText(f"Saved: {os.path.basename(result.file_path)}")
            self.status_changed.emit("Image Ready")
            if result.file_path and os.path.exists(result.file_path):
                pix = QPixmap(result.file_path).scaled(
                    self.preview_label.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                self.preview_label.setPixmap(pix)
        else:
            self.status_label.setText(result.error or "Generation failed")
            self.status_changed.emit("Image Generation Failed")

        card = _ImageHistoryCard(result)
        card.use_for_video.connect(self.send_to_video_requested.emit)
        self.history_layout.insertWidget(0, card)
