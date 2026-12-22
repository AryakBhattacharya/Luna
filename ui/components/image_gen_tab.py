import os
import subprocess
from PyQt6.QtCore import QSettings, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QPixmap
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
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from services.comfy_client import ComfyClient
from services.generation_logger import GenerationLogEntry, GenerationLogger
from services.image_generator import (
    ASPECT_RATIOS,
    ImageGenResult,
    default_image_output_dir,
)
from services.model_registry import classify_checkpoint
from services.prompt_intelligence import (
    PROMPT_MODES,
    REFERENCE_PURPOSES,
    ReferenceImageSpec,
    process_media_request,
)
from services.style_system import CREATIVE_TEMPLATES, IMAGE_STYLES
from ui.components.request_debug_dialog import RequestDebugDialog
from ui.worker import ImageGenWorker


def _style_swatch_icon(c1: str, c2: str) -> QIcon:
    pm = QPixmap(14, 14)
    pm.fill(QColor(c1))
    return QIcon(pm)


class ImageGenTab(QWidget):
    """Dedicated local image generation tab backed by ComfyUI."""

    status_changed = pyqtSignal(str)
    send_to_video_requested = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._settings = QSettings("Luna", "ImageGen")
        self._worker: ImageGenWorker | None = None
        self._client = ComfyClient()
        self._gen_logger = GenerationLogger()
        self._current_image_path: str = ""
        self._current_pixmap: QPixmap | None = None
        self._last_seed: int = -1
        self._last_processed = None
        self._last_params: dict = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 12, 20, 12)
        root.setSpacing(10)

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

        self.debug_btn = QPushButton("Debug Request")
        self.debug_btn.setObjectName("secondaryBtn")
        self.debug_btn.clicked.connect(lambda: RequestDebugDialog(self, media_type="image").exec())
        hdr_row.addWidget(self.debug_btn)

        self.refresh_btn = QPushButton("Refresh Models")
        self.refresh_btn.setObjectName("secondaryBtn")
        self.refresh_btn.clicked.connect(self.refresh_models)
        hdr_row.addWidget(self.refresh_btn)

        self.open_models_btn = QPushButton("Models Folder")
        self.open_models_btn.setObjectName("secondaryBtn")
        self.open_models_btn.clicked.connect(self._open_models_folder)
        hdr_row.addWidget(self.open_models_btn)
        root.addLayout(hdr_row)

        # Prompt & Controls Card
        prompt_card = QFrame()
        prompt_card.setObjectName("downloadCard")
        p_layout = QVBoxLayout(prompt_card)
        p_layout.setContentsMargins(14, 12, 14, 12)
        p_layout.setSpacing(8)

        self.prompt_input = QPlainTextEdit()
        self.prompt_input.setObjectName("chatInput")
        self.prompt_input.setPlaceholderText("Describe the image you want to generate...")
        self.prompt_input.setMinimumHeight(145)
        self.prompt_input.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        p_layout.addWidget(self.prompt_input)

        self.neg_input = QLineEdit()
        self.neg_input.setObjectName("urlInput")
        self.neg_input.setPlaceholderText("Optional extra negative prompt (merged with style negatives on SDXL)")
        p_layout.addWidget(self.neg_input)

        # Style, Creative Template & Prompt Mode Row
        style_row = QHBoxLayout()
        style_row.setSpacing(10)

        style_row.addWidget(QLabel("Style:"))
        self.style_combo = QComboBox()
        for sid, preset in IMAGE_STYLES.items():
            self.style_combo.addItem(
                _style_swatch_icon(*preset.preview_colors),
                preset.name,
                sid,
            )
            idx = self.style_combo.count() - 1
            self.style_combo.setItemData(idx, preset.description, Qt.ItemDataRole.ToolTipRole)
        self.style_combo.currentIndexChanged.connect(self._update_compatibility_hint)
        style_row.addWidget(self.style_combo, 1)

        style_row.addWidget(QLabel("Template:"))
        self.template_combo = QComboBox()
        for tid, tpl in CREATIVE_TEMPLATES.items():
            self.template_combo.addItem(tpl.name, tid)
        style_row.addWidget(self.template_combo)

        style_row.addWidget(QLabel("Prompt Mode:"))
        self.mode_combo = QComboBox()
        for m in PROMPT_MODES:
            self.mode_combo.addItem(m, m)
        style_row.addWidget(self.mode_combo)
        p_layout.addLayout(style_row)

        # Reference Image Row
        ref_row = QHBoxLayout()
        ref_row.setSpacing(8)
        ref_row.addWidget(QLabel("Reference:"))
        self.ref_path_input = QLineEdit()
        self.ref_path_input.setObjectName("urlInput")
        self.ref_path_input.setPlaceholderText("Optional reference image path")
        self.ref_path_input.setReadOnly(True)
        ref_row.addWidget(self.ref_path_input, 1)

        self.ref_purpose_combo = QComboBox()
        for p in REFERENCE_PURPOSES:
            self.ref_purpose_combo.addItem(p.title(), p)
        ref_row.addWidget(self.ref_purpose_combo)

        ref_pick_btn = QPushButton("Upload Ref")
        ref_pick_btn.setObjectName("secondaryBtn")
        ref_pick_btn.clicked.connect(self._pick_ref_image)
        ref_row.addWidget(ref_pick_btn)

        ref_clear_btn = QPushButton("Clear")
        ref_clear_btn.setObjectName("secondaryBtn")
        ref_clear_btn.clicked.connect(self.ref_path_input.clear)
        ref_row.addWidget(ref_clear_btn)
        p_layout.addLayout(ref_row)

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
        self.model_combo.setMinimumWidth(90)
        self.model_combo.currentIndexChanged.connect(self._on_model_changed)
        row1.addWidget(self.model_combo, 1)

        row1.addWidget(QLabel("Size:"))
        self.size_combo = QComboBox()
        for label in ASPECT_RATIOS:
            self.size_combo.addItem(label)
        row1.addWidget(self.size_combo)
        p_layout.addLayout(row1)

        self.compat_label = QLabel("")
        self.compat_label.setStyleSheet("color: #9CA3AF; font-size: 8.5pt;")
        p_layout.addWidget(self.compat_label)

        # Row 2: Steps, CFG, Seed, Generate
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

        self.reuse_seed_btn = QPushButton("Reuse Seed")
        self.reuse_seed_btn.setObjectName("secondaryBtn")
        self.reuse_seed_btn.setEnabled(False)
        self.reuse_seed_btn.clicked.connect(self._reuse_last_seed)
        row2.addWidget(self.reuse_seed_btn)

        row2.addStretch()

        self.generate_btn = QPushButton("Generate Image")
        self.generate_btn.setObjectName("sendBtn")
        self.generate_btn.setMinimumWidth(90)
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

        # Full-width Preview + 3 Action Buttons
        preview_card = QFrame()
        preview_card.setObjectName("downloadCard")
        pv_layout = QVBoxLayout(preview_card)
        pv_layout.setContentsMargins(12, 12, 12, 12)
        pv_layout.setSpacing(10)

        self.preview_label = QLabel("Generated image preview will appear here")
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setMinimumHeight(120)
        self.preview_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.preview_label.setStyleSheet(
            "background-color: #111827; border: 1px solid #374151; border-radius: 8px; color: #6B7280;"
        )
        pv_layout.addWidget(self.preview_label, 1)

        actions_row = QHBoxLayout()
        actions_row.setSpacing(10)
        actions_row.addStretch()

        self.to_video_btn = QPushButton("To Video")
        self.to_video_btn.setObjectName("secondaryBtn")
        self.to_video_btn.setToolTip("Use this image as the starting frame in Video Generation")
        self.to_video_btn.setEnabled(False)
        self.to_video_btn.clicked.connect(self._send_to_video)
        actions_row.addWidget(self.to_video_btn)

        self.regen_same_btn = QPushButton("Regen (Same Seed)")
        self.regen_same_btn.setObjectName("secondaryBtn")
        self.regen_same_btn.setEnabled(False)
        self.regen_same_btn.clicked.connect(lambda: self._regenerate(same_seed=True))
        actions_row.addWidget(self.regen_same_btn)

        self.regen_new_btn = QPushButton("Regen (New Seed)")
        self.regen_new_btn.setObjectName("secondaryBtn")
        self.regen_new_btn.setEnabled(False)
        self.regen_new_btn.clicked.connect(lambda: self._regenerate(same_seed=False))
        actions_row.addWidget(self.regen_new_btn)

        self.open_btn = QPushButton("Open")
        self.open_btn.setObjectName("secondaryBtn")
        self.open_btn.setEnabled(False)
        self.open_btn.clicked.connect(self._open_file)
        actions_row.addWidget(self.open_btn)

        self.folder_btn = QPushButton("Folder")
        self.folder_btn.setObjectName("secondaryBtn")
        self.folder_btn.setEnabled(False)
        self.folder_btn.clicked.connect(self._open_folder)
        actions_row.addWidget(self.folder_btn)

        actions_row.addStretch()
        pv_layout.addLayout(actions_row)

        root.addWidget(preview_card, 1)
        self.refresh_models()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_preview_pixmap()

    def _update_preview_pixmap(self):
        if self._current_pixmap and not self._current_pixmap.isNull():
            scaled = self._current_pixmap.scaled(
                self.preview_label.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self.preview_label.setPixmap(scaled)

    def refresh_models(self):
        pipeline = self.pipeline_combo.currentData()
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        self.model_combo.addItem("Auto (Style-Aware)", "")
        if pipeline == "flux":
            models = self._client.list_models("diffusion_models") + self._client.list_models("unet")
        else:
            models = self._client.list_models("checkpoints")

        if models:
            for m in models:
                cap = classify_checkpoint(m, pipeline)
                self.model_combo.addItem(f"{cap.display_name} [{cap.style_family}]", m)
        else:
            folder = "diffusion_models" if pipeline == "flux" else "checkpoints"
            self.model_combo.addItem(f"(No models found in models/{folder})", "__none__")
        self.model_combo.blockSignals(False)
        self._on_model_changed()

    def _pick_ref_image(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose Reference Image", "", "Images (*.png *.jpg *.jpeg *.webp *.bmp)"
        )
        if path:
            self.ref_path_input.setText(path)

    def _reuse_last_seed(self):
        if self._last_seed >= 0:
            self.seed_spin.setValue(self._last_seed)

    def _regenerate(self, same_seed: bool):
        if same_seed and self._last_seed >= 0:
            self.seed_spin.setValue(self._last_seed)
        else:
            self.seed_spin.setValue(-1)
        self.start_generation()

    def _on_model_changed(self):
        model_id = self.model_combo.currentData() or ""
        pipeline = self.pipeline_combo.currentData()
        if model_id and model_id != "__none__":
            cap = classify_checkpoint(model_id, pipeline)
            self.steps_spin.setValue(cap.default_steps)
            self.cfg_spin.setValue(cap.default_cfg)
        self._update_compatibility_hint()

    def _update_compatibility_hint(self):
        style_id = self.style_combo.currentData() or "photorealistic"
        model_id = self.model_combo.currentData() or ""
        pipeline = self.pipeline_combo.currentData()
        if model_id == "__none__":
            self.compat_label.setText("No models installed in this pipeline folder.")
            self.compat_label.setStyleSheet("color: #F87171; font-size: 8.5pt;")
            return
        models = (
            [(pipeline, self.model_combo.itemData(i)) for i in range(self.model_combo.count()) if self.model_combo.itemData(i) not in ("", "__none__")]
        )
        processed = process_media_request(
            self.prompt_input.toPlainText().strip() or "preview",
            media_type="image",
            explicit_style=style_id,
            prompt_mode=self.mode_combo.currentData() or "Direct",
            installed_models=models,
            explicit_model=model_id,
        )
        if processed.compatibility_warning:
            self.compat_label.setText(f"⚠ {processed.compatibility_warning}")
            self.compat_label.setStyleSheet("color: #FBBF24; font-size: 8.5pt;")
        elif processed.selected_model:
            c = processed.selected_model
            self.compat_label.setText(
                f"Active: {c.display_name} ({c.style_family}) · {c.default_sampler}/{c.default_scheduler} · Negatives: {'Yes' if c.supports_negative_prompt else 'Ignored'}"
            )
            self.compat_label.setStyleSheet("color: #9CA3AF; font-size: 8.5pt;")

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

    def _send_to_video(self):
        if self._current_image_path and os.path.exists(self._current_image_path):
            self.send_to_video_requested.emit(self._current_image_path)

    def _open_file(self):
        if self._current_image_path and os.path.exists(self._current_image_path):
            os.startfile(self._current_image_path)

    def _open_folder(self):
        if self._current_image_path and os.path.exists(self._current_image_path):
            subprocess.Popen(["explorer", "/select,", os.path.normpath(self._current_image_path)])

    def start_generation(self):
        if self._worker and self._worker.isRunning():
            return

        prompt = self.prompt_input.toPlainText().strip()
        explicit_model = self.model_combo.currentData() or ""
        if explicit_model == "__none__":
            self.status_label.setText("No installed model for this pipeline.")
            return
        if not prompt:
            self.status_label.setText("Please enter an image prompt.")
            return

        width, height = ASPECT_RATIOS[self.size_combo.currentText()]
        pipeline = self.pipeline_combo.currentData()
        installed = [
            (pipeline, self.model_combo.itemData(i))
            for i in range(self.model_combo.count())
            if self.model_combo.itemData(i) not in ("", "__none__")
        ]
        refs = []
        if self.ref_path_input.text().strip():
            refs.append(
                ReferenceImageSpec(
                    path=self.ref_path_input.text().strip(),
                    purpose=self.ref_purpose_combo.currentData() or "character",
                )
            )
        processed = process_media_request(
            prompt,
            media_type="image",
            explicit_style=self.style_combo.currentData() or "photorealistic",
            prompt_mode=self.mode_combo.currentData() or "Direct",
            creative_template_id=self.template_combo.currentData() or "none",
            user_negative_prompt=self.neg_input.text().strip(),
            installed_models=installed,
            explicit_model=explicit_model,
            references=refs,
        )
        cap = processed.selected_model
        model_name = cap.model_id if cap else explicit_model
        sampler = cap.default_sampler if cap else "dpmpp_2m"
        scheduler = cap.default_scheduler if cap else "karras"

        self._last_processed = processed
        self._last_params = {
            "width": width,
            "height": height,
            "steps": self.steps_spin.value(),
            "cfg": self.cfg_spin.value(),
            "sampler": sampler,
            "scheduler": scheduler,
        }

        self.generate_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self.progress_bar.setRange(0, 0)
        self.status_label.setText(f"Preparing ({processed.applied_style.name} · {model_name})...")
        self.status_changed.emit("Generating image...")

        self._worker = ImageGenWorker(
            prompt=processed.processed_prompt,
            model_name=model_name,
            pipeline_type=pipeline,
            negative_prompt=processed.negative_prompt,
            width=width,
            height=height,
            steps=self.steps_spin.value(),
            cfg=self.cfg_spin.value(),
            seed=self.seed_spin.value(),
            sampler_name=sampler,
            scheduler=scheduler,
            reference_image_path=refs[0].path if refs else "",
            output_dir=self.dir_input.text(),
        )
        self._worker.status_updated.connect(self._on_status)
        self._worker.progress_updated.connect(self._on_progress)
        self._worker.finished.connect(self._on_finished)
        self._worker.start()

    def cancel_generation(self):
        if self._worker and self._worker.isRunning():
            self._worker.cancel()
            self.status_label.setText("Cancelling...")

    def _on_status(self, msg: str):
        self.status_label.setText(msg)
        self.status_changed.emit(msg)

    def _on_progress(self, step: int, total: int):
        if total > 0:
            self.progress_bar.setRange(0, total)
            self.progress_bar.setValue(step)

    def _on_finished(self, result: ImageGenResult):
        self.generate_btn.setEnabled(True)
        self.cancel_btn.setEnabled(False)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100 if result.success else 0)

        if self._last_processed is not None:
            p = self._last_processed
            self._gen_logger.log_generation(
                GenerationLogEntry(
                    log_id="",
                    media_type="image",
                    original_prompt=p.original_prompt,
                    processed_prompt=p.processed_prompt,
                    prompt_mode=p.prompt_mode,
                    requested_style=p.requested_style_id,
                    applied_style=p.applied_style.id,
                    creative_template=p.creative_template_id,
                    provider="comfyui",
                    model=result.model,
                    pipeline=self.pipeline_combo.currentData() or "sdxl",
                    negative_prompt=p.negative_prompt,
                    seed=result.seed,
                    parameters=self._last_params,
                    references=[r.to_dict() for r in p.references],
                    request_payload={
                        "checkpoint": result.model,
                        "prompt": p.processed_prompt,
                        "negative_prompt": p.negative_prompt,
                        "seed": result.seed,
                        **self._last_params,
                    },
                    output_paths=result.file_paths or ([result.file_path] if result.file_path else []),
                    status="completed" if result.success else "failed",
                    error=result.error,
                )
            )

        if result.success and result.file_path and os.path.exists(result.file_path):
            self._current_image_path = result.file_path
            self._last_seed = result.seed
            self._current_pixmap = QPixmap(result.file_path)
            self._update_preview_pixmap()
            self.to_video_btn.setEnabled(True)
            self.open_btn.setEnabled(True)
            self.folder_btn.setEnabled(True)
            self.reuse_seed_btn.setEnabled(True)
            self.regen_same_btn.setEnabled(True)
            self.regen_new_btn.setEnabled(True)
            self.status_label.setText(f"Saved: {os.path.basename(result.file_path)} (seed={result.seed})")
            self.status_changed.emit("Image Ready")
        else:
            self.status_label.setText(result.error or "Generation failed")
            self.status_changed.emit("Image Generation Failed")
