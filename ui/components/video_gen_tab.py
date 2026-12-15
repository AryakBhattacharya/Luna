import os
import subprocess
from PyQt6.QtCore import QSettings, QSize, Qt, QUrl, pyqtSignal
from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
from PyQt6.QtMultimediaWidgets import QVideoWidget
from PyQt6.QtWidgets import (
    QCheckBox,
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
    QSizePolicy,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from services.comfy_client import ComfyClient
from services.generation_logger import GenerationLogEntry, GenerationLogger
from services.prompt_intelligence import (
    PROMPT_MODES,
    REFERENCE_PURPOSES,
    ReferenceImageSpec,
    process_media_request,
)
from services.style_system import VIDEO_STYLES, map_image_style_to_video
from services.video_generator import (
    VIDEO_RESOLUTIONS,
    VideoGenResult,
    default_video_output_dir,
)
from services.video_studio_store import VideoStudioStore
from ui.components.audio_studio_tab import AudioStudioTab
from ui.components.render_tab import RenderTab
from ui.components.request_debug_dialog import RequestDebugDialog
from ui.components.video_studio_tabs import SceneManagerTab, VideoProjectsTab
from ui.components.voiceover_tab import VoiceoverTab
from ui.worker import VideoGenWorker


class _QuickVideoGenPane(QWidget):
    """Single-clip local video generation pane backed by ComfyUI (Wan 2.1/2.2 & LTX-Video)."""

    status_changed = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._settings = QSettings("Luna", "VideoGen")
        self._worker: VideoGenWorker | None = None
        self._client = ComfyClient()
        self._gen_logger = GenerationLogger()
        self._current_video_path: str = ""
        self._last_processed = None
        self._last_params: dict = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 12, 20, 12)
        root.setSpacing(10)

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

        self.debug_btn = QPushButton("Debug Request")
        self.debug_btn.setObjectName("secondaryBtn")
        self.debug_btn.clicked.connect(lambda: RequestDebugDialog(self, media_type="video").exec())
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

        # Form Card
        card = QFrame()
        card.setObjectName("downloadCard")
        v_layout = QVBoxLayout(card)
        v_layout.setContentsMargins(14, 12, 14, 12)
        v_layout.setSpacing(8)

        self.prompt_input = QPlainTextEdit()
        self.prompt_input.setObjectName("chatInput")
        self.prompt_input.setPlaceholderText("Describe the video motion, scene, and camera movement...")
        self.prompt_input.setMinimumHeight(145)
        self.prompt_input.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        v_layout.addWidget(self.prompt_input)

        self.neg_input = QLineEdit()
        self.neg_input.setObjectName("urlInput")
        self.neg_input.setPlaceholderText("Negative prompt (optional, merged with style negatives)")
        v_layout.addWidget(self.neg_input)

        # Style & Prompt Mode row
        style_row = QHBoxLayout()
        style_row.setSpacing(10)
        style_row.addWidget(QLabel("Style:"))
        self.style_combo = QComboBox()
        for sid, preset in VIDEO_STYLES.items():
            self.style_combo.addItem(preset.name, sid)
            idx = self.style_combo.count() - 1
            self.style_combo.setItemData(idx, preset.description, Qt.ItemDataRole.ToolTipRole)
        style_row.addWidget(self.style_combo, 1)

        style_row.addWidget(QLabel("Prompt Mode:"))
        self.mode_combo = QComboBox()
        for m in PROMPT_MODES:
            self.mode_combo.addItem(m, m)
        style_row.addWidget(self.mode_combo)
        v_layout.addLayout(style_row)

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

        self.ref_purpose_combo = QComboBox()
        for p in REFERENCE_PURPOSES:
            self.ref_purpose_combo.addItem(p.title(), p)
        img_row.addWidget(self.ref_purpose_combo)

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
        self.model_combo.setMinimumWidth(90)
        row1.addWidget(self.model_combo, 1)

        row1.addWidget(QLabel("Resolution:"))
        self.res_combo = QComboBox()
        for label in VIDEO_RESOLUTIONS:
            self.res_combo.addItem(label)
        row1.addWidget(self.res_combo)
        v_layout.addLayout(row1)

        # Row 2: Frames, FPS, Steps, CFG, Seed, Upscale, Generate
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

        self.upscale_chk = QCheckBox("Upscale 720p")
        self.upscale_chk.setChecked(True)
        self.upscale_chk.setToolTip("Generate at 480p and upscale to 720p before saving")
        row2.addWidget(self.upscale_chk)

        row2.addStretch()

        self.generate_btn = QPushButton("Generate Video")
        self.generate_btn.setObjectName("sendBtn")
        self.generate_btn.setMinimumWidth(90)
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

        # Video Preview Player + Action Buttons
        preview_card = QFrame()
        preview_card.setObjectName("downloadCard")
        pv_layout = QVBoxLayout(preview_card)
        pv_layout.setContentsMargins(12, 12, 12, 12)
        pv_layout.setSpacing(10)

        self.video_widget = QVideoWidget()
        self.video_widget.setMinimumHeight(120)
        self.video_widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.video_widget.setStyleSheet("background-color: #111827; border: 1px solid #374151; border-radius: 8px;")
        pv_layout.addWidget(self.video_widget, 1)

        self.audio_output = QAudioOutput(self)
        self.media_player = QMediaPlayer(self)
        self.media_player.setAudioOutput(self.audio_output)
        self.media_player.setVideoOutput(self.video_widget)
        self.media_player.setLoops(QMediaPlayer.Loops.Infinite)
        self.media_player.playbackStateChanged.connect(self._on_playback_state_changed)

        actions_row = QHBoxLayout()
        actions_row.setSpacing(10)
        actions_row.addStretch()

        self.play_btn = QPushButton("Play")
        self.play_btn.setObjectName("secondaryBtn")
        self.play_btn.setEnabled(False)
        self.play_btn.clicked.connect(self._toggle_playback)
        actions_row.addWidget(self.play_btn)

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

    def set_start_image(self, path: str, style_id: str = ""):
        self.ref_image_input.setText(path)
        if style_id:
            mapped = map_image_style_to_video(style_id)
            idx = self.style_combo.findData(mapped)
            if idx >= 0:
                self.style_combo.setCurrentIndex(idx)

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

    def _toggle_playback(self):
        if self.media_player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.media_player.pause()
        else:
            self.media_player.play()

    def _on_playback_state_changed(self, state):
        if state == QMediaPlayer.PlaybackState.PlayingState:
            self.play_btn.setText("Pause")
        else:
            self.play_btn.setText("Play")

    def _open_file(self):
        if self._current_video_path and os.path.exists(self._current_video_path):
            os.startfile(self._current_video_path)

    def _open_folder(self):
        if self._current_video_path and os.path.exists(self._current_video_path):
            subprocess.Popen(["explorer", "/select,", os.path.normpath(self._current_video_path)])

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
        refs = []
        ref_path = self.ref_image_input.text().strip()
        if ref_path:
            refs.append(
                ReferenceImageSpec(
                    path=ref_path,
                    purpose=self.ref_purpose_combo.currentData() or "character",
                )
            )
        processed = process_media_request(
            prompt,
            media_type="video",
            explicit_style=self.style_combo.currentData() or "Cinematic 3D Animation",
            prompt_mode=self.mode_combo.currentData() or "Direct",
            user_negative_prompt=self.neg_input.text().strip(),
            installed_models=[(pipeline, model_name)] if model_name else [],
            explicit_model=model_name,
            references=refs,
        )
        self._last_processed = processed
        self._last_params = {
            "width": width,
            "height": height,
            "length": self.frames_spin.value(),
            "fps": self.fps_spin.value(),
            "steps": self.steps_spin.value(),
            "cfg": self.cfg_spin.value(),
            "upscale_720p": self.upscale_chk.isChecked(),
        }

        self.media_player.stop()
        self.generate_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self.progress_bar.setRange(0, 0)
        self.status_label.setText(f"Preparing video ({processed.applied_style.name})...")
        self.status_changed.emit("Generating video...")

        self._worker = VideoGenWorker(
            prompt=processed.processed_prompt,
            model_name=model_name,
            pipeline_type=pipeline,
            negative_prompt=processed.negative_prompt,
            start_image_path=ref_path,
            width=width,
            height=height,
            length=self.frames_spin.value(),
            fps=self.fps_spin.value(),
            steps=self.steps_spin.value(),
            cfg=self.cfg_spin.value(),
            seed=self.seed_spin.value(),
            output_dir=self.dir_input.text(),
            upscale_720p=self.upscale_chk.isChecked(),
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

    def _on_finished(self, result: VideoGenResult):
        self.generate_btn.setEnabled(True)
        self.cancel_btn.setEnabled(False)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100 if result.success else 0)

        if self._last_processed is not None:
            p = self._last_processed
            self._gen_logger.log_generation(
                GenerationLogEntry(
                    log_id="",
                    media_type="video",
                    original_prompt=p.original_prompt,
                    processed_prompt=p.processed_prompt,
                    prompt_mode=p.prompt_mode,
                    requested_style=p.requested_style_id,
                    applied_style=p.applied_style.id,
                    provider="comfyui",
                    model=result.model,
                    pipeline=self.pipeline_combo.currentData() or "wan",
                    negative_prompt=p.negative_prompt,
                    seed=result.seed,
                    parameters=self._last_params,
                    references=[r.to_dict() for r in p.references],
                    request_payload={
                        "model": result.model,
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
            self._current_video_path = result.file_path
            self.media_player.setSource(QUrl.fromLocalFile(result.file_path))
            self.media_player.play()
            self.play_btn.setEnabled(True)
            self.open_btn.setEnabled(True)
            self.folder_btn.setEnabled(True)
            self.status_label.setText(f"Saved: {os.path.basename(result.file_path)}")
            self.status_changed.emit("Video Ready")
        else:
            self.status_label.setText(result.error or "Video generation failed")
            self.status_changed.emit("Video Generation Failed")


class VideoGenTab(QWidget):
    """Luna Video Studio container: Generate, Projects, and Scenes."""

    status_changed = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.store = VideoStudioStore()

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.tabs = QTabWidget()
        self.tabs.setStyleSheet(
            "QTabWidget::pane { border: none; }"
            "QTabBar::tab { background: #111421; color: #9CA3AF; padding: 8px 18px; border-bottom: 2px solid transparent; font-weight: 600; }"
            "QTabBar::tab:selected { color: #F9FAFB; border-bottom: 2px solid #A78BFA; background: #171B2B; }"
            "QTabBar::tab:hover { color: #E5E7EB; }"
        )

        self.generate_pane = _QuickVideoGenPane(self)
        self.projects_tab = VideoProjectsTab(self.store, self)
        self.scenes_tab = SceneManagerTab(self.store, self)
        self.voiceover_tab = VoiceoverTab(self.store, self)
        self.audio_studio_tab = AudioStudioTab(self.store, self)
        self.render_tab = RenderTab(self.store, self)

        def _wrap_scroll(w: QWidget) -> QScrollArea:
            sa = QScrollArea()
            sa.setWidgetResizable(True)
            sa.setFrameShape(QFrame.Shape.NoFrame)
            sa.setWidget(w)
            return sa

        self.tabs.addTab(_wrap_scroll(self.generate_pane), "Generate")
        self.tabs.addTab(_wrap_scroll(self.projects_tab), "Projects")
        self.tabs.addTab(_wrap_scroll(self.scenes_tab), "Scenes")
        self.tabs.addTab(_wrap_scroll(self.voiceover_tab), "Voiceover")
        self.tabs.addTab(_wrap_scroll(self.audio_studio_tab), "Audio Studio")
        self.tabs.addTab(_wrap_scroll(self.render_tab), "Render")

        self.generate_pane.status_changed.connect(self.status_changed.emit)
        self.projects_tab.status_changed.connect(self.status_changed.emit)
        self.scenes_tab.status_changed.connect(self.status_changed.emit)
        self.voiceover_tab.status_changed.connect(self.status_changed.emit)
        self.audio_studio_tab.status_changed.connect(self.status_changed.emit)
        self.render_tab.status_changed.connect(self.status_changed.emit)

        self.projects_tab.project_opened.connect(self._open_project_in_scenes)
        self.scenes_tab.projects_changed.connect(self._sync_project_views)
        self.scenes_tab.one_click_completed.connect(self._on_one_click_completed)
        self.voiceover_tab.scenes_updated.connect(self._sync_scene_views)
        self.audio_studio_tab.projects_changed.connect(self._sync_project_views)

        root.addWidget(self.tabs)

    def minimumSizeHint(self) -> QSize:
        return QSize(320, 320)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.scenes_tab.update_responsive_layout(self.width())

    @property
    def prompt_input(self):
        return self.generate_pane.prompt_input

    def set_start_image(self, path: str, style_id: str = ""):
        self.generate_pane.set_start_image(path, style_id=style_id)
        self.tabs.setCurrentIndex(0)

    def refresh_models(self):
        self.generate_pane.refresh_models()

    def _open_project_in_scenes(self, project_id: str):
        self.scenes_tab.refresh_project_list(select_project_id=project_id)
        self.voiceover_tab.refresh_projects(select_project_id=project_id)
        self.audio_studio_tab.refresh_projects(select_project_id=project_id)
        self.render_tab.refresh_projects(select_project_id=project_id)
        self.tabs.setCurrentIndex(2)

    def _sync_project_views(self):
        self.projects_tab.refresh_projects()
        self.voiceover_tab.refresh_projects()
        self.audio_studio_tab.refresh_projects()
        self.render_tab.refresh_projects()

    def _sync_scene_views(self):
        self.scenes_tab.refresh_project_list()
        self.projects_tab.refresh_projects()
        self.audio_studio_tab.refresh_projects()
        self.render_tab.refresh_projects()

    def _on_one_click_completed(self, project_id: str, _output_path: str):
        self._sync_project_views()
        self.render_tab.refresh_projects(select_project_id=project_id)
        self.tabs.setCurrentIndex(5)
