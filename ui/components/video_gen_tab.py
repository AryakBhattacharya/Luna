import os
import subprocess
from PyQt6.QtCore import QSettings, Qt, pyqtSignal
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
from services.video_generator import (
    VIDEO_RESOLUTIONS,
    VideoGenResult,
    default_video_output_dir,
)
from ui.worker import VideoGenWorker


class _VideoHistoryCard(QFrame):
    """Card displaying a generated video result."""

    def __init__(self, result: VideoGenResult, parent=None):
        super().__init__(parent)
        self.setObjectName("downloadCard")
        self._file_path = result.file_path

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(10)

        info_col = QVBoxLayout()
        info_col.setSpacing(3)

        top_row = QHBoxLayout()
        top_row.setSpacing(8)
        badge = QLabel(result.model or "Video")
        badge.setObjectName("platformBadge")
        top_row.addWidget(badge)

        prompt_lbl = QLabel(result.prompt)
        prompt_lbl.setStyleSheet("font-weight: 600; color: #E5E7EB;")
        prompt_lbl.setWordWrap(True)
        top_row.addWidget(prompt_lbl, 1)
        info_col.addLayout(top_row)

        if result.success:
            sub = QLabel(
                f"{result.width}×{result.height} | {result.length} frames @ {result.fps}fps | {result.file_path}"
            )
            sub.setStyleSheet("color: #9CA3AF; font-size: 8.5pt;")
            sub.setWordWrap(True)
            info_col.addWidget(sub)
        else:
            err = QLabel(result.error or "Video generation failed")
            err.setStyleSheet("color: #F87171; font-size: 8.5pt;")
            err.setWordWrap(True)
            info_col.addWidget(err)

        layout.addLayout(info_col, 1)

        if result.success and result.file_path and os.path.exists(result.file_path):
            open_btn = QPushButton("Play Video")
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


