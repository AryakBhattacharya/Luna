import os
import subprocess
from PyQt6.QtCore import Qt, QUrl, pyqtSignal
from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
from PyQt6.QtMultimediaWidgets import QVideoWidget
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from services.comfy_client import ComfyClient
from services.prompt_builder import (
    CAMERA_MOVEMENTS,
    DEFAULT_HISTORICAL_NEGATIVE,
    VISUAL_STYLE_PRESETS,
    CharacterDef,
    PromptBuilder,
    VisualBible,
)
from services.script_to_video import ScriptToVideoConfig, ScriptToVideoResult
from services.timeline_engine import apply_timeline_plan
from services.video_generator import VIDEO_RESOLUTIONS
from services.video_studio_store import VideoProject, VideoScene, VideoStudioStore
from services.voiceover_service import KOKORO_VOICES
from ui.worker import SceneBatchGenWorker, ScriptToVideoWorker


class _TimelineListWidget(QListWidget):
    """Horizontal drag-and-drop scene timeline."""

    reordered = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFlow(QListWidget.Flow.LeftToRight)
        self.setWrapping(False)
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFixedHeight(96)
        self.setSpacing(8)
        self.setStyleSheet(
            "QListWidget { background-color: #0D101B; border: 1px solid #30344A; border-radius: 10px; padding: 6px; }"
            "QListWidget::item { background-color: #171B2B; border: 1px solid #30344A; border-radius: 8px; padding: 8px 12px; color: #E5E7EB; }"
            "QListWidget::item:selected { background-color: #262142; border: 1px solid #A78BFA; color: #FFFFFF; }"
        )

    def dropEvent(self, event):
        super().dropEvent(event)
        self.reordered.emit()


class _VisualBibleDialog(QDialog):
    """Edit project-level Visual Bible, Global Negative Prompt, and Recurring Characters."""

    def __init__(self, store: VideoStudioStore, project: VideoProject, parent=None):
        super().__init__(parent)
        self.store = store
        self.project = project
        self.vb = VisualBible.from_dict(project.visual_bible)
        self.setWindowTitle(f"Visual Bible — {project.name}")
        self.resize(680, 600)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(8)

        self.preset_combo = QComboBox()
        self.preset_combo.addItems(list(VISUAL_STYLE_PRESETS.keys()))
        self.preset_combo.setCurrentText(project.visual_style_preset or "Cinematic 3D Animation")
        r0 = QHBoxLayout()
        r0.addWidget(QLabel("Style Preset:"))
        r0.addWidget(self.preset_combo, 1)
        root.addLayout(r0)

        self.art_input = self._add_field(root, "Art Direction:", self.vb.art_direction, "e.g., Rich 3D storybook medieval London, stylized proportions")
        self.period_input = self._add_field(root, "Historical Period:", self.vb.historical_period, "e.g., 1014 AD Anglo-Saxon / Viking London")
        self.env_input = self._add_field(root, "Environment:", self.env_default(), "e.g., Wooden & stone London Bridge over muddy River Thames, thatched roofs")
        self.palette_input = self._add_field(root, "Color Palette:", self.vb.color_palette, "e.g., Warm amber torchlight, slate river blue, weathered oak")
        self.light_input = self._add_field(root, "Lighting Style:", self.vb.lighting_style, "e.g., Volumetric golden rim light, misty river atmosphere")
        self.neg_input = self._add_field(root, "Global Negative:", project.global_negative_prompt or DEFAULT_HISTORICAL_NEGATIVE, "Terms excluded from all scenes")

        ref_row = QHBoxLayout()
        ref_row.addWidget(QLabel("Default Ref Image:"))
        self.ref_input = QLineEdit(self.vb.default_reference_image)
        self.ref_input.setObjectName("urlInput")
        self.ref_input.setReadOnly(True)
        ref_row.addWidget(self.ref_input, 1)
        ref_btn = QPushButton("Browse")
        ref_btn.setObjectName("secondaryBtn")
        ref_btn.clicked.connect(self._pick_ref)
        ref_row.addWidget(ref_btn)
        clr_btn = QPushButton("Clear")
        clr_btn.setObjectName("secondaryBtn")
        clr_btn.clicked.connect(lambda: self.ref_input.clear())
        ref_row.addWidget(clr_btn)
        root.addLayout(ref_row)

        ch_hdr = QHBoxLayout()
        ch_hdr.addWidget(QLabel("Recurring Characters (auto-matched in scene prompts):"))
        ch_hdr.addStretch()
        add_ch = QPushButton("+ Add Character")
        add_ch.setObjectName("secondaryBtn")
        add_ch.clicked.connect(self._add_character)
        ch_hdr.addWidget(add_ch)
        del_ch = QPushButton("Remove")
        del_ch.setObjectName("secondaryBtn")
        del_ch.clicked.connect(self._remove_character)
        ch_hdr.addWidget(del_ch)
        root.addLayout(ch_hdr)

        self.char_list = QListWidget()
        self.char_list.setFixedHeight(130)
        self._refresh_chars()
        root.addWidget(self.char_list)

        btns = QHBoxLayout()
        btns.addStretch()
        cancel = QPushButton("Cancel")
        cancel.setObjectName("secondaryBtn")
        cancel.clicked.connect(self.reject)
        btns.addWidget(cancel)
        save = QPushButton("Save Visual Bible")
        save.setObjectName("sendBtn")
        save.clicked.connect(self._save)
        btns.addWidget(save)
        root.addLayout(btns)

    def env_default(self):
        return self.vb.environment_desc

    def _add_field(self, parent_layout, label: str, val: str, placeholder: str) -> QLineEdit:
        row = QHBoxLayout()
        lbl = QLabel(label)
        lbl.setMinimumWidth(120)
        row.addWidget(lbl)
        edit = QLineEdit(val)
        edit.setObjectName("urlInput")
        edit.setPlaceholderText(placeholder)
        row.addWidget(edit, 1)
        parent_layout.addLayout(row)
        return edit

    def _pick_ref(self):
        p, _ = QFileDialog.getOpenFileName(self, "Select Project Reference Image", "", "Images (*.png *.jpg *.jpeg *.webp)")
        if p:
            self.ref_input.setText(p)

    def _refresh_chars(self):
        self.char_list.clear()
        for c in self.vb.characters:
            ref = f" [Ref: {os.path.basename(c.reference_image_path)}]" if c.reference_image_path else ""
            self.char_list.addItem(f"{c.name} — {c.appearance} | {c.costume}{ref}")

    def _add_character(self):
        name, ok = QInputDialog.getText(self, "Character Name", "Character name (e.g., Viking Leader):")
        if not ok or not name.strip():
            return
        app, ok2 = QInputDialog.getText(self, "Appearance", f"Appearance for {name.strip()}:")
        if not ok2:
            return
        costume, _ = QInputDialog.getText(self, "Costume", f"Period costume for {name.strip()}:")
        ref, _ = QFileDialog.getOpenFileName(self, f"Optional Reference Image for {name.strip()}", "", "Images (*.png *.jpg *.jpeg *.webp)")
        self.vb.characters.append(CharacterDef(name=name.strip(), appearance=app.strip(), costume=costume.strip(), reference_image_path=ref or ""))
        self._refresh_chars()

    def _remove_character(self):
        row = self.char_list.currentRow()
        if 0 <= row < len(self.vb.characters):
            self.vb.characters.pop(row)
            self._refresh_chars()

    def _save(self):
        self.vb.art_direction = self.art_input.text().strip()
        self.vb.historical_period = self.period_input.text().strip()
        self.vb.environment_desc = self.env_input.text().strip()
        self.vb.color_palette = self.palette_input.text().strip()
        self.vb.lighting_style = self.light_input.text().strip()
        self.vb.default_reference_image = self.ref_input.text().strip()
        self.store.update_project(
            self.project.id,
            visual_style_preset=self.preset_combo.currentText(),
            global_negative_prompt=self.neg_input.text().strip(),
            visual_bible=self.vb.to_dict(),
        )
        self.accept()


