import os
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
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from services.video_studio_store import VideoStudioStore
from services.voiceover_service import (
    KOKORO_VOICES,
    NARRATION_PRESETS,
    VoiceoverResult,
    estimate_narration_duration,
)
from ui.worker import VoiceoverWorker


class VoiceoverTab(QWidget):
    """Voiceover & Narration studio supporting Kokoro ONNX, Coqui XTTS-v2, and Edge TTS."""

    status_changed = pyqtSignal(str)
    scenes_updated = pyqtSignal()

    def __init__(self, store: VideoStudioStore, parent=None):
        super().__init__(parent)
        self.store = store
        self._current_project_id: str | None = None
        self._current_scene_id: str | None = None
        self._worker: VoiceoverWorker | None = None
        self._current_audio_path: str = ""
        self._loading = False

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 10, 16, 10)
        root.setSpacing(10)

        # Top Bar: Project + Engine + Voice + Batch
        top_bar = QHBoxLayout()
        top_bar.setSpacing(8)

        top_bar.addWidget(QLabel("Project:"))
        self.project_combo = QComboBox()
        self.project_combo.setMinimumWidth(160)
        self.project_combo.currentIndexChanged.connect(self._on_project_changed)
        top_bar.addWidget(self.project_combo)

        top_bar.addWidget(QLabel("Engine:"))
        self.engine_combo = QComboBox()
        self.engine_combo.addItem("Kokoro ONNX (Local CPU)", "kokoro")
        self.engine_combo.addItem("Coqui XTTS-v2 (Voice Clone)", "xtts_v2")
        self.engine_combo.addItem("Edge TTS (Fallback)", "edge_tts")
        self.engine_combo.currentIndexChanged.connect(self._refresh_voices)
        top_bar.addWidget(self.engine_combo)

        top_bar.addWidget(QLabel("Voice:"))
        self.voice_combo = QComboBox()
        self.voice_combo.setMinimumWidth(180)
        top_bar.addWidget(self.voice_combo, 1)

        self.preview_voice_btn = QPushButton("Preview Voice")
        self.preview_voice_btn.setObjectName("secondaryBtn")
        self.preview_voice_btn.clicked.connect(self._preview_voice)
        top_bar.addWidget(self.preview_voice_btn)

        self.import_voice_btn = QPushButton("+ Clone Sample")
        self.import_voice_btn.setObjectName("secondaryBtn")
        self.import_voice_btn.setToolTip("Import an authorized .wav voice sample for XTTS-v2 cloning")
        self.import_voice_btn.clicked.connect(self._import_voice_sample)
        top_bar.addWidget(self.import_voice_btn)

        self.gen_all_btn = QPushButton("Generate All")
        self.gen_all_btn.setObjectName("sendBtn")
        self.gen_all_btn.clicked.connect(self._generate_all_scenes)
        top_bar.addWidget(self.gen_all_btn)

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setObjectName("secondaryBtn")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self._cancel_worker)
        top_bar.addWidget(self.cancel_btn)

        root.addLayout(top_bar)

        # Status + Progress
        self.status_label = QLabel("Select a project to edit scene voiceovers.")
        self.status_label.setStyleSheet("color: #9CA3AF; font-size: 9pt;")
        root.addWidget(self.status_label)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(5)
        root.addWidget(self.progress_bar)

        # Splitter: Left scene list, Right narration editor
        splitter = QSplitter(Qt.Orientation.Horizontal)

        left_card = QFrame()
        left_card.setObjectName("downloadCard")
        l_layout = QVBoxLayout(left_card)
        l_layout.setContentsMargins(10, 10, 10, 10)
        l_layout.setSpacing(6)

        lbl = QLabel("Scene Narrations")
        lbl.setStyleSheet("font-weight: 700; color: #F9FAFB;")
        l_layout.addWidget(lbl)

        self.scene_list = QListWidget()
        self.scene_list.setStyleSheet(
            "QListWidget { background-color: #0D101B; border: 1px solid #30344A; border-radius: 8px; }"
            "QListWidget::item { padding: 8px 10px; border-bottom: 1px solid #1E2235; color: #E5E7EB; }"
            "QListWidget::item:selected { background-color: #262142; color: #FFFFFF; border-left: 3px solid #A78BFA; }"
        )
        self.scene_list.currentItemChanged.connect(self._on_scene_selected)
        l_layout.addWidget(self.scene_list, 1)
        splitter.addWidget(left_card)

        # Right: Narration Editor
        right_card = QFrame()
        right_card.setObjectName("downloadCard")
        r_layout = QVBoxLayout(right_card)
        r_layout.setContentsMargins(12, 12, 12, 12)
        r_layout.setSpacing(8)

        hdr_row = QHBoxLayout()
        self.enable_chk = QCheckBox("Enable Narration for Scene")
        self.enable_chk.setChecked(True)
        self.enable_chk.toggled.connect(self._on_enable_toggled)
        hdr_row.addWidget(self.enable_chk)

        hdr_row.addStretch()

        self.timing_lbl = QLabel("Est: 0.0s / Scene: 0.0s")
        self.timing_lbl.setStyleSheet("color: #9CA3AF; font-size: 9pt;")
        hdr_row.addWidget(self.timing_lbl)

        self.extend_scene_btn = QPushButton("Extend Scene to Fit")
        self.extend_scene_btn.setObjectName("secondaryBtn")
        self.extend_scene_btn.setVisible(False)
        self.extend_scene_btn.clicked.connect(self._extend_scene_to_fit)
        hdr_row.addWidget(self.extend_scene_btn)
        r_layout.addLayout(hdr_row)

        self.script_input = QPlainTextEdit()
        self.script_input.setObjectName("chatInput")
        self.script_input.setPlaceholderText("Write or edit the narration script for this scene...")
        self.script_input.textChanged.connect(self._update_timing_label)
        r_layout.addWidget(self.script_input, 1)

        # Preset, Language, Speed
        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(8)

        ctrl_row.addWidget(QLabel("Preset:"))
        self.preset_combo = QComboBox()
        for p in NARRATION_PRESETS:
            self.preset_combo.addItem(p)
        self.preset_combo.currentTextChanged.connect(self._apply_preset)
        ctrl_row.addWidget(self.preset_combo)

        ctrl_row.addWidget(QLabel("Language:"))
        self.lang_combo = QComboBox()
        for code, label in [("en", "English"), ("es", "Spanish"), ("fr", "French"), ("de", "German"), ("ja", "Japanese")]:
            self.lang_combo.addItem(label, code)
        ctrl_row.addWidget(self.lang_combo)

        ctrl_row.addWidget(QLabel("Speed:"))
        self.speed_spin = QDoubleSpinBox()
        self.speed_spin.setRange(0.60, 1.60)
        self.speed_spin.setSingleStep(0.05)
        self.speed_spin.setValue(0.95)
        self.speed_spin.valueChanged.connect(self._update_timing_label)
        ctrl_row.addWidget(self.speed_spin)

        self.mp3_chk = QCheckBox("Also save MP3")
        ctrl_row.addWidget(self.mp3_chk)
        r_layout.addLayout(ctrl_row)

        self.pron_input = QLineEdit()
        self.pron_input.setObjectName("urlInput")
        self.pron_input.setPlaceholderText("Pronunciation overrides (optional, e.g. Luna=Loo-nah)")
        r_layout.addWidget(self.pron_input)

        # Audio Preview & Save/Generate Buttons
        act_row = QHBoxLayout()
        act_row.setSpacing(8)

        self.save_btn = QPushButton("Save Script")
        self.save_btn.setObjectName("secondaryBtn")
        self.save_btn.clicked.connect(self._save_scene_script)
        act_row.addWidget(self.save_btn)

        self.gen_one_btn = QPushButton("Generate Scene Voiceover")
        self.gen_one_btn.setObjectName("sendBtn")
        self.gen_one_btn.clicked.connect(self._generate_selected_scene)
        act_row.addWidget(self.gen_one_btn)

        self.play_btn = QPushButton("Play")
        self.play_btn.setObjectName("secondaryBtn")
        self.play_btn.setEnabled(False)
        self.play_btn.clicked.connect(self._toggle_playback)
        act_row.addWidget(self.play_btn)

        act_row.addStretch()
        r_layout.addLayout(act_row)

        splitter.addWidget(right_card)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 2)
        root.addWidget(splitter, 1)

        self.audio_output = QAudioOutput(self)
        self.media_player = QMediaPlayer(self)
        self.media_player.setAudioOutput(self.audio_output)
        self.media_player.playbackStateChanged.connect(self._on_playback_changed)

        self._refresh_voices()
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
        self.refresh_scenes()

    def _on_project_changed(self):
        self._current_project_id = self.project_combo.currentData()
        self._current_scene_id = None
        self.refresh_scenes()

    def _refresh_voices(self):
        engine = self.engine_combo.currentData()
        self.voice_combo.clear()

        if engine == "kokoro":
            for vid, label, _lang, _gender in KOKORO_VOICES:
                self.voice_combo.addItem(label, {"voice_id": vid, "sample_path": ""})
        elif engine == "edge_tts":
            for vid, label in [
                ("en-US-JennyNeural", "Jenny (US Female)"),
                ("en-US-GuyNeural", "Guy (US Male)"),
                ("en-GB-SoniaNeural", "Sonia (UK Female)"),
                ("en-GB-RyanNeural", "Ryan (UK Male)"),
            ]:
                self.voice_combo.addItem(label, {"voice_id": vid, "sample_path": ""})

        for prof in self.store.list_voice_profiles(engine=engine):
            if engine == "kokoro" and any(v[0] == prof.voice_id for v in KOKORO_VOICES):
                continue
            self.voice_combo.addItem(
                f"{prof.name} ({prof.language})",
                {"voice_id": prof.voice_id, "sample_path": prof.sample_path},
            )

        if self.voice_combo.count() == 0:
            self.voice_combo.addItem("(Import a .wav voice sample)", {"voice_id": "", "sample_path": ""})

    def _import_voice_sample(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Voice Reference (.wav)", "", "Audio Files (*.wav *.mp3 *.flac)"
        )
        if not path:
            return
        auth = QMessageBox.question(
            self,
            "Voice Cloning Authorization",
            "Confirm that you own this voice or have explicit authorization from the speaker to clone it.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if auth != QMessageBox.StandardButton.Yes:
            return
        name, ok = QInputDialog.getText(
            self, "Voice Profile Name", "Name for this voice profile:", text=os.path.splitext(os.path.basename(path))[0]
        )
        if ok and name.strip():
            self.store.add_voice_profile(
                name=name.strip(),
                engine="xtts_v2",
                sample_path=path,
                language=self.lang_combo.currentData(),
                authorized=True,
            )
            idx = self.engine_combo.findData("xtts_v2")
            if idx >= 0:
                self.engine_combo.setCurrentIndex(idx)
            self._refresh_voices()
            self.status_label.setText(f"Added voice profile: {name.strip()}")

    def refresh_scenes(self, select_scene_id: str | None = None):
        target_sid = select_scene_id or self._current_scene_id
        self.scene_list.blockSignals(True)
        self.scene_list.clear()

        if not self._current_project_id:
            self.scene_list.blockSignals(False)
            self._load_scene(None)
            return

        scenes = self.store.list_scenes(self._current_project_id)
        sel_row = 0 if scenes else -1
        for i, s in enumerate(scenes):
            vo_state = f"VO {s.narration_duration:.1f}s" if s.narration_audio_path and os.path.exists(s.narration_audio_path) else "No audio"
            off = " [Muted]" if not s.narration_enabled else ""
            item = QListWidgetItem(f"#{s.scene_number} {s.title} ({s.duration:.1f}s) · {vo_state}{off}")
            item.setData(Qt.ItemDataRole.UserRole, s.id)
            self.scene_list.addItem(item)
            if s.id == target_sid:
                sel_row = i

        self.scene_list.blockSignals(False)
        if sel_row >= 0:
            self.scene_list.setCurrentRow(sel_row)
            self._load_scene(scenes[sel_row].id)
        else:
            self._load_scene(None)

    def _on_scene_selected(self, current: QListWidgetItem | None, _prev):
        sid = current.data(Qt.ItemDataRole.UserRole) if current else None
        self._load_scene(sid)

    def _load_scene(self, scene_id: str | None):
        self._loading = True
        self._current_scene_id = scene_id
        scene = self.store.get_scene(scene_id) if scene_id else None

        has_scene = scene is not None
        for w in (self.enable_chk, self.script_input, self.save_btn, self.gen_one_btn):
            w.setEnabled(has_scene)

        if not scene:
            self.media_player.stop()
            self.play_btn.setEnabled(False)
            self.script_input.clear()
            self.timing_lbl.setText("Est: 0.0s / Scene: 0.0s")
            self.extend_scene_btn.setVisible(False)
            self._loading = False
            return

        self.enable_chk.setChecked(scene.narration_enabled)
        self.script_input.setPlainText(scene.voiceover_text)
        self.speed_spin.setValue(scene.narration_speed or 0.95)

        if scene.narration_audio_path and os.path.exists(scene.narration_audio_path):
            self._current_audio_path = scene.narration_audio_path
            self.media_player.setSource(QUrl.fromLocalFile(scene.narration_audio_path))
            self.play_btn.setEnabled(True)
        else:
            self._current_audio_path = ""
            self.media_player.stop()
            self.play_btn.setEnabled(False)

        self._loading = False
        self._update_timing_label()

    def _apply_preset(self, preset_name: str):
        cfg = NARRATION_PRESETS.get(preset_name)
        if cfg:
            self.speed_spin.setValue(cfg["speed"])

    def _update_timing_label(self):
        if self._loading or not self._current_scene_id:
            return
        scene = self.store.get_scene(self._current_scene_id)
        if not scene:
            return
        est = estimate_narration_duration(self.script_input.toPlainText(), self.speed_spin.value())
        actual = scene.narration_duration
        used = actual if actual > 0 else est
        exceeds = used > scene.duration
        self.extend_scene_btn.setVisible(exceeds)
        if exceeds:
            self.timing_lbl.setStyleSheet("color: #FBBF24; font-weight: 600; font-size: 9pt;")
            self.timing_lbl.setText(f"Narration {used:.1f}s exceeds Scene {scene.duration:.1f}s")
        else:
            self.timing_lbl.setStyleSheet("color: #9CA3AF; font-size: 9pt;")
            self.timing_lbl.setText(f"Est: {est:.1f}s / Scene: {scene.duration:.1f}s")

    def _on_enable_toggled(self, checked: bool):
        if self._loading or not self._current_scene_id:
            return
        self.store.update_scene(self._current_scene_id, narration_enabled=checked)
        self.refresh_scenes(select_scene_id=self._current_scene_id)

    def _extend_scene_to_fit(self):
        if not self._current_scene_id:
            return
        scene = self.store.get_scene(self._current_scene_id)
        if not scene:
            return
        target_dur = max(
            scene.duration,
            scene.narration_duration or estimate_narration_duration(self.script_input.toPlainText(), self.speed_spin.value()),
        ) + 0.5
        new_frames = int(round(target_dur * scene.fps))
        # Wan / LTX work best with 4k+1 frames
        new_frames = max(9, ((new_frames - 1) // 4) * 4 + 1)
        self.store.update_scene(self._current_scene_id, frame_count=new_frames)
        self.refresh_scenes(select_scene_id=self._current_scene_id)
        self.scenes_updated.emit()
        self.status_label.setText(f"Extended Scene {scene.scene_number} to {new_frames} frames ({new_frames / scene.fps:.1f}s).")

    def _save_scene_script(self):
        if not self._current_scene_id:
            return
        self.store.update_scene(
            self._current_scene_id,
            voiceover_text=self.script_input.toPlainText().strip(),
            narration_speed=self.speed_spin.value(),
        )
        self.refresh_scenes(select_scene_id=self._current_scene_id)
        self.scenes_updated.emit()
        self.status_label.setText("Narration script saved.")

    def _preview_voice(self):
        preview_wav = os.path.join(tempfile.gettempdir(), "luna_voice_preview.wav")
        sample_text = "This is a preview of your selected voice for Luna Video Studio."
        self._run_tasks([{"scene_id": "", "text": sample_text, "out_wav": preview_wav, "scene_duration": 0.0}])

    def _generate_selected_scene(self):
        if not self._current_project_id or not self._current_scene_id:
            return
        self._save_scene_script()
        proj = self.store.get_project(self._current_project_id)
        scene = self.store.get_scene(self._current_scene_id)
        if not proj or not scene:
            return
        out_wav = str(self.store.scene_dir(proj, scene.scene_number) / "narration.wav")
        self._run_tasks([{
            "scene_id": scene.id,
            "text": scene.voiceover_text,
            "out_wav": out_wav,
            "scene_duration": scene.duration,
        }])

    def _generate_all_scenes(self):
        if not self._current_project_id:
            return
        self._save_scene_script()
        proj = self.store.get_project(self._current_project_id)
        scenes = self.store.list_scenes(self._current_project_id)
        tasks = []
        for s in scenes:
            if s.narration_enabled and s.voiceover_text.strip():
                tasks.append({
                    "scene_id": s.id,
                    "text": s.voiceover_text,
                    "out_wav": str(self.store.scene_dir(proj, s.scene_number) / "narration.wav"),
                    "scene_duration": s.duration,
                })
        if not tasks:
            self.status_label.setText("No enabled scenes with narration text.")
            return
        self._run_tasks(tasks)

    def _run_tasks(self, tasks: list[dict]):
        if self._worker and self._worker.isRunning():
            return
        voice_data = self.voice_combo.currentData() or {}
        self.media_player.stop()
        self.gen_all_btn.setEnabled(False)
        self.gen_one_btn.setEnabled(False)
        self.preview_voice_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self.progress_bar.setRange(0, 0)

        self._worker = VoiceoverWorker(
            tasks=tasks,
            engine=self.engine_combo.currentData(),
            voice_id=voice_data.get("voice_id", ""),
            sample_path=voice_data.get("sample_path", ""),
            language=self.lang_combo.currentData(),
            speed=self.speed_spin.value(),
            pronunciation_overrides=self.pron_input.text().strip(),
            export_mp3=self.mp3_chk.isChecked(),
        )
        self._worker.status_updated.connect(self._on_status)
        self._worker.scene_finished.connect(self._on_task_finished)
        self._worker.finished.connect(self._on_batch_finished)
        self._worker.start()

    def _cancel_worker(self):
        if self._worker and self._worker.isRunning():
            self._worker.cancel()

    def _on_status(self, msg: str):
        self.status_label.setText(msg)
        self.status_changed.emit(msg)

    def _on_task_finished(self, sid: str, res: VoiceoverResult):
        if not sid and res.success and os.path.exists(res.file_path):
            self._current_audio_path = res.file_path
            self.media_player.setSource(QUrl.fromLocalFile(res.file_path))
            self.media_player.play()
            self.play_btn.setEnabled(True)
            self.status_label.setText(f"Preview ready ({res.duration:.1f}s)")
        elif sid:
            self.refresh_scenes(select_scene_id=sid)
            self.scenes_updated.emit()
            if not res.success:
                self.status_label.setText(res.error or "Narration failed.")
            elif res.exceeds_scene:
                self.status_label.setText(
                    f"Warning: Narration ({res.duration:.1f}s) exceeds scene ({res.scene_duration:.1f}s). Click 'Extend Scene to Fit' or shorten script."
                )

    def _on_batch_finished(self, ok_count: int, fail_count: int):
        self.gen_all_btn.setEnabled(True)
        self.gen_one_btn.setEnabled(self._current_scene_id is not None)
        self.preview_voice_btn.setEnabled(True)
        self.cancel_btn.setEnabled(False)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100 if fail_count == 0 else 0)
        if fail_count > 0 and ok_count == 0:
            return
        self.status_label.setText(f"Voiceover finished: {ok_count} succeeded, {fail_count} failed.")

    def _toggle_playback(self):
        if self.media_player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.media_player.pause()
        else:
            self.media_player.play()

    def _on_playback_changed(self, state):
        self.play_btn.setText("Pause" if state == QMediaPlayer.PlaybackState.PlayingState else "Play")