class VideoGenTab(QWidget):
    """Dedicated local video generation tab backed by ComfyUI (Wan 2.1/2.2 & LTX-Video)."""

    status_changed = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._settings = QSettings("Luna", "VideoGen")
        self._worker: VideoGenWorker | None = None
        self._client = ComfyClient()

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 12, 20, 12)
        root.setSpacing(12)

        # Header
        hdr_row = QHBoxLayout()
        hdr_col = QVBoxLayout()
        title = QLabel("Video Generation (Local ComfyUI)")
        title.setStyleSheet("font-size: 16pt; font-weight: 700; color: #F9FAFB;")
        subtitle = QLabel("Text-to-Video & Image-to-Video via Wan 2.1/2.2 or LTX-Video (8 GB VRAM optimized)")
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

        # Form Card
        card = QFrame()
        card.setObjectName("downloadCard")
        v_layout = QVBoxLayout(card)
        v_layout.setContentsMargins(14, 14, 14, 14)
        v_layout.setSpacing(10)

        self.prompt_input = QPlainTextEdit()
        self.prompt_input.setObjectName("chatInput")
        self.prompt_input.setPlaceholderText("Describe the video motion, scene, and camera movement...")
        self.prompt_input.setFixedHeight(78)
        v_layout.addWidget(self.prompt_input)

        self.neg_input = QLineEdit()
        self.neg_input.setObjectName("urlInput")
        self.neg_input.setPlaceholderText("Negative prompt (optional, e.g., static, distorted, watermark)")
        v_layout.addWidget(self.neg_input)

        # Reference Image (optional for I2V)
        img_row = QHBoxLayout()
        img_row.setSpacing(8)
        img_lbl = QLabel("Start Image (I2V):")
        img_lbl.setStyleSheet("color: #9CA3AF;")
        img_row.addWidget(img_lbl)

        self.ref_image_input = QLineEdit()
        self.ref_image_input.setObjectName("urlInput")
        self.ref_image_input.setPlaceholderText("Optional — leave empty for Text-to-Video")
        self.ref_image_input.setReadOnly(True)
        img_row.addWidget(self.ref_image_input, 1)

        pick_img_btn = QPushButton("Choose Image")
        pick_img_btn.setObjectName("secondaryBtn")
        pick_img_btn.clicked.connect(self._pick_ref_image)
        img_row.addWidget(pick_img_btn)

        clear_img_btn = QPushButton("Clear")
        clear_img_btn.setObjectName("secondaryBtn")
        clear_img_btn.clicked.connect(lambda: self.ref_image_input.clear())
        img_row.addWidget(clear_img_btn)
        v_layout.addLayout(img_row)

        # Row 1: Pipeline, Model, Resolution
        row1 = QHBoxLayout()
        row1.setSpacing(10)

        row1.addWidget(QLabel("Pipeline:"))
        self.pipeline_combo = QComboBox()
        self.pipeline_combo.addItem("Wan 2.1 / 2.2", "wan")
        self.pipeline_combo.addItem("LTX-Video", "ltx")
        self.pipeline_combo.currentIndexChanged.connect(self.refresh_models)
        row1.addWidget(self.pipeline_combo)

        row1.addWidget(QLabel("Model:"))
        self.model_combo = QComboBox()
        self.model_combo.setMinimumWidth(220)
        row1.addWidget(self.model_combo, 1)

        row1.addWidget(QLabel("Resolution:"))
        self.res_combo = QComboBox()
        for label in VIDEO_RESOLUTIONS:
            self.res_combo.addItem(label)
        row1.addWidget(self.res_combo)
        v_layout.addLayout(row1)

        # Row 2: Frames, FPS, Steps, CFG, Seed, Generate
        row2 = QHBoxLayout()
        row2.setSpacing(10)

        row2.addWidget(QLabel("Frames:"))
        self.frames_spin = QSpinBox()
        self.frames_spin.setRange(9, 161)
        self.frames_spin.setSingleStep(4)
        self.frames_spin.setValue(49)
        row2.addWidget(self.frames_spin)

        row2.addWidget(QLabel("FPS:"))
        self.fps_spin = QSpinBox()
        self.fps_spin.setRange(8, 30)
        self.fps_spin.setValue(16)
        row2.addWidget(self.fps_spin)

        row2.addWidget(QLabel("Steps:"))
        self.steps_spin = QSpinBox()
        self.steps_spin.setRange(4, 60)
        self.steps_spin.setValue(20)
        row2.addWidget(self.steps_spin)

        row2.addWidget(QLabel("CFG:"))
        self.cfg_spin = QDoubleSpinBox()
        self.cfg_spin.setRange(1.0, 15.0)
        self.cfg_spin.setSingleStep(0.5)
        self.cfg_spin.setValue(5.0)
        row2.addWidget(self.cfg_spin)

        row2.addWidget(QLabel("Seed:"))
        self.seed_spin = QSpinBox()
        self.seed_spin.setRange(-1, 2147483647)
        self.seed_spin.setValue(-1)
        row2.addWidget(self.seed_spin)

        row2.addStretch()

        self.generate_btn = QPushButton("Generate Video")
        self.generate_btn.setObjectName("sendBtn")
        self.generate_btn.setMinimumWidth(130)
        self.generate_btn.clicked.connect(self.start_generation)
        row2.addWidget(self.generate_btn)

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setObjectName("secondaryBtn")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self.cancel_generation)
        row2.addWidget(self.cancel_btn)
        v_layout.addLayout(row2)

        # Output folder row
        dir_row = QHBoxLayout()
        dir_row.setSpacing(8)
        dir_lbl = QLabel("Save to:")
        dir_lbl.setStyleSheet("color: #9CA3AF;")
        dir_row.addWidget(dir_lbl)

        saved_dir = self._settings.value("output_dir", default_video_output_dir())
        self.dir_input = QLineEdit(saved_dir)
        self.dir_input.setObjectName("urlInput")
        self.dir_input.setReadOnly(True)
        dir_row.addWidget(self.dir_input, 1)

        browse_btn = QPushButton("Browse")
        browse_btn.setObjectName("secondaryBtn")
        browse_btn.clicked.connect(self._browse_dir)
        dir_row.addWidget(browse_btn)
        v_layout.addLayout(dir_row)

        root.addWidget(card)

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

        # History list
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.history_container = QWidget()
        self.history_layout = QVBoxLayout(self.history_container)
        self.history_layout.setContentsMargins(0, 0, 0, 0)
        self.history_layout.setSpacing(8)
        self.history_layout.addStretch()
        scroll.setWidget(self.history_container)
        root.addWidget(scroll, 1)

        self.refresh_models()

    def set_start_image(self, path: str):
        self.ref_image_input.setText(path)

    def refresh_models(self):
        pipeline = self.pipeline_combo.currentData()
        self.model_combo.clear()
        if pipeline == "ltx":
            models = self._client.list_models("checkpoints")
        else:
            models = self._client.list_models("diffusion_models") + self._client.list_models("unet")

        if models:
            for m in models:
                self.model_combo.addItem(m, m)
        else:
            folder = "checkpoints" if pipeline == "ltx" else "diffusion_models"
            self.model_combo.addItem(f"(No models found in models/{folder})", "")

    def _open_models_folder(self):
        pipeline = self.pipeline_combo.currentData()
        sub = "checkpoints" if pipeline == "ltx" else "diffusion_models"
        target = os.path.join(self._client.comfy_dir, "models", sub)
        os.makedirs(target, exist_ok=True)
        os.startfile(target)

    def _pick_ref_image(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Starting Image", "", "Images (*.png *.jpg *.jpeg *.webp *.bmp)"
        )
        if path:
            self.ref_image_input.setText(path)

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
            self.status_label.setText("Please enter a video prompt.")
            return

        width, height = VIDEO_RESOLUTIONS[self.res_combo.currentText()]
        pipeline = self.pipeline_combo.currentData()

        self.generate_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self.progress_bar.setRange(0, 0)
        self.status_label.setText("Preparing video generation...")
        self.status_changed.emit("Generating video...")

        self._worker = VideoGenWorker(
            prompt=prompt,
            model_name=model_name,
            pipeline_type=pipeline,
            negative_prompt=self.neg_input.text().strip(),
            start_image_path=self.ref_image_input.text().strip(),
            width=width,
            height=height,
            length=self.frames_spin.value(),
            fps=self.fps_spin.value(),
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

    def _on_finished(self, result: VideoGenResult):
        self.generate_btn.setEnabled(True)
        self.cancel_btn.setEnabled(False)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100 if result.success else 0)

        if result.success:
            self.status_label.setText(f"Saved: {os.path.basename(result.file_path)}")
            self.status_changed.emit("Video Ready")
        else:
            self.status_label.setText(result.error or "Video generation failed")
            self.status_changed.emit("Video Generation Failed")

        self.history_layout.insertWidget(0, _VideoHistoryCard(result))