class _PromptPreviewDialog(QDialog):
    """Inspectable final prompt preview for a scene."""

    def __init__(self, project: VideoProject, scene: VideoScene, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Final Prompt Preview — Scene {scene.scene_number}")
        self.resize(620, 440)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(8)

        pos = PromptBuilder.build_scene_prompt(project, scene)
        neg = PromptBuilder.build_negative_prompt(project, scene)
        ref = PromptBuilder.resolve_reference_image(project, scene)
        _ok, note = PromptBuilder.negative_support_note(scene.pipeline_type)

        layout.addWidget(QLabel("Assembled Positive Prompt:"))
        pos_box = QPlainTextEdit(pos)
        pos_box.setReadOnly(True)
        layout.addWidget(pos_box, 1)

        layout.addWidget(QLabel(f"Assembled Negative Prompt ({note}):"))
        neg_box = QPlainTextEdit(neg)
        neg_box.setReadOnly(True)
        neg_box.setFixedHeight(80)
        layout.addWidget(neg_box)

        ref_lbl = QLabel(f"Resolved Reference Image (I2V): {ref or '(None — Text-to-Video)'}")
        ref_lbl.setStyleSheet("color: #9CA3AF; font-size: 9pt;")
        ref_lbl.setWordWrap(True)
        layout.addWidget(ref_lbl)

        close_btn = QPushButton("Close")
        close_btn.setObjectName("secondaryBtn")
        close_btn.clicked.connect(self.accept)
        layout.addWidget(close_btn, alignment=Qt.AlignmentFlag.AlignRight)


class ScriptToVideoDialog(QDialog):
    """One-Click 30-second Script -> Full Video wizard."""

    def __init__(self, store: VideoStudioStore, parent=None):
        super().__init__(parent)
        self.store = store
        self._client = ComfyClient()
        self.setWindowTitle("One-Click Script to Video")
        self.resize(620, 520)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(10)

        hdr = QLabel("One-Click Script to Video")
        hdr.setStyleSheet("font-size: 13pt; font-weight: 700; color: #F9FAFB;")
        root.addWidget(hdr)

        row1 = QHBoxLayout()
        row1.addWidget(QLabel("Project:"))
        self.name_input = QLineEdit("My AI Video")
        self.name_input.setObjectName("urlInput")
        row1.addWidget(self.name_input, 1)

        row1.addWidget(QLabel("Target:"))
        self.target_dur_spin = QDoubleSpinBox()
        self.target_dur_spin.setRange(5.0, 300.0)
        self.target_dur_spin.setValue(30.0)
        self.target_dur_spin.setSuffix("s")
        row1.addWidget(self.target_dur_spin)

        row1.addWidget(QLabel("Aspect:"))
        self.aspect_combo = QComboBox()
        self.aspect_combo.addItems(["16:9", "9:16", "1:1"])
        row1.addWidget(self.aspect_combo)
        root.addLayout(row1)

        self.script_input = QPlainTextEdit()
        self.script_input.setObjectName("chatInput")
        self.script_input.setPlaceholderText("Paste your 30-second script here (one scene per line or paragraph)...")
        root.addWidget(self.script_input, 1)

        style_row = QHBoxLayout()
        style_row.addWidget(QLabel("Style Preset:"))
        self.preset_combo = QComboBox()
        self.preset_combo.addItems(list(VISUAL_STYLE_PRESETS.keys()))
        style_row.addWidget(self.preset_combo)

        self.style_input = QLineEdit("")
        self.style_input.setObjectName("urlInput")
        self.style_input.setPlaceholderText("Extra style notes (optional)")
        style_row.addWidget(self.style_input, 1)
        root.addLayout(style_row)

        self.neg_input = QLineEdit(DEFAULT_HISTORICAL_NEGATIVE)
        self.neg_input.setObjectName("urlInput")
        self.neg_input.setPlaceholderText("Global negative prompt")
        root.addWidget(self.neg_input)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("Video Model:"))
        self.pipeline_combo = QComboBox()
        self.pipeline_combo.addItem("Wan 2.1 / 2.2", "wan")
        self.pipeline_combo.addItem("LTX-Video", "ltx")
        self.pipeline_combo.currentIndexChanged.connect(self._refresh_models)
        row2.addWidget(self.pipeline_combo)

        self.model_combo = QComboBox()
        row2.addWidget(self.model_combo, 1)
        root.addLayout(row2)

        row3 = QHBoxLayout()
        row3.addWidget(QLabel("Voiceover:"))
        self.tts_combo = QComboBox()
        self.tts_combo.addItem("Kokoro ONNX (CPU)", "kokoro")
        self.tts_combo.addItem("Coqui XTTS-v2 (Clone)", "xtts_v2")
        self.tts_combo.addItem("Edge TTS", "edge_tts")
        self.tts_combo.currentIndexChanged.connect(self._refresh_voices)
        row3.addWidget(self.tts_combo)

        self.voice_combo = QComboBox()
        row3.addWidget(self.voice_combo, 1)
        root.addLayout(row3)

        bgm_row = QHBoxLayout()
        bgm_row.addWidget(QLabel("BGM (optional):"))
        self.bgm_input = QLineEdit()
        self.bgm_input.setObjectName("urlInput")
        self.bgm_input.setReadOnly(True)
        bgm_row.addWidget(self.bgm_input, 1)
        bgm_btn = QPushButton("Browse")
        bgm_btn.setObjectName("secondaryBtn")
        bgm_btn.clicked.connect(self._pick_bgm)
        bgm_row.addWidget(bgm_btn)
        root.addLayout(bgm_row)

        opts = QHBoxLayout()
        self.llm_chk = QCheckBox("Enhance prompts & Visual Bible with LLM")
        self.subs_chk = QCheckBox("Burn Subtitles")
        self.subs_chk.setChecked(True)
        self.upscale_chk = QCheckBox("Upscale 720p")
        self.upscale_chk.setChecked(True)
        self.prepare_only_chk = QCheckBox("Prepare Project Only (Review Before Generating)")
        self.prepare_only_chk.setChecked(True)
        opts.addWidget(self.llm_chk)
        opts.addWidget(self.subs_chk)
        opts.addWidget(self.upscale_chk)
        opts.addWidget(self.prepare_only_chk)
        opts.addStretch()
        root.addLayout(opts)

        btns = QHBoxLayout()
        btns.addStretch()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.setObjectName("secondaryBtn")
        cancel_btn.clicked.connect(self.reject)
        btns.addWidget(cancel_btn)

        go_btn = QPushButton("Create & Produce Video")
        go_btn.setObjectName("sendBtn")
        go_btn.clicked.connect(self.accept)
        btns.addWidget(go_btn)
        root.addLayout(btns)

        self._refresh_models()
        self._refresh_voices()

    def _refresh_models(self):
        p = self.pipeline_combo.currentData()
        self.model_combo.clear()
        models = (
            self._client.list_models("checkpoints")
            if p == "ltx"
            else self._client.list_models("diffusion_models") + self._client.list_models("unet")
        )
        for m in models:
            self.model_combo.addItem(m, m)

    def _refresh_voices(self):
        eng = self.tts_combo.currentData()
        self.voice_combo.clear()
        if eng == "kokoro":
            for vid, label, _l, _g in KOKORO_VOICES:
                self.voice_combo.addItem(label, {"voice_id": vid, "sample_path": ""})
        for prof in self.store.list_voice_profiles(engine=eng):
            if eng == "kokoro" and any(v[0] == prof.voice_id for v in KOKORO_VOICES):
                continue
            self.voice_combo.addItem(prof.name, {"voice_id": prof.voice_id, "sample_path": prof.sample_path})

    def _pick_bgm(self):
        path, _ = QFileDialog.getOpenFileName(self, "Select Background Music", "", "Audio (*.mp3 *.wav *.ogg *.flac)")
        if path:
            self.bgm_input.setText(path)

    def build_config(self) -> ScriptToVideoConfig:
        vdata = self.voice_combo.currentData() or {}
        return ScriptToVideoConfig(
            project_name=self.name_input.text().strip() or "Auto Video",
            script_text=self.script_input.toPlainText().strip(),
            target_duration=self.target_dur_spin.value(),
            aspect_ratio=self.aspect_combo.currentText(),
            visual_style_preset=self.preset_combo.currentText(),
            visual_style=self.style_input.text().strip(),
            global_negative_prompt=self.neg_input.text().strip(),
            pipeline_type=self.pipeline_combo.currentData(),
            model_name=self.model_combo.currentData() or "",
            tts_engine=self.tts_combo.currentData(),
            voice_id=vdata.get("voice_id", ""),
            sample_path=vdata.get("sample_path", ""),
            bgm_path=self.bgm_input.text().strip(),
            burn_subtitles=self.subs_chk.isChecked(),
            upscale_720p=self.upscale_chk.isChecked(),
            use_llm_breakdown=self.llm_chk.isChecked(),
            prepare_only=self.prepare_only_chk.isChecked(),
        )


