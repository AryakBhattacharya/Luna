from datetime import datetime
import os
from pathlib import Path
import shutil
import tempfile
from PyQt6.QtCore import Qt, QUrl, pyqtSignal
from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from services.music_generator import (
    MUSIC_GENRES,
    MUSIC_MOODS,
    MusicGenResult,
    MusicGeneratorService,
    suggest_sfx_for_scene,
)
from services.video_assembler import RenderConfig, preview_mixed_audio, probe_duration
from services.video_studio_store import VideoStudioStore
from ui.worker import MusicGenWorker, RenderWorker

AUDIO_LIBRARY_DIR = (
    r"F:\Luna Models\Luna Audio Library"
    if os.path.exists(r"F:\Luna Models")
    else str(Path.home() / "Music" / "Luna Audio Library")
)


class AudioStudioTab(QWidget):
    """Background music, sound effects, reusable audio library, and mixer controls."""

    status_changed = pyqtSignal(str)
    projects_changed = pyqtSignal()

    def __init__(self, store: VideoStudioStore, parent=None):
        super().__init__(parent)
        self.store = store
        self._current_project_id: str | None = None
        self._current_scene_id: str | None = None
        self._music_worker: MusicGenWorker | None = None
        self._mix_worker: RenderWorker | None = None
        self._music_svc = MusicGeneratorService()

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 10, 16, 10)
        root.setSpacing(10)

        # Top Bar
        top_bar = QHBoxLayout()
        top_bar.setSpacing(8)
        top_bar.addWidget(QLabel("Project:"))
        self.project_combo = QComboBox()
        self.project_combo.setMinimumWidth(200)
        self.project_combo.currentIndexChanged.connect(self._on_project_changed)
        top_bar.addWidget(self.project_combo)

        top_bar.addStretch()

        self.save_mix_btn = QPushButton("Save Audio Settings")
        self.save_mix_btn.setObjectName("sendBtn")
        self.save_mix_btn.clicked.connect(self._save_audio_config)
        top_bar.addWidget(self.save_mix_btn)

        self.preview_mix_btn = QPushButton("Preview Full Mix")
        self.preview_mix_btn.setObjectName("secondaryBtn")
        self.preview_mix_btn.clicked.connect(self._preview_full_mix)
        top_bar.addWidget(self.preview_mix_btn)

        self.stop_preview_btn = QPushButton("Stop Preview")
        self.stop_preview_btn.setObjectName("secondaryBtn")
        self.stop_preview_btn.clicked.connect(self._stop_preview)
        top_bar.addWidget(self.stop_preview_btn)
        root.addLayout(top_bar)

        # Project BGM & Mixer Card
        bgm_card = QFrame()
        bgm_card.setObjectName("downloadCard")
        b_layout = QVBoxLayout(bgm_card)
        b_layout.setContentsMargins(12, 10, 12, 10)
        b_layout.setSpacing(8)

        bgm_row = QHBoxLayout()
        bgm_row.setSpacing(8)
        bgm_row.addWidget(QLabel("Background Music:"))
        self.bgm_input = QLineEdit()
        self.bgm_input.setObjectName("urlInput")
        self.bgm_input.setReadOnly(True)
        self.bgm_input.setPlaceholderText("Optional — choose an audio file or assign from library")
        bgm_row.addWidget(self.bgm_input, 1)

        browse_bgm = QPushButton("Browse")
        browse_bgm.setObjectName("secondaryBtn")
        browse_bgm.clicked.connect(self._browse_bgm)
        bgm_row.addWidget(browse_bgm)

        prev_bgm = QPushButton("Preview")
        prev_bgm.setObjectName("secondaryBtn")
        prev_bgm.clicked.connect(lambda: self._preview_file(self.bgm_input.text().strip()))
        bgm_row.addWidget(prev_bgm)

        clr_bgm = QPushButton("Clear")
        clr_bgm.setObjectName("secondaryBtn")
        clr_bgm.clicked.connect(lambda: self.bgm_input.clear())
        bgm_row.addWidget(clr_bgm)
        b_layout.addLayout(bgm_row)

        mix_row = QHBoxLayout()
        mix_row.setSpacing(8)

        mix_row.addWidget(QLabel("BGM Vol:"))
        self.bgm_vol_spin = QDoubleSpinBox()
        self.bgm_vol_spin.setRange(0.0, 1.5)
        self.bgm_vol_spin.setSingleStep(0.05)
        self.bgm_vol_spin.setValue(0.25)
        mix_row.addWidget(self.bgm_vol_spin)

        mix_row.addWidget(QLabel("Narration:"))
        self.vo_vol_spin = QDoubleSpinBox()
        self.vo_vol_spin.setRange(0.0, 2.0)
        self.vo_vol_spin.setSingleStep(0.1)
        self.vo_vol_spin.setValue(1.0)
        mix_row.addWidget(self.vo_vol_spin)

        mix_row.addWidget(QLabel("SFX:"))
        self.sfx_vol_spin = QDoubleSpinBox()
        self.sfx_vol_spin.setRange(0.0, 2.0)
        self.sfx_vol_spin.setSingleStep(0.1)
        self.sfx_vol_spin.setValue(0.8)
        mix_row.addWidget(self.sfx_vol_spin)

        mix_row.addWidget(QLabel("Ambient:"))
        self.amb_vol_spin = QDoubleSpinBox()
        self.amb_vol_spin.setRange(0.0, 2.0)
        self.amb_vol_spin.setSingleStep(0.1)
        self.amb_vol_spin.setValue(0.5)
        mix_row.addWidget(self.amb_vol_spin)

        mix_row.addWidget(QLabel("Fade In:"))
        self.fade_in_spin = QDoubleSpinBox()
        self.fade_in_spin.setRange(0.0, 10.0)
        self.fade_in_spin.setSingleStep(0.5)
        self.fade_in_spin.setValue(1.5)
        self.fade_in_spin.setSuffix("s")
        mix_row.addWidget(self.fade_in_spin)

        mix_row.addWidget(QLabel("Fade Out:"))
        self.fade_out_spin = QDoubleSpinBox()
        self.fade_out_spin.setRange(0.0, 10.0)
        self.fade_out_spin.setSingleStep(0.5)
        self.fade_out_spin.setValue(2.0)
        self.fade_out_spin.setSuffix("s")
        mix_row.addWidget(self.fade_out_spin)

        self.loop_chk = QCheckBox("Loop")
        self.loop_chk.setChecked(True)
        mix_row.addWidget(self.loop_chk)

        self.duck_chk = QCheckBox("Auto-Duck")
        self.duck_chk.setChecked(True)
        self.duck_chk.setToolTip("Automatically lower background music when narration plays")
        mix_row.addWidget(self.duck_chk)

        mix_row.addStretch()
        b_layout.addLayout(mix_row)
        root.addWidget(bgm_card)

        # Generate Music Card (Local MusicGen)
        gen_card = QFrame()
        gen_card.setObjectName("downloadCard")
        g_layout = QVBoxLayout(gen_card)
        g_layout.setContentsMargins(12, 10, 12, 10)
        g_layout.setSpacing(6)

        g_hdr = QHBoxLayout()
        g_title = QLabel("Generate Background Music (Local MusicGen)")
        g_title.setStyleSheet("font-weight: 700; color: #F9FAFB;")
        g_hdr.addWidget(g_title)
        self.music_engine_lbl = QLabel(self._music_svc.status_summary())
        self.music_engine_lbl.setStyleSheet("color: #9CA3AF; font-size: 8.5pt;")
        g_hdr.addWidget(self.music_engine_lbl, 1)
        g_layout.addLayout(g_hdr)

        g_row1 = QHBoxLayout()
        g_row1.setSpacing(8)
        self.music_prompt_input = QLineEdit()
        self.music_prompt_input.setObjectName("urlInput")
        self.music_prompt_input.setPlaceholderText("e.g., Dark medieval cinematic orchestral score, low strings, distant war drums, no vocals")
        g_row1.addWidget(self.music_prompt_input, 1)

        self.genre_combo = QComboBox()
        self.genre_combo.addItems(MUSIC_GENRES)
        g_row1.addWidget(self.genre_combo)

        self.mood_combo = QComboBox()
        self.mood_combo.addItems(MUSIC_MOODS)
        g_row1.addWidget(self.mood_combo)
        g_layout.addLayout(g_row1)

        g_row2 = QHBoxLayout()
        g_row2.setSpacing(8)
        self.inst_input = QLineEdit()
        self.inst_input.setObjectName("urlInput")
        self.inst_input.setPlaceholderText("Instrumentation (e.g., strings, flute, drums)")
        g_row2.addWidget(self.inst_input, 1)

        g_row2.addWidget(QLabel("Dur:"))
        self.music_dur_spin = QSpinBox()
        self.music_dur_spin.setRange(5, 30)
        self.music_dur_spin.setValue(15)
        self.music_dur_spin.setSuffix("s")
        g_row2.addWidget(self.music_dur_spin)

        self.gen_music_btn = QPushButton("Generate Music")
        self.gen_music_btn.setObjectName("sendBtn")
        self.gen_music_btn.clicked.connect(self._generate_music)
        g_row2.addWidget(self.gen_music_btn)

        self.cancel_music_btn = QPushButton("Cancel")
        self.cancel_music_btn.setObjectName("secondaryBtn")
        self.cancel_music_btn.setEnabled(False)
        self.cancel_music_btn.clicked.connect(self._cancel_music)
        g_row2.addWidget(self.cancel_music_btn)
        g_layout.addLayout(g_row2)

        root.addWidget(gen_card)

        self.status_label = QLabel("Configure background music and scene sound effects.")
        self.status_label.setStyleSheet("color: #9CA3AF; font-size: 9pt;")
        root.addWidget(self.status_label)

        # Splitter: Left Scene SFX | Right Reusable Audio Library
        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left: Scene Sound Effects
        left_card = QFrame()
        left_card.setObjectName("downloadCard")
        l_layout = QVBoxLayout(left_card)
        l_layout.setContentsMargins(10, 10, 10, 10)
        l_layout.setSpacing(8)

        sc_row = QHBoxLayout()
        sc_row.addWidget(QLabel("Scene:"))
        self.scene_combo = QComboBox()
        self.scene_combo.currentIndexChanged.connect(self._on_scene_changed)
        sc_row.addWidget(self.scene_combo, 1)
        l_layout.addLayout(sc_row)

        self.scene_fx_list = QListWidget()
        self.scene_fx_list.setStyleSheet(
            "QListWidget { background-color: #0D101B; border: 1px solid #30344A; border-radius: 8px; }"
            "QListWidget::item { padding: 7px 10px; border-bottom: 1px solid #1E2235; color: #E5E7EB; }"
            "QListWidget::item:selected { background-color: #262142; color: #FFFFFF; }"
        )
        l_layout.addWidget(self.scene_fx_list, 1)

        fx_ctrl = QHBoxLayout()
        fx_ctrl.addWidget(QLabel("Offset:"))
        self.fx_offset_spin = QDoubleSpinBox()
        self.fx_offset_spin.setRange(0.0, 120.0)
        self.fx_offset_spin.setSingleStep(0.25)
        self.fx_offset_spin.setSuffix("s")
        fx_ctrl.addWidget(self.fx_offset_spin)

        fx_ctrl.addWidget(QLabel("Vol:"))
        self.fx_vol_spin = QDoubleSpinBox()
        self.fx_vol_spin.setRange(0.0, 2.0)
        self.fx_vol_spin.setSingleStep(0.1)
        self.fx_vol_spin.setValue(0.8)
        fx_ctrl.addWidget(self.fx_vol_spin)

        add_fx_btn = QPushButton("+ Add File")
        add_fx_btn.setObjectName("secondaryBtn")
        add_fx_btn.clicked.connect(self._add_scene_fx_file)
        fx_ctrl.addWidget(add_fx_btn)

        rem_fx_btn = QPushButton("Remove")
        rem_fx_btn.setObjectName("secondaryBtn")
        rem_fx_btn.clicked.connect(self._remove_scene_fx)
        fx_ctrl.addWidget(rem_fx_btn)

        sug_fx_btn = QPushButton("Suggest SFX")
        sug_fx_btn.setObjectName("secondaryBtn")
        sug_fx_btn.clicked.connect(self._suggest_scene_sfx)
        fx_ctrl.addWidget(sug_fx_btn)
        l_layout.addLayout(fx_ctrl)

        splitter.addWidget(left_card)

        # Right: Reusable Audio Library
        right_card = QFrame()
        right_card.setObjectName("downloadCard")
        r_layout = QVBoxLayout(right_card)
        r_layout.setContentsMargins(10, 10, 10, 10)
        r_layout.setSpacing(8)

        lib_hdr = QHBoxLayout()
        lib_hdr.addWidget(QLabel("Reusable Audio Library"))
        lib_hdr.addStretch()

        self.cat_filter = QComboBox()
        self.cat_filter.addItem("All", "")
        self.cat_filter.addItem("Music", "music")
        self.cat_filter.addItem("SFX", "sfx")
        self.cat_filter.addItem("Ambient", "ambient")
        self.cat_filter.currentIndexChanged.connect(self._refresh_library)
        lib_hdr.addWidget(self.cat_filter)

        imp_btn = QPushButton("+ Import")
        imp_btn.setObjectName("sendBtn")
        imp_btn.clicked.connect(self._import_to_library)
        lib_hdr.addWidget(imp_btn)
        r_layout.addLayout(lib_hdr)

        self.lib_list = QListWidget()
        self.lib_list.setStyleSheet(
            "QListWidget { background-color: #0D101B; border: 1px solid #30344A; border-radius: 8px; }"
            "QListWidget::item { padding: 7px 10px; border-bottom: 1px solid #1E2235; color: #E5E7EB; }"
            "QListWidget::item:selected { background-color: #262142; color: #FFFFFF; }"
        )
        r_layout.addWidget(self.lib_list, 1)

        lib_btns = QHBoxLayout()
        use_bgm_btn = QPushButton("Set as Project BGM")
        use_bgm_btn.setObjectName("secondaryBtn")
        use_bgm_btn.clicked.connect(self._assign_lib_as_bgm)
        lib_btns.addWidget(use_bgm_btn)

        add_scene_btn = QPushButton("Add to Scene")
        add_scene_btn.setObjectName("secondaryBtn")
        add_scene_btn.clicked.connect(self._add_lib_to_scene)
        lib_btns.addWidget(add_scene_btn)

        prev_lib_btn = QPushButton("Preview")
        prev_lib_btn.setObjectName("secondaryBtn")
        prev_lib_btn.clicked.connect(self._preview_lib_item)
        lib_btns.addWidget(prev_lib_btn)

        del_lib_btn = QPushButton("Delete")
        del_lib_btn.setObjectName("secondaryBtn")
        del_lib_btn.clicked.connect(self._delete_lib_item)
        lib_btns.addWidget(del_lib_btn)
        r_layout.addLayout(lib_btns)

        splitter.addWidget(right_card)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        root.addWidget(splitter, 1)

        self.audio_output = QAudioOutput(self)
        self.media_player = QMediaPlayer(self)
        self.media_player.setAudioOutput(self.audio_output)

        self._refresh_library()
        self.refresh_projects()

    def refresh_projects(self, select_project_id: str | None = None):
        target = select_project_id or self._current_project_id
        self.project_combo.blockSignals(True)
        self.project_combo.clear()
        for p in self.store.list_projects():
            self.project_combo.addItem(p.name, p.id)
        if target:
            idx = self.project_combo.findData(target)
            if idx >= 0:
                self.project_combo.setCurrentIndex(idx)
        self.project_combo.blockSignals(False)
        self._current_project_id = self.project_combo.currentData()
        self._load_project_audio()

    def _on_project_changed(self):
        self._current_project_id = self.project_combo.currentData()
        self._load_project_audio()

    def _load_project_audio(self):
        proj = self.store.get_project(self._current_project_id) if self._current_project_id else None
        cfg = proj.audio_config if proj else {}
        self.bgm_input.setText(cfg.get("bgm_path", ""))
        self.bgm_vol_spin.setValue(float(cfg.get("bgm_volume", 0.25)))
        self.vo_vol_spin.setValue(float(cfg.get("narration_volume", 1.0)))
        self.sfx_vol_spin.setValue(float(cfg.get("sfx_volume", 0.8)))
        self.amb_vol_spin.setValue(float(cfg.get("ambient_volume", 0.5)))
        self.fade_in_spin.setValue(float(cfg.get("bgm_fade_in", 1.5)))
        self.fade_out_spin.setValue(float(cfg.get("bgm_fade_out", 2.0)))
        self.loop_chk.setChecked(bool(cfg.get("bgm_loop", True)))
        self.duck_chk.setChecked(bool(cfg.get("ducking_enabled", True)))

        self.scene_combo.blockSignals(True)
        self.scene_combo.clear()
        if proj:
            for s in self.store.list_scenes(proj.id):
                self.scene_combo.addItem(f"#{s.scene_number} {s.title}", s.id)
        self.scene_combo.blockSignals(False)
        self._current_scene_id = self.scene_combo.currentData()
        self._refresh_scene_fx()

    def _on_scene_changed(self):
        self._current_scene_id = self.scene_combo.currentData()
        self._refresh_scene_fx()

    def _refresh_scene_fx(self):
        self.scene_fx_list.clear()
        if not self._current_scene_id:
            return
        scene = self.store.get_scene(self._current_scene_id)
        if not scene:
            return
        for idx, fx in enumerate(scene.audio_effects or []):
            kind = fx.get("kind", "sfx").upper()
            name = fx.get("name") or os.path.basename(fx.get("path", ""))
            off = float(fx.get("offset_sec", 0.0))
            vol = float(fx.get("volume", 1.0))
            item = QListWidgetItem(f"[{kind}] {name} · @{off:.2f}s · vol {vol:.2f}")
            item.setData(Qt.ItemDataRole.UserRole, idx)
            self.scene_fx_list.addItem(item)

    def _browse_bgm(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Background Music", "", "Audio Files (*.mp3 *.wav *.ogg *.flac *.m4a)"
        )
        if path:
            self.bgm_input.setText(path)
            self._save_audio_config()

    def _save_audio_config(self):
        if not self._current_project_id:
            self.status_label.setText("Select a project first.")
            return
        cfg = {
            "bgm_path": self.bgm_input.text().strip(),
            "bgm_volume": self.bgm_vol_spin.value(),
            "narration_volume": self.vo_vol_spin.value(),
            "sfx_volume": self.sfx_vol_spin.value(),
            "ambient_volume": self.amb_vol_spin.value(),
            "bgm_fade_in": self.fade_in_spin.value(),
            "bgm_fade_out": self.fade_out_spin.value(),
            "bgm_loop": self.loop_chk.isChecked(),
            "ducking_enabled": self.duck_chk.isChecked(),
        }
        self.store.update_project(self._current_project_id, audio_config=cfg)
        self.status_label.setText("Saved project audio & mixer settings.")
        self.status_changed.emit("Audio Settings Saved")
        self.projects_changed.emit()

    def _add_scene_fx_file(self):
        if not self._current_scene_id:
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Sound Effect", "", "Audio Files (*.mp3 *.wav *.ogg *.flac *.m4a)"
        )
        if not path:
            return
        self._append_fx_to_scene(os.path.basename(path), path, "sfx")

    def _append_fx_to_scene(self, name: str, path: str, kind: str):
        if not self._current_scene_id:
            return
        scene = self.store.get_scene(self._current_scene_id)
        if not scene:
            return
        fx_list = list(scene.audio_effects or [])
        fx_list.append({
            "name": name,
            "path": path,
            "kind": kind,
            "offset_sec": self.fx_offset_spin.value(),
            "volume": self.fx_vol_spin.value(),
        })
        self.store.update_scene(self._current_scene_id, audio_effects=fx_list)
        self._refresh_scene_fx()
        self.status_label.setText(f"Added '{name}' to Scene {scene.scene_number}.")

    def _remove_scene_fx(self):
        item = self.scene_fx_list.currentItem()
        if not item or not self._current_scene_id:
            return
        idx = item.data(Qt.ItemDataRole.UserRole)
        scene = self.store.get_scene(self._current_scene_id)
        if not scene:
            return
        fx_list = list(scene.audio_effects or [])
        if 0 <= idx < len(fx_list):
            fx_list.pop(idx)
            self.store.update_scene(self._current_scene_id, audio_effects=fx_list)
            self._refresh_scene_fx()

    def _refresh_library(self):
        self.lib_list.clear()
        cat = self.cat_filter.currentData() or None
        for asset in self.store.list_audio_assets(category=cat):
            item = QListWidgetItem(f"[{asset.category.upper()}] {asset.name} ({asset.duration:.1f}s)")
            item.setData(Qt.ItemDataRole.UserRole, asset)
            self.lib_list.addItem(item)

    def _import_to_library(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Import Audio to Library", "", "Audio Files (*.mp3 *.wav *.ogg *.flac *.m4a)"
        )
        if not path:
            return
        cat = self.cat_filter.currentData() or "sfx"
        dest_dir = Path(AUDIO_LIBRARY_DIR) / cat
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_path = dest_dir / os.path.basename(path)
        if os.path.abspath(path) != os.path.abspath(dest_path):
            shutil.copy2(path, dest_path)
        dur = probe_duration(str(dest_path))
        self.store.add_audio_asset(os.path.splitext(os.path.basename(path))[0], cat, str(dest_path), dur)
        self._refresh_library()
        self.status_label.setText(f"Imported '{os.path.basename(path)}' into {cat} library.")

    def _assign_lib_as_bgm(self):
        item = self.lib_list.currentItem()
        if not item:
            return
        asset = item.data(Qt.ItemDataRole.UserRole)
        self.bgm_input.setText(asset.file_path)
        self._save_audio_config()

    def _add_lib_to_scene(self):
        item = self.lib_list.currentItem()
        if not item:
            return
        asset = item.data(Qt.ItemDataRole.UserRole)
        self._append_fx_to_scene(asset.name, asset.file_path, asset.category)

    def _preview_lib_item(self):
        item = self.lib_list.currentItem()
        if item:
            asset = item.data(Qt.ItemDataRole.UserRole)
            self._preview_file(asset.file_path)

    def _delete_lib_item(self):
        item = self.lib_list.currentItem()
        if not item:
            return
        asset = item.data(Qt.ItemDataRole.UserRole)
        self.store.delete_audio_asset(asset.id)
        self._refresh_library()

    def _preview_file(self, path: str):
        if path and os.path.exists(path):
            self.media_player.setSource(QUrl.fromLocalFile(path))
            self.media_player.play()
            self.status_label.setText(f"Playing: {os.path.basename(path)}")

    def _stop_preview(self):
        self.media_player.stop()
        self.status_label.setText("Preview stopped.")

    def _suggest_scene_sfx(self):
        if not self._current_scene_id:
            return
        scene = self.store.get_scene(self._current_scene_id)
        if not scene:
            return
        suggestions = suggest_sfx_for_scene(f"{scene.title} {scene.prompt}")
        if not suggestions:
            QMessageBox.information(self, "SFX Suggestions", "No specific SFX keywords detected for this scene.")
            return
        QMessageBox.information(
            self,
            f"Suggested SFX for Scene {scene.scene_number}",
            "Recommended sound effects based on your scene prompt:\n\n"
            + "\n".join(f"• {s}" for s in suggestions)
            + "\n\nImport matching SFX files into your library and assign them to this scene.",
        )

    def _generate_music(self):
        if self._music_worker and self._music_worker.isRunning():
            return
        prompt = self.music_prompt_input.text().strip()
        if not prompt:
            self.status_label.setText("Enter a music prompt first.")
            return
        music_dir = Path(AUDIO_LIBRARY_DIR) / "music"
        music_dir.mkdir(parents=True, exist_ok=True)
        out_wav = str(music_dir / f"luna_score_{datetime.now().strftime('%Y%m%d_%H%M%S')}.wav")

        self.gen_music_btn.setEnabled(False)
        self.cancel_music_btn.setEnabled(True)
        self.status_label.setText("Preparing local music generation...")
        self._music_worker = MusicGenWorker(
            prompt=prompt,
            out_wav=out_wav,
            genre=self.genre_combo.currentText(),
            mood=self.mood_combo.currentText(),
            instrumentation=self.inst_input.text().strip(),
            duration_sec=float(self.music_dur_spin.value()),
        )
        self._music_worker.status_updated.connect(self._on_music_status)
        self._music_worker.finished.connect(self._on_music_finished)
        self._music_worker.start()

    def _cancel_music(self):
        if self._music_worker and self._music_worker.isRunning():
            self._music_worker.cancel()

    def _on_music_status(self, msg: str):
        self.status_label.setText(msg)
        self.status_changed.emit(msg)

    def _on_music_finished(self, res: MusicGenResult):
        self.gen_music_btn.setEnabled(True)
        self.cancel_music_btn.setEnabled(False)
        self.music_engine_lbl.setText(self._music_svc.status_summary())
        if res.success and os.path.exists(res.file_path):
            self.store.add_audio_asset(
                os.path.splitext(os.path.basename(res.file_path))[0],
                "music",
                res.file_path,
                res.duration,
            )
            self._refresh_library()
            self.bgm_input.setText(res.file_path)
            self._save_audio_config()
            self._preview_file(res.file_path)
            self.status_label.setText(f"Generated & assigned BGM ({res.duration:.1f}s)")
        else:
            self.status_label.setText(res.error or "Music generation failed.")

    def _preview_full_mix(self):
        if not self._current_project_id:
            self.status_label.setText("Select a project first.")
            return
        if self._mix_worker and self._mix_worker.isRunning():
            return
        self._save_audio_config()
        out_wav = os.path.join(tempfile.gettempdir(), f"luna_mix_preview_{self._current_project_id}.wav")
        cfg = RenderConfig(audio_only=True, include_audio=True, output_path=out_wav)
        self.preview_mix_btn.setEnabled(False)
        self.status_label.setText("Mixing project audio tracks for preview...")
        self._mix_worker = RenderWorker(self._current_project_id, cfg)
        self._mix_worker.finished.connect(self._on_mix_preview_finished)
        self._mix_worker.start()

    def _on_mix_preview_finished(self, res):
        self.preview_mix_btn.setEnabled(True)
        if res.success and os.path.exists(res.output_path):
            self._preview_file(res.output_path)
            self.status_label.setText(f"Playing full mixed soundtrack ({res.duration:.1f}s)")
        else:
            self.status_label.setText(res.error or "Could not build audio mix preview.")