class VideoProjectsTab(QWidget):
    """Manage persistent Video Studio projects."""

    project_opened = pyqtSignal(str)
    status_changed = pyqtSignal(str)

    def __init__(self, store: VideoStudioStore, parent=None):
        super().__init__(parent)
        self.store = store
        self._client = ComfyClient()

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(12)

        # Header + New Project Form
        hdr_row = QHBoxLayout()
        title = QLabel("Video Projects")
        title.setStyleSheet("font-size: 14pt; font-weight: 700; color: #F9FAFB;")
        hdr_row.addWidget(title)
        hdr_row.addStretch()

        refresh_btn = QPushButton("Refresh")
        refresh_btn.setObjectName("secondaryBtn")
        refresh_btn.clicked.connect(self.refresh_projects)
        hdr_row.addWidget(refresh_btn)
        root.addLayout(hdr_row)

        create_card = QFrame()
        create_card.setObjectName("downloadCard")
        c_layout = QVBoxLayout(create_card)
        c_layout.setContentsMargins(12, 12, 12, 12)
        c_layout.setSpacing(8)

        row1 = QHBoxLayout()
        row1.setSpacing(8)
        self.new_name_input = QLineEdit()
        self.new_name_input.setObjectName("urlInput")
        self.new_name_input.setPlaceholderText("New project name (e.g. Cyberpunk Rain Teaser)...")
        row1.addWidget(self.new_name_input, 1)

        self.aspect_combo = QComboBox()
        self.aspect_combo.addItems(["16:9", "9:16", "1:1"])
        row1.addWidget(QLabel("Aspect:"))
        row1.addWidget(self.aspect_combo)

        self.target_dur_spin = QDoubleSpinBox()
        self.target_dur_spin.setRange(5.0, 600.0)
        self.target_dur_spin.setValue(30.0)
        self.target_dur_spin.setSuffix("s")
        row1.addWidget(QLabel("Target:"))
        row1.addWidget(self.target_dur_spin)

        create_btn = QPushButton("+ Create Project")
        create_btn.setObjectName("sendBtn")
        create_btn.clicked.connect(self._create_project)
        row1.addWidget(create_btn)
        c_layout.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(8)
        self.preset_combo = QComboBox()
        self.preset_combo.addItems(list(VISUAL_STYLE_PRESETS.keys()))
        row2.addWidget(QLabel("Style:"))
        row2.addWidget(self.preset_combo)

        self.style_input = QLineEdit()
        self.style_input.setObjectName("urlInput")
        self.style_input.setPlaceholderText("Extra style notes (optional)")
        row2.addWidget(self.style_input, 1)

        self.pipeline_combo = QComboBox()
        self.pipeline_combo.addItem("Wan 2.1 / 2.2", "wan")
        self.pipeline_combo.addItem("LTX-Video", "ltx")
        self.pipeline_combo.currentIndexChanged.connect(self._refresh_default_models)
        row2.addWidget(self.pipeline_combo)

        self.model_combo = QComboBox()
        self.model_combo.setMinimumWidth(190)
        row2.addWidget(self.model_combo)
        c_layout.addLayout(row2)

        row3 = QHBoxLayout()
        row3.setSpacing(8)
        self.neg_input = QLineEdit(DEFAULT_HISTORICAL_NEGATIVE)
        self.neg_input.setObjectName("urlInput")
        self.neg_input.setPlaceholderText("Global negative prompt inherited by all scenes")
        row3.addWidget(QLabel("Global Negative:"))
        row3.addWidget(self.neg_input, 1)
        c_layout.addLayout(row3)

        root.addWidget(create_card)

        # Saved projects scroll list
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.list_container = QWidget()
        self.list_layout = QVBoxLayout(self.list_container)
        self.list_layout.setContentsMargins(0, 0, 0, 0)
        self.list_layout.setSpacing(8)
        self.list_layout.addStretch()
        scroll.setWidget(self.list_container)
        root.addWidget(scroll, 1)

        self._refresh_default_models()
        self.refresh_projects()

    def _refresh_default_models(self):
        pipeline = self.pipeline_combo.currentData()
        self.model_combo.clear()
        models = (
            self._client.list_models("checkpoints")
            if pipeline == "ltx"
            else self._client.list_models("diffusion_models") + self._client.list_models("unet")
        )
        for m in models:
            self.model_combo.addItem(m, m)
        if not models:
            self.model_combo.addItem("(None found)", "")

    def _create_project(self):
        name = self.new_name_input.text().strip()
        if not name:
            self.status_changed.emit("Enter a project name first.")
            return
        proj = self.store.create_project(
            name=name,
            aspect_ratio=self.aspect_combo.currentText(),
            target_duration=self.target_dur_spin.value(),
            visual_style=self.style_input.text().strip(),
            visual_style_preset=self.preset_combo.currentText(),
            global_negative_prompt=self.neg_input.text().strip(),
            default_pipeline=self.pipeline_combo.currentData(),
            default_model=self.model_combo.currentData() or "",
        )
        self.new_name_input.clear()
        self.refresh_projects()
        self.status_changed.emit(f"Created project: {proj.name}")
        self.project_opened.emit(proj.id)

    def refresh_projects(self):
        while self.list_layout.count() > 1:
            item = self.list_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        projects = self.store.list_projects()
        if not projects:
            empty = QLabel("No saved projects yet. Create one above to start organizing scenes.")
            empty.setStyleSheet("color: #6B7280; padding: 20px;")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.list_layout.insertWidget(0, empty)
            return

        for proj in projects:
            scenes = self.store.list_scenes(proj.id)
            total_dur = sum(s.duration for s in scenes)
            completed = sum(1 for s in scenes if s.status == "completed")

            card = QFrame()
            card.setObjectName("downloadCard")
            row = QHBoxLayout(card)
            row.setContentsMargins(12, 10, 12, 10)
            row.setSpacing(10)

            info = QVBoxLayout()
            info.setSpacing(3)
            name_lbl = QLabel(proj.name)
            name_lbl.setStyleSheet("font-size: 11pt; font-weight: 700; color: #F9FAFB;")
            info.addWidget(name_lbl)

            meta = QLabel(
                f"{len(scenes)} scenes ({completed} ready)  |  {total_dur:.1f}s / {proj.target_duration:.0f}s  |  "
                f"{proj.aspect_ratio}  |  Updated {proj.updated_at}"
            )
            meta.setStyleSheet("color: #9CA3AF; font-size: 8.5pt;")
            info.addWidget(meta)
            row.addLayout(info, 1)

            open_btn = QPushButton("Open Scenes")
            open_btn.setObjectName("sendBtn")
            open_btn.clicked.connect(lambda _, pid=proj.id: self.project_opened.emit(pid))
            row.addWidget(open_btn)

            vb_btn = QPushButton("Visual Bible")
            vb_btn.setObjectName("secondaryBtn")
            vb_btn.clicked.connect(lambda _, p=proj: self._edit_visual_bible(p))
            row.addWidget(vb_btn)

            folder_btn = QPushButton("Folder")
            folder_btn.setObjectName("secondaryBtn")
            folder_btn.clicked.connect(lambda _, d=proj.project_dir: os.startfile(d) if os.path.exists(d) else None)
            row.addWidget(folder_btn)

            dup_btn = QPushButton("Duplicate")
            dup_btn.setObjectName("secondaryBtn")
            dup_btn.clicked.connect(lambda _, pid=proj.id: self._duplicate_project(pid))
            row.addWidget(dup_btn)

            ren_btn = QPushButton("Rename")
            ren_btn.setObjectName("secondaryBtn")
            ren_btn.clicked.connect(lambda _, pid=proj.id, cur=proj.name: self._rename_project(pid, cur))
            row.addWidget(ren_btn)

            del_btn = QPushButton("Delete")
            del_btn.setObjectName("secondaryBtn")
            del_btn.clicked.connect(lambda _, pid=proj.id, nm=proj.name: self._delete_project(pid, nm))
            row.addWidget(del_btn)

            self.list_layout.insertWidget(self.list_layout.count() - 1, card)

    def _duplicate_project(self, pid: str):
        self.store.duplicate_project(pid)
        self.refresh_projects()

    def _edit_visual_bible(self, proj: VideoProject):
        dlg = _VisualBibleDialog(self.store, proj, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.refresh_projects()
            self.status_changed.emit(f"Updated Visual Bible for {proj.name}")

    def _rename_project(self, pid: str, current_name: str):
        new_name, ok = QInputDialog.getText(self, "Rename Project", "Project name:", text=current_name)
        if ok and new_name.strip():
            self.store.rename_project(pid, new_name.strip())
            self.refresh_projects()

    def _delete_project(self, pid: str, name: str):
        reply = QMessageBox.question(
            self,
            "Delete Project",
            f"Delete project '{name}' from Luna? (Files on disk will be removed too.)",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.store.delete_project(pid, delete_files=True)
            self.refresh_projects()


class SceneManagerTab(QWidget):
    """Scene Manager, horizontal drag-and-drop timeline, and sequential batch generator."""

    status_changed = pyqtSignal(str)
    projects_changed = pyqtSignal()
    one_click_completed = pyqtSignal(str, str)

    def __init__(self, store: VideoStudioStore, parent=None):
        super().__init__(parent)
        self.store = store
        self._client = ComfyClient()
        self._current_project_id: str | None = None
        self._current_scene_id: str | None = None
        self._worker: SceneBatchGenWorker | None = None
        self._loading_scene = False

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 10, 16, 10)
        root.setSpacing(10)

        # Top Bar: 2 compact rows so narrow windows never overflow
        top_bar = QHBoxLayout()
        top_bar.setSpacing(8)

        top_bar.addWidget(QLabel("Project:"))
        self.project_combo = QComboBox()
        self.project_combo.setMinimumWidth(140)
        self.project_combo.currentIndexChanged.connect(self._on_project_combo_changed)
        top_bar.addWidget(self.project_combo, 1)

        self.duration_lbl = QLabel("0 scenes | 0.0s")
        self.duration_lbl.setStyleSheet("color: #9CA3AF; font-size: 9pt;")
        top_bar.addWidget(self.duration_lbl)

        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Auto Timing", "automatic")
        self.mode_combo.addItem("Narration-First", "narration_first")
        self.mode_combo.addItem("Visual-First", "visual_first")
        self.mode_combo.currentIndexChanged.connect(self._on_timeline_mode_changed)
        top_bar.addWidget(self.mode_combo)

        self.balance_btn = QPushButton("Balance Timeline")
        self.balance_btn.setObjectName("secondaryBtn")
        self.balance_btn.setToolTip("Distribute scene durations & frame counts to match target duration")
        self.balance_btn.clicked.connect(self._balance_timeline)
        top_bar.addWidget(self.balance_btn)
        root.addLayout(top_bar)

        act_bar = QHBoxLayout()
        act_bar.setSpacing(6)

        self.add_scene_btn = QPushButton("+ Add Scene")
        self.add_scene_btn.setObjectName("secondaryBtn")
        self.add_scene_btn.clicked.connect(self._add_scene)
        act_bar.addWidget(self.add_scene_btn)

        self.import_script_btn = QPushButton("Import Script")
        self.import_script_btn.setObjectName("secondaryBtn")
        self.import_script_btn.clicked.connect(self._import_script)
        act_bar.addWidget(self.import_script_btn)

        self.one_click_btn = QPushButton("One-Click Script → Video")
        self.one_click_btn.setObjectName("sendBtn")
        self.one_click_btn.clicked.connect(self._launch_one_click)
        act_bar.addWidget(self.one_click_btn)

        act_bar.addStretch()

        self.upscale_chk = QCheckBox("720p")
        self.upscale_chk.setChecked(True)
        self.upscale_chk.setToolTip("Upscale generated clips from 480p to 720p")
        act_bar.addWidget(self.upscale_chk)

        self.gen_missing_btn = QPushButton("Generate Missing")
        self.gen_missing_btn.setObjectName("sendBtn")
        self.gen_missing_btn.clicked.connect(self._generate_missing)
        act_bar.addWidget(self.gen_missing_btn)

        self.regen_all_btn = QPushButton("Regenerate All")
        self.regen_all_btn.setObjectName("secondaryBtn")
        self.regen_all_btn.clicked.connect(self._regenerate_all)
        act_bar.addWidget(self.regen_all_btn)

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setObjectName("secondaryBtn")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self._cancel_batch)
        act_bar.addWidget(self.cancel_btn)

        root.addLayout(act_bar)

        # Horizontal Drag-and-Drop Timeline
        self.timeline = _TimelineListWidget()
        self.timeline.currentItemChanged.connect(self._on_timeline_selection)
        self.timeline.reordered.connect(self._on_timeline_reordered)
        root.addWidget(self.timeline)

        # Status + Progress
        self.status_label = QLabel("Select or create a project to manage scenes.")
        self.status_label.setStyleSheet("color: #9CA3AF; font-size: 9pt;")
        root.addWidget(self.status_label)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(5)
        root.addWidget(self.progress_bar)

        # Center/Right Splitter (switches vertical on narrow windows)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left: Video Preview + Scene Actions
        left_panel = QFrame()
        left_panel.setObjectName("downloadCard")
        l_layout = QVBoxLayout(left_panel)
        l_layout.setContentsMargins(12, 12, 12, 12)
        l_layout.setSpacing(8)

        self.video_widget = QVideoWidget()
        self.video_widget.setMinimumSize(220, 180)
        self.video_widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.video_widget.setStyleSheet("background-color: #111827; border: 1px solid #374151; border-radius: 8px;")
        l_layout.addWidget(self.video_widget, 1)

        self.audio_output = QAudioOutput(self)
        self.media_player = QMediaPlayer(self)
        self.media_player.setAudioOutput(self.audio_output)
        self.media_player.setVideoOutput(self.video_widget)
        self.media_player.setLoops(QMediaPlayer.Loops.Infinite)
        self.media_player.playbackStateChanged.connect(self._on_playback_state_changed)

        pv_btns = QHBoxLayout()
        pv_btns.setSpacing(6)
        self.play_btn = QPushButton("Play")
        self.play_btn.setObjectName("secondaryBtn")
        self.play_btn.setEnabled(False)
        self.play_btn.clicked.connect(self._toggle_playback)
        pv_btns.addWidget(self.play_btn)

        self.gen_one_btn = QPushButton("Generate Scene")
        self.gen_one_btn.setObjectName("sendBtn")
        self.gen_one_btn.clicked.connect(self._generate_selected)
        pv_btns.addWidget(self.gen_one_btn)

        self.lock_btn = QPushButton("Lock")
        self.lock_btn.setObjectName("secondaryBtn")
        self.lock_btn.setCheckable(True)
        self.lock_btn.clicked.connect(self._toggle_lock)
        pv_btns.addWidget(self.lock_btn)

        self.dup_scene_btn = QPushButton("Duplicate")
        self.dup_scene_btn.setObjectName("secondaryBtn")
        self.dup_scene_btn.clicked.connect(self._duplicate_selected)
        pv_btns.addWidget(self.dup_scene_btn)

        self.del_scene_btn = QPushButton("Delete")
        self.del_scene_btn.setObjectName("secondaryBtn")
        self.del_scene_btn.clicked.connect(self._delete_selected)
        pv_btns.addWidget(self.del_scene_btn)
        l_layout.addLayout(pv_btns)

        self.splitter.addWidget(left_panel)

        # Right: Scrollable Scene Editor
        right_scroll = QScrollArea()
        right_scroll.setWidgetResizable(True)
        right_scroll.setFrameShape(QFrame.Shape.NoFrame)
        right_panel = QFrame()
        right_panel.setObjectName("downloadCard")
        r_layout = QVBoxLayout(right_panel)
        r_layout.setContentsMargins(12, 12, 12, 12)
        r_layout.setSpacing(8)

        title_row = QHBoxLayout()
        title_row.addWidget(QLabel("Title:"))
        self.title_input = QLineEdit()
        self.title_input.setObjectName("urlInput")
        title_row.addWidget(self.title_input, 1)
        self.save_scene_btn = QPushButton("Save Scene")
        self.save_scene_btn.setObjectName("secondaryBtn")
        self.save_scene_btn.clicked.connect(self._save_current_scene)
        title_row.addWidget(self.save_scene_btn)

        self.preview_prompt_btn = QPushButton("Preview Prompt")
        self.preview_prompt_btn.setObjectName("secondaryBtn")
        self.preview_prompt_btn.clicked.connect(self._preview_final_prompt)
        title_row.addWidget(self.preview_prompt_btn)
        r_layout.addLayout(title_row)

        self.prompt_input = QPlainTextEdit()
        self.prompt_input.setObjectName("chatInput")
        self.prompt_input.setPlaceholderText("Scene video generation prompt...")
        self.prompt_input.setMinimumHeight(155)
        self.prompt_input.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        r_layout.addWidget(self.prompt_input, 1)

        neg_row = QHBoxLayout()
        self.neg_input = QLineEdit()
        self.neg_input.setObjectName("urlInput")
        self.neg_input.setPlaceholderText("Scene negative prompt (merged with global negative)")
        neg_row.addWidget(self.neg_input, 1)
        self.inherit_neg_chk = QCheckBox("Inherit Global")
        self.inherit_neg_chk.setChecked(True)
        neg_row.addWidget(self.inherit_neg_chk)
        r_layout.addLayout(neg_row)

        cam_row = QHBoxLayout()
        cam_row.addWidget(QLabel("Camera:"))
        self.camera_combo = QComboBox()
        self.camera_combo.addItems(CAMERA_MOVEMENTS)
        cam_row.addWidget(self.camera_combo)
        cam_row.addWidget(QLabel("Characters:"))
        self.chars_input = QLineEdit()
        self.chars_input.setObjectName("urlInput")
        self.chars_input.setPlaceholderText("e.g., Viking Leader, Watchman")
        cam_row.addWidget(self.chars_input, 1)
        r_layout.addLayout(cam_row)

        self.vo_input = QPlainTextEdit()
        self.vo_input.setObjectName("chatInput")
        self.vo_input.setPlaceholderText("Scene voiceover / narration text...")
        self.vo_input.setFixedHeight(56)
        r_layout.addWidget(self.vo_input)

        # Reference Image row
        ref_row = QHBoxLayout()
        ref_row.addWidget(QLabel("Ref Image:"))
        self.ref_input = QLineEdit()
        self.ref_input.setObjectName("urlInput")
        self.ref_input.setReadOnly(True)
        self.ref_input.setPlaceholderText("Optional I2V start frame")
        ref_row.addWidget(self.ref_input, 1)
        pick_ref = QPushButton("Browse")
        pick_ref.setObjectName("secondaryBtn")
        pick_ref.clicked.connect(self._pick_ref_image)
        ref_row.addWidget(pick_ref)
        clr_ref = QPushButton("Clear")
        clr_ref.setObjectName("secondaryBtn")
        clr_ref.clicked.connect(lambda: self.ref_input.clear())
        ref_row.addWidget(clr_ref)
        r_layout.addLayout(ref_row)

        # Pipeline + Model + Resolution
        m_row = QHBoxLayout()
        self.pipeline_combo = QComboBox()
        self.pipeline_combo.addItem("Wan 2.1 / 2.2", "wan")
        self.pipeline_combo.addItem("LTX-Video", "ltx")
        self.pipeline_combo.currentIndexChanged.connect(self._refresh_models)
        m_row.addWidget(self.pipeline_combo)

        self.model_combo = QComboBox()
        m_row.addWidget(self.model_combo, 1)

        self.res_combo = QComboBox()
        for label in VIDEO_RESOLUTIONS:
            self.res_combo.addItem(label)
        m_row.addWidget(self.res_combo)
        r_layout.addLayout(m_row)

        # Frames, FPS, Steps, CFG, Seed
        p_row = QHBoxLayout()
        p_row.addWidget(QLabel("Frames:"))
        self.frames_spin = QSpinBox()
        self.frames_spin.setRange(9, 161)
        self.frames_spin.setSingleStep(4)
        self.frames_spin.setValue(49)
        p_row.addWidget(self.frames_spin)

        p_row.addWidget(QLabel("FPS:"))
        self.fps_spin = QSpinBox()
        self.fps_spin.setRange(8, 30)
        self.fps_spin.setValue(16)
        p_row.addWidget(self.fps_spin)

        p_row.addWidget(QLabel("Steps:"))
        self.steps_spin = QSpinBox()
        self.steps_spin.setRange(4, 60)
        self.steps_spin.setValue(20)
        p_row.addWidget(self.steps_spin)

        p_row.addWidget(QLabel("CFG:"))
        self.cfg_spin = QDoubleSpinBox()
        self.cfg_spin.setRange(1.0, 15.0)
        self.cfg_spin.setSingleStep(0.5)
        self.cfg_spin.setValue(5.0)
        p_row.addWidget(self.cfg_spin)

        p_row.addWidget(QLabel("Seed:"))
        self.seed_spin = QSpinBox()
        self.seed_spin.setRange(-1, 2147483647)
        self.seed_spin.setValue(-1)
        p_row.addWidget(self.seed_spin)
        r_layout.addLayout(p_row)

        right_scroll.setWidget(right_panel)
        self.splitter.addWidget(right_scroll)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 1)
        root.addWidget(self.splitter, 1)

        self._refresh_models()
        self.refresh_project_list()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update_responsive_layout(self.width())

    def update_responsive_layout(self, avail_width: int):
        target_orient = Qt.Orientation.Vertical if avail_width < 920 else Qt.Orientation.Horizontal
        if self.splitter.orientation() != target_orient:
            self.splitter.setOrientation(target_orient)

    def _refresh_models(self):
        pipeline = self.pipeline_combo.currentData()
        cur = self.model_combo.currentData()
        self.model_combo.clear()
        models = (
            self._client.list_models("checkpoints")
            if pipeline == "ltx"
            else self._client.list_models("diffusion_models") + self._client.list_models("unet")
        )
        for m in models:
            self.model_combo.addItem(m, m)
        if not models:
            self.model_combo.addItem("(None found)", "")
        if cur:
            idx = self.model_combo.findData(cur)
            if idx >= 0:
                self.model_combo.setCurrentIndex(idx)

    def refresh_project_list(self, select_project_id: str | None = None):
        target_id = select_project_id or self._current_project_id
        self.project_combo.blockSignals(True)
        self.project_combo.clear()
        projects = self.store.list_projects()
        for p in projects:
            self.project_combo.addItem(p.name, p.id)
        if target_id:
            idx = self.project_combo.findData(target_id)
            if idx >= 0:
                self.project_combo.setCurrentIndex(idx)
        self.project_combo.blockSignals(False)

        active_id = self.project_combo.currentData()
        self.open_project(active_id)

    def open_project(self, project_id: str | None):
        self._current_project_id = project_id
        if project_id:
            idx = self.project_combo.findData(project_id)
            if idx >= 0 and self.project_combo.currentIndex() != idx:
                self.project_combo.blockSignals(True)
                self.project_combo.setCurrentIndex(idx)
                self.project_combo.blockSignals(False)
            proj = self.store.get_project(project_id)
            if proj:
                m_idx = self.mode_combo.findData(proj.timeline_mode)
                if m_idx >= 0:
                    self.mode_combo.blockSignals(True)
                    self.mode_combo.setCurrentIndex(m_idx)
                    self.mode_combo.blockSignals(False)
        self._reload_timeline()

    def _on_project_combo_changed(self):
        self.open_project(self.project_combo.currentData())

    def _reload_timeline(self, select_scene_id: str | None = None):
        target_sid = select_scene_id or self._current_scene_id
        self.timeline.blockSignals(True)
        self.timeline.clear()

        if not self._current_project_id:
            self.duration_lbl.setText("0 scenes | 0.0s")
            self.timeline.blockSignals(False)
            self._load_scene_into_editor(None)
            return

        scenes = self.store.list_scenes(self._current_project_id)
        total_dur = sum(s.duration for s in scenes)
        self.duration_lbl.setText(f"{len(scenes)} scenes | {total_dur:.1f}s")

        selected_row = 0 if scenes else -1
        for i, s in enumerate(scenes):
            lock_icon = " [Locked]" if s.locked else ""
            v_ok = "VID:OK" if (s.generated_video_path and os.path.exists(s.generated_video_path)) else "VID:--"
            vo_ok = "VO:OK" if (s.narration_enabled and s.narration_audio_path and os.path.exists(s.narration_audio_path)) else "VO:--"
            fx_cnt = len(s.audio_effects or [])
            fx_ok = f"FX:{fx_cnt}" if fx_cnt else "FX:0"
            label = (
                f"#{s.scene_number} {s.title}{lock_icon}\n"
                f"{s.start_time:.1f}s→{s.end_time:.1f}s ({s.duration:.1f}s) · {s.status}\n"
                f"[{v_ok} | {vo_ok} | {fx_ok}]"
            )
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, s.id)
            self.timeline.addItem(item)
            if s.id == target_sid:
                selected_row = i

        self.timeline.blockSignals(False)
        if selected_row >= 0:
            self.timeline.setCurrentRow(selected_row)
            self._load_scene_into_editor(scenes[selected_row].id)
        else:
            self._load_scene_into_editor(None)

    def _on_timeline_selection(self, current: QListWidgetItem | None, _prev):
        sid = current.data(Qt.ItemDataRole.UserRole) if current else None
        self._load_scene_into_editor(sid)

    def _on_timeline_reordered(self):
        if not self._current_project_id:
            return
        ordered_ids = [
            self.timeline.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(self.timeline.count())
        ]
        self.store.reorder_scenes(self._current_project_id, ordered_ids)
        self._reload_timeline(select_scene_id=self._current_scene_id)
        self.projects_changed.emit()

    def _load_scene_into_editor(self, scene_id: str | None):
        self._loading_scene = True
        self._current_scene_id = scene_id
        scene = self.store.get_scene(scene_id) if scene_id else None

        has_scene = scene is not None
        for w in (
            self.title_input, self.prompt_input, self.neg_input, self.vo_input,
            self.save_scene_btn, self.gen_one_btn, self.lock_btn,
            self.dup_scene_btn, self.del_scene_btn,
        ):
            w.setEnabled(has_scene)

        if not scene:
            self.media_player.stop()
            self.play_btn.setEnabled(False)
            self.title_input.clear()
            self.prompt_input.clear()
            self.neg_input.clear()
            self.vo_input.clear()
            self.ref_input.clear()
            self._loading_scene = False
            return

        self.title_input.setText(scene.title)
        self.prompt_input.setPlainText(scene.prompt)
        self.neg_input.setText(scene.negative_prompt)
        self.inherit_neg_chk.setChecked(scene.inherit_negative_prompt)
        self.chars_input.setText(scene.character_tags)
        c_idx = self.camera_combo.findText(scene.camera_movement)
        if c_idx >= 0:
            self.camera_combo.setCurrentIndex(c_idx)
        self.vo_input.setPlainText(scene.voiceover_text)
        self.ref_input.setText(scene.reference_image_path)

        p_idx = self.pipeline_combo.findData(scene.pipeline_type)
        if p_idx >= 0:
            self.pipeline_combo.setCurrentIndex(p_idx)
        self._refresh_models()
        m_idx = self.model_combo.findData(scene.model_name)
        if m_idx >= 0:
            self.model_combo.setCurrentIndex(m_idx)

        r_idx = self.res_combo.findText(scene.resolution)
        if r_idx >= 0:
            self.res_combo.setCurrentIndex(r_idx)

        self.frames_spin.setValue(scene.frame_count)
        self.fps_spin.setValue(scene.fps)
        self.steps_spin.setValue(scene.steps)
        self.cfg_spin.setValue(scene.cfg)
        self.seed_spin.setValue(scene.seed)

        self.lock_btn.setChecked(scene.locked)
        self.lock_btn.setText("Unlock" if scene.locked else "Lock")
        self.gen_one_btn.setEnabled(not scene.locked)

        if scene.generated_video_path and os.path.exists(scene.generated_video_path):
            self.media_player.setSource(QUrl.fromLocalFile(scene.generated_video_path))
            self.media_player.play()
            self.play_btn.setEnabled(True)
        else:
            self.media_player.stop()
            self.play_btn.setEnabled(False)

        self._loading_scene = False

    def _save_current_scene(self):
        if self._loading_scene or not self._current_scene_id:
            return
        res_label = self.res_combo.currentText()
        w, h = VIDEO_RESOLUTIONS.get(res_label, (832, 480))
        self.store.update_scene(
            self._current_scene_id,
            title=self.title_input.text().strip() or "Scene",
            prompt=self.prompt_input.toPlainText().strip(),
            negative_prompt=self.neg_input.text().strip(),
            inherit_negative_prompt=self.inherit_neg_chk.isChecked(),
            camera_movement=self.camera_combo.currentText(),
            character_tags=self.chars_input.text().strip(),
            voiceover_text=self.vo_input.toPlainText().strip(),
            reference_image_path=self.ref_input.text().strip(),
            pipeline_type=self.pipeline_combo.currentData(),
            model_name=self.model_combo.currentData() or "",
            resolution=res_label,
            width=w,
            height=h,
            frame_count=self.frames_spin.value(),
            fps=self.fps_spin.value(),
            steps=self.steps_spin.value(),
            cfg=self.cfg_spin.value(),
            seed=self.seed_spin.value(),
        )
        self._reload_timeline(select_scene_id=self._current_scene_id)
        self.projects_changed.emit()
        self.status_label.setText("Scene saved.")

    def _add_scene(self):
        if not self._current_project_id:
            self.status_label.setText("Create or select a project first in the Projects tab.")
            return
        scene = self.store.add_scene(self._current_project_id)
        self._reload_timeline(select_scene_id=scene.id)
        self.projects_changed.emit()

    def _import_script(self):
        if not self._current_project_id:
            self.status_label.setText("Create or select a project first.")
            return
        script, ok = QInputDialog.getMultiLineText(
            self,
            "Import Script into Scenes",
            "Paste your script (one scene per line):",
        )
        if ok and script.strip():
            created = self.store.import_script_to_scenes(self._current_project_id, script)
            if created:
                self._reload_timeline(select_scene_id=created[0].id)
                self.projects_changed.emit()
                self.status_label.setText(f"Imported {len(created)} scenes.")

    def _duplicate_selected(self):
        if not self._current_scene_id:
            return
        copy = self.store.duplicate_scene(self._current_scene_id)
        if copy:
            self._reload_timeline(select_scene_id=copy.id)
            self.projects_changed.emit()

    def _delete_selected(self):
        if not self._current_scene_id:
            return
        self.store.delete_scene(self._current_scene_id)
        self._current_scene_id = None
        self._reload_timeline()
        self.projects_changed.emit()

    def _toggle_lock(self):
        if not self._current_scene_id:
            return
        locked = self.lock_btn.isChecked()
        self.store.update_scene(self._current_scene_id, locked=locked)
        self._reload_timeline(select_scene_id=self._current_scene_id)

    def _pick_ref_image(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Reference Image", "", "Images (*.png *.jpg *.jpeg *.webp *.bmp)"
        )
        if path:
            self.ref_input.setText(path)

    def _toggle_playback(self):
        if self.media_player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.media_player.pause()
        else:
            self.media_player.play()

    def _on_playback_state_changed(self, state):
        self.play_btn.setText(
            "Pause" if state == QMediaPlayer.PlaybackState.PlayingState else "Play"
        )

    def _start_batch(self, scene_ids: list[str]):
        if not self._current_project_id or not scene_ids:
            self.status_label.setText("No unlocked scenes to generate.")
            return
        if self._worker and self._worker.isRunning():
            return

        self._save_current_scene()
        self.media_player.stop()
        self._set_batch_ui_busy(True)
        self.progress_bar.setRange(0, 0)
        self.status_label.setText(f"Queueing {len(scene_ids)} scene(s)...")

        self._worker = SceneBatchGenWorker(
            self._current_project_id,
            scene_ids,
            upscale_720p=self.upscale_chk.isChecked(),
        )
        self._worker.scene_started.connect(self._on_scene_started)
        self._worker.scene_status.connect(self._on_scene_status)
        self._worker.scene_progress.connect(self._on_scene_progress)
        self._worker.scene_finished.connect(self._on_scene_finished)
        self._worker.batch_finished.connect(self._on_batch_finished)
        self._worker.start()

    def _set_batch_ui_busy(self, busy: bool):
        self.gen_missing_btn.setEnabled(not busy)
        self.regen_all_btn.setEnabled(not busy)
        self.gen_one_btn.setEnabled(not busy)
        self.cancel_btn.setEnabled(busy)

    def _generate_selected(self):
        if self._current_scene_id:
            self._start_batch([self._current_scene_id])

    def _generate_missing(self):
        if not self._current_project_id:
            return
        scenes = self.store.list_scenes(self._current_project_id)
        ids = [
            s.id
            for s in scenes
            if not s.locked and (s.status != "completed" or not os.path.exists(s.generated_video_path))
        ]
        self._start_batch(ids)

    def _regenerate_all(self):
        if not self._current_project_id:
            return
        reply = QMessageBox.question(
            self,
            "Regenerate All Scenes",
            "Regenerate all unlocked scenes in this project? Existing clips will be overwritten.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        scenes = self.store.list_scenes(self._current_project_id)
        ids = [s.id for s in scenes if not s.locked]
        self._start_batch(ids)

    def _on_timeline_mode_changed(self):
        if not self._current_project_id:
            return
        self.store.update_project(self._current_project_id, timeline_mode=self.mode_combo.currentData())

    def _balance_timeline(self):
        if not self._current_project_id:
            return
        proj = self.store.get_project(self._current_project_id)
        scenes = self.store.list_scenes(self._current_project_id)
        if not proj or not scenes:
            return
        plan = apply_timeline_plan(self.store, proj, scenes)
        self._reload_timeline(select_scene_id=self._current_scene_id)
        self.projects_changed.emit()
        if plan.exceeds_target:
            self.status_label.setText(
                f"Timeline balanced ({plan.total_duration:.1f}s > {plan.target_duration:.0f}s target). "
                f"Tip: set TTS speed to {plan.recommended_tts_speed:.2f}x or extend target duration."
            )
        else:
            self.status_label.setText(
                f"Timeline balanced to {plan.total_duration:.1f}s (target {plan.target_duration:.0f}s)."
            )

    def _preview_final_prompt(self):
        if not self._current_project_id or not self._current_scene_id:
            return
        self._save_current_scene()
        proj = self.store.get_project(self._current_project_id)
        scene = self.store.get_scene(self._current_scene_id)
        if proj and scene:
            _PromptPreviewDialog(proj, scene, self).exec()

    def _cancel_batch(self):
        if self._worker and self._worker.isRunning():
            self._worker.cancel()
            self.status_label.setText("Cancelling batch...")
        if getattr(self, "_one_click_worker", None) and self._one_click_worker.isRunning():
            self._one_click_worker.cancel()
            self.status_label.setText("Cancelling One-Click production...")

    def _launch_one_click(self):
        if getattr(self, "_one_click_worker", None) and self._one_click_worker.isRunning():
            return
        dlg = ScriptToVideoDialog(self.store, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        cfg = dlg.build_config()
        if not cfg.script_text:
            self.status_label.setText("Script text cannot be empty.")
            return

        self._set_batch_ui_busy(True)
        self.one_click_btn.setEnabled(False)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.status_label.setText("Starting One-Click Script-to-Video...")

        self._one_click_worker = ScriptToVideoWorker(cfg)
        self._one_click_worker.status_updated.connect(lambda m: self._on_scene_status("", m))
        self._one_click_worker.progress_updated.connect(self.progress_bar.setValue)
        self._one_click_worker.finished.connect(self._on_one_click_finished)
        self._one_click_worker.start()

    def _on_one_click_finished(self, res: ScriptToVideoResult):
        self._set_batch_ui_busy(False)
        self.one_click_btn.setEnabled(True)
        self.progress_bar.setValue(100 if res.success else 0)
        if res.project_id:
            self.refresh_project_list(select_project_id=res.project_id)
            self.projects_changed.emit()
        if res.success:
            if res.output_path:
                self.status_label.setText(f"One-Click Video Ready: {res.output_path}")
                self.status_changed.emit("One-Click Video Ready")
                self.one_click_completed.emit(res.project_id, res.output_path)
            else:
                self.status_label.setText(f"Project prepared with {res.scene_count} scenes. Review prompts & generate!")
                self.status_changed.emit("Project Prepared")
        else:
            self.status_label.setText(res.error or "One-Click production failed.")
            self.status_changed.emit("One-Click Failed")

    def _on_scene_started(self, sid: str):
        self._reload_timeline(select_scene_id=sid)

    def _on_scene_status(self, _sid: str, msg: str):
        self.status_label.setText(msg)
        self.status_changed.emit(msg)

    def _on_scene_progress(self, _sid: str, step: int, total: int):
        if total > 0:
            self.progress_bar.setRange(0, total)
            self.progress_bar.setValue(step)

    def _on_scene_finished(self, sid: str, _result):
        self._reload_timeline(select_scene_id=sid)
        self.projects_changed.emit()

    def _on_batch_finished(self, ok_count: int, fail_count: int):
        self._set_batch_ui_busy(False)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100 if fail_count == 0 else 0)
        msg = f"Batch finished: {ok_count} completed, {fail_count} failed."
        self.status_label.setText(msg)
        self.status_changed.emit(msg)
