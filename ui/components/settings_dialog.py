import json
from pathlib import Path
from utils.paths import get_config_path, resource_path
from PyQt6.QtCore import QSettings, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QComboBox,
    QDialogButtonBox, QLabel, QTabWidget, QWidget, QPushButton,
    QLineEdit, QTextEdit, QListWidget, QListWidgetItem, QGroupBox,
    QScrollArea, QCheckBox, QDoubleSpinBox, QMessageBox, QMenu, QWidgetAction
)
import sounddevice as sd

from audio.wake_word_config import STATUS_READY, load_wake_word_config

from services.google_auth import get_auth_status, sign_out, sync_google_profile_to_memory
from services.media_auth import (
    count_cached_cookies,
    load_media_credentials,
    open_interactive_login,
    save_media_credentials,
    sync_cookies_from_profile,
)
from ui.worker import GoogleAuthWorker


CONVERSATION_MODELS = [
    "huihui_ai/qwen2.5-abliterate:7b",
    "dolphin-llama3:8b",
    "huihui_ai/qwen2.5-abliterate:3b",
]


class VoiceProfileSelector(QWidget):
    """
    Voice profile dropdown with an individual ▶/■ audition button beside each voice.
    Auditioning previews a voice without changing the active selection, prevents
    overlapping samples, and stops playback when the menu closes.
    """

    selection_changed = pyqtSignal(str)
    _audition_state_changed = pyqtSignal(str, str)  # profile_id, state (loading|playing|idle|error)

    def __init__(self, voice_mgr, parent=None):
        super().__init__(parent)
        self._voice_mgr = voice_mgr
        self._items: list[tuple[str, str]] = []  # (label, data)
        self._current_index = -1
        self._tts = None
        self._playing_pid = ""
        self._play_buttons: dict[str, QPushButton] = {}
        self._status_labels: dict[str, QLabel] = {}

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.trigger_btn = QPushButton("Select Voice ▾")
        self.trigger_btn.setObjectName("modelSelectorBtn")
        self.trigger_btn.setStyleSheet("text-align: left; padding: 6px 12px;")
        self.trigger_btn.clicked.connect(self._open_menu)
        lay.addWidget(self.trigger_btn, 1)

        self._menu = QMenu(self)
        self._menu.aboutToHide.connect(self.stop_audition)
        self._audition_state_changed.connect(self._on_audition_state_ui)

    def addItem(self, label: str, data: str = ""):
        self._items.append((label, data))
        if self._current_index < 0:
            self.setCurrentIndex(0)

    def count(self) -> int:
        return len(self._items)

    def itemData(self, idx: int):
        if 0 <= idx < len(self._items):
            return self._items[idx][1]
        return None

    def findData(self, data: str) -> int:
        for i, (_lbl, d) in enumerate(self._items):
            if d == data:
                return i
        return -1

    def setCurrentIndex(self, idx: int):
        if 0 <= idx < len(self._items):
            self._current_index = idx
            self.trigger_btn.setText(f"{self._items[idx][0]}  ▾")

    def currentData(self) -> str:
        if 0 <= self._current_index < len(self._items):
            return self._items[self._current_index][1]
        return ""

    def currentText(self) -> str:
        if 0 <= self._current_index < len(self._items):
            return self._items[self._current_index][0]
        return ""

    def _ensure_tts(self):
        if self._tts is None:
            from audio.tts import TextToSpeech
            self._tts = TextToSpeech(profile_manager=self._voice_mgr)
        return self._tts

    def stop_audition(self):
        if self._tts is not None:
            self._tts.stop_audition()
        self._playing_pid = ""
        for pid, btn in self._play_buttons.items():
            btn.setText("▶")
            lbl = self._status_labels.get(pid)
            if lbl is not None:
                lbl.setText("")

    def _open_menu(self):
        self._menu.clear()
        self._play_buttons.clear()
        self._status_labels.clear()

        for idx, (label, data) in enumerate(self._items):
            pid = data.replace("profile:", "", 1) if data.startswith("profile:") else data
            row_w = QWidget()
            rl = QHBoxLayout(row_w)
            rl.setContentsMargins(8, 4, 8, 4)
            rl.setSpacing(8)

            prefix = "✓ " if idx == self._current_index else "   "
            sel_btn = QPushButton(f"{prefix}{label}")
            sel_btn.setStyleSheet(
                "QPushButton { background: transparent; color: #F4F3FA; border: none; text-align: left; padding: 4px 6px; }"
                "QPushButton:hover { background-color: #252040; border-radius: 6px; }"
            )
            sel_btn.clicked.connect(lambda _, i=idx, d=data: self._select_item(i, d))
            rl.addWidget(sel_btn, 1)

            st_lbl = QLabel("")
            st_lbl.setStyleSheet("color: #A6A8BC; font-size: 8pt; background: transparent;")
            self._status_labels[pid] = st_lbl
            rl.addWidget(st_lbl)

            play_btn = QPushButton("▶")
            play_btn.setFixedSize(30, 26)
            play_btn.setToolTip(f"Audition {label}")
            play_btn.setStyleSheet(
                "QPushButton { background-color: #20253A; color: #C4B5FD; border: 1px solid #30344A; "
                "border-radius: 6px; padding: 0px; min-width: 30px; min-height: 26px; font-size: 10pt; }"
                "QPushButton:hover { background-color: #A78BFA; color: #080A12; }"
            )
            play_btn.clicked.connect(lambda _, p=pid: self.audition_voice(p))
            self._play_buttons[pid] = play_btn
            rl.addWidget(play_btn)

            act = QWidgetAction(self._menu)
            act.setDefaultWidget(row_w)
            self._menu.addAction(act)

        self._menu.setMinimumWidth(max(340, self.width()))
        self._menu.exec(self.trigger_btn.mapToGlobal(self.trigger_btn.rect().bottomLeft()))

    def _select_item(self, idx: int, data: str):
        self.setCurrentIndex(idx)
        self._menu.close()
        self.selection_changed.emit(data)

    def audition_voice(self, profile_id: str):
        if self._playing_pid == profile_id:
            self.stop_audition()
            return
        self.stop_audition()
        self._playing_pid = profile_id
        try:
            tts = self._ensure_tts()
            tts.audition_profile(
                profile_id,
                on_state=lambda st, pid=profile_id: self._audition_state_changed.emit(pid, st),
            )
        except Exception:
            self._audition_state_changed.emit(profile_id, "error")

    def _on_audition_state_ui(self, pid: str, state: str):
        btn = self._play_buttons.get(pid)
        lbl = self._status_labels.get(pid)
        if state == "loading":
            if btn:
                btn.setText("⏳")
            if lbl:
                lbl.setText("Loading...")
        elif state == "playing":
            if btn:
                btn.setText("■")
            if lbl:
                lbl.setText("Playing")
        else:
            if btn:
                btn.setText("▶")
            if lbl:
                lbl.setText("Error" if state == "error" else "")
            if self._playing_pid == pid:
                self._playing_pid = ""


class SettingsDialog(QDialog):
    """
    In-app settings for Voice & Model, Google Account OAuth, and User Profile & Memory.
    """

    def __init__(
        self,
        current_voice: str,
        current_device,
        use_cloning: bool = True,
        voice_sample: str = "audio/voices/Starling.wav",
        memory_store=None,
        embedded: bool = False,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Luna Settings")
        if not embedded:
            self.setMinimumSize(520, 500)
        self.memory_store = memory_store
        self._embedded = embedded
        self._auth_worker = None

        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)

        # ---- Tab 1: General & Voice ----
        voice_tab = QWidget()
        form = QFormLayout(voice_tab)

        from audio.voice_profiles import VoiceProfileManager
        self._voice_mgr = VoiceProfileManager()
        self.voice_combo = VoiceProfileSelector(self._voice_mgr, parent=self)
        for prof in self._voice_mgr.list_profiles():
            self.voice_combo.addItem(prof.name, f"profile:{prof.id}")

        idx = self.voice_combo.findData(current_voice)
        if idx < 0 and voice_sample:
            target_data = f"clone:{Path(voice_sample).as_posix()}"
            idx = self.voice_combo.findData(target_data)
        if idx >= 0:
            self.voice_combo.setCurrentIndex(idx)

        form.addRow(QLabel("TTS Voice Profile:"), self.voice_combo)

        self.mic_combo = QComboBox()
        self.mic_combo.addItem("System Default", None)
        self._initial_device = current_device
        if not embedded:
            self._populate_mic_devices()
        else:
            from PyQt6.QtCore import QTimer
            QTimer.singleShot(400, self._populate_mic_devices)
        form.addRow(QLabel("Microphone:"), self.mic_combo)

        self.stt_lang_combo = QComboBox()
        for label, code in (
            ("English (en)", "en"),
            ("Auto-detect", "auto"),
            ("Hindi (hi)", "hi"),
            ("Spanish (es)", "es"),
            ("French (fr)", "fr"),
            ("German (de)", "de"),
            ("Japanese (ja)", "ja"),
        ):
            self.stt_lang_combo.addItem(label, code)
        saved_lang = QSettings("Luna", "VoiceSettings").value("stt_language", "en", type=str) or "en"
        lang_idx = self.stt_lang_combo.findData(saved_lang)
        if lang_idx >= 0:
            self.stt_lang_combo.setCurrentIndex(lang_idx)
        form.addRow(QLabel("Speech Language (STT):"), self.stt_lang_combo)

        self.model_combo = QComboBox()
        self.model_combo.addItems(CONVERSATION_MODELS)
        cfg_path = get_config_path("config/model_config.json")
        if cfg_path.exists():
            try:
                cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                cur_mod = cfg.get("routing", {}).get("conversation", {}).get("model", "")
                if cur_mod and cur_mod not in CONVERSATION_MODELS:
                    self.model_combo.addItem(cur_mod)
                if cur_mod:
                    self.model_combo.setCurrentText(cur_mod)
            except Exception:
                pass
        form.addRow(QLabel("Conversation Model:"), self.model_combo)

        # ---- Wake Word Detection & Multi-Alias Controls ----
        self._wake_cfg = load_wake_word_config()
        ww_group = QGroupBox("Wake Word Detection")
        ww_form = QFormLayout(ww_group)

        self.ww_enabled_chk = QCheckBox("Enable always-on wake-word detection")
        self.ww_enabled_chk.setChecked(self._wake_cfg.enabled)
        ww_form.addRow(self.ww_enabled_chk)

        self.ww_autostart_chk = QCheckBox("Start wake-word listening automatically on launch")
        self.ww_autostart_chk.setChecked(self._wake_cfg.auto_start)
        ww_form.addRow(self.ww_autostart_chk)

        self.ww_engine_combo = QComboBox()
        self.ww_engine_combo.addItem("sherpa-onnx (Plug & Play, Offline)", "sherpa_onnx")
        self.ww_engine_combo.addItem("openWakeWord (Custom ONNX Models)", "openwakeword")
        eng_idx = self.ww_engine_combo.findData(self._wake_cfg.engine)
        if eng_idx >= 0:
            self.ww_engine_combo.setCurrentIndex(eng_idx)
        self.ww_engine_combo.currentIndexChanged.connect(self._on_ww_engine_changed)
        ww_form.addRow(QLabel("Wake Word Engine:"), self.ww_engine_combo)

        self.ww_primary_combo = QComboBox()
        for a in self._wake_cfg.aliases:
            self.ww_primary_combo.addItem(a.phrase, a.phrase)
        p_idx = self.ww_primary_combo.findData(self._wake_cfg.primary_phrase)
        if p_idx >= 0:
            self.ww_primary_combo.setCurrentIndex(p_idx)
        ww_form.addRow(QLabel("Primary Wake Phrase:"), self.ww_primary_combo)

        self.ww_sensitivity_spin = QDoubleSpinBox()
        self.ww_sensitivity_spin.setRange(0.10, 0.95)
        self.ww_sensitivity_spin.setSingleStep(0.05)
        self.ww_sensitivity_spin.setDecimals(2)
        self.ww_sensitivity_spin.setValue(float(self._wake_cfg.initial_threshold))
        ww_form.addRow(QLabel("Detection Threshold:"), self.ww_sensitivity_spin)

        self.ww_verify_chk = QCheckBox("Enable Stage 2 secondary verification")
        self.ww_verify_chk.setChecked(self._wake_cfg.verification_enabled)
        ww_form.addRow(self.ww_verify_chk)

        self.ww_cooldown_spin = QDoubleSpinBox()
        self.ww_cooldown_spin.setRange(0.2, 10.0)
        self.ww_cooldown_spin.setSingleStep(0.5)
        self.ww_cooldown_spin.setDecimals(1)
        self.ww_cooldown_spin.setValue(float(self._wake_cfg.cooldown_sec))
        ww_form.addRow(QLabel("Cooldown (seconds):"), self.ww_cooldown_spin)

        alias_group = QGroupBox("Wake Word Aliases")
        alias_layout = QVBoxLayout(alias_group)
        self.ww_alias_list = QListWidget()
        self.ww_alias_list.setMinimumHeight(130)
        self._populate_alias_list()
        alias_layout.addWidget(self.ww_alias_list)

        add_row = QHBoxLayout()
        self.ww_custom_input = QLineEdit()
        self.ww_custom_input.setPlaceholderText("Add custom wake phrase...")
        self.ww_add_btn = QPushButton("Add")
        self.ww_add_btn.clicked.connect(self._add_custom_alias)
        self.ww_remove_btn = QPushButton("Remove")
        self.ww_remove_btn.clicked.connect(self._remove_selected_alias)
        add_row.addWidget(self.ww_custom_input, 1)
        add_row.addWidget(self.ww_add_btn)
        add_row.addWidget(self.ww_remove_btn)
        self.ww_test_btn = QPushButton("Test Phrase")
        self.ww_test_btn.setToolTip("Record 2.5s from the selected microphone and test the selected phrase")
        self.ww_test_btn.clicked.connect(self._test_selected_phrase)
        add_row.addWidget(self.ww_test_btn)
        alias_layout.addLayout(add_row)
        self.ww_status_label = QLabel("")
        alias_layout.addWidget(self.ww_status_label)

        self.voice_tab = voice_tab
        self.ww_group = ww_group
        self.alias_group = alias_group
        voice_scroll = QScrollArea()
        voice_scroll.setWidgetResizable(True)
        voice_container = QWidget()
        vc_layout = QVBoxLayout(voice_container)
        vc_layout.addWidget(voice_tab)
        vc_layout.addWidget(ww_group)
        vc_layout.addWidget(alias_group)
        voice_scroll.setWidget(voice_container)
        self.voice_scroll = voice_scroll
        self.tabs.addTab(voice_scroll, "General & Voice")

        # ---- Tab 2: Google Account ----
        google_tab = QWidget()
        self.google_tab = google_tab
        g_layout = QVBoxLayout(google_tab)

        g_box = QGroupBox("Google Workspace Connection (Calendar, Gmail, Drive, Tasks)")
        gb_layout = QVBoxLayout(g_box)

        self.google_status_label = QLabel("Checking status...")
        self.google_status_label.setWordWrap(True)
        gb_layout.addWidget(self.google_status_label)

        g_btn_row = QHBoxLayout()
        self.google_signin_btn = QPushButton("Sign in with Google")
        self.google_signin_btn.clicked.connect(self._start_google_signin)
        self.google_signout_btn = QPushButton("Sign Out")
        self.google_signout_btn.clicked.connect(self._handle_google_signout)

        g_btn_row.addWidget(self.google_signin_btn)
        g_btn_row.addWidget(self.google_signout_btn)
        gb_layout.addLayout(g_btn_row)

        g_layout.addWidget(g_box)
        g_layout.addStretch()
        self.tabs.addTab(google_tab, "Google Account")
        self._refresh_google_status()

        # ---- Tab 3: User Profile & Memory ----
        profile_tab = QWidget()
        p_layout = QVBoxLayout(profile_tab)

        p_form = QFormLayout()
        self.profile_inputs = {
            "name": QLineEdit(),
            "nickname": QLineEdit(),
            "email": QLineEdit(),
            "role": QLineEdit(),
            "response_style": QLineEdit(),
            "goals": QLineEdit(),
            "working_hours": QLineEdit(),
        }
        self.profile_inputs["name"].setPlaceholderText("Auto-filled from Google or enter your full name")
        self.profile_inputs["nickname"].setPlaceholderText("What Luna should call you (e.g., Arya)")
        self.profile_inputs["email"].setPlaceholderText("Auto-filled from Google or enter your email")
        self.profile_inputs["role"].setPlaceholderText("e.g., Software Engineer / Student")
        self.profile_inputs["response_style"].setPlaceholderText("e.g., Concise, direct, technical")
        self.profile_inputs["goals"].setPlaceholderText("e.g., Ship Luna v2, stay consistent")
        self.profile_inputs["working_hours"].setPlaceholderText("e.g., 9am - 6pm IST")

        p_form.addRow("Name:", self.profile_inputs["name"])
        p_form.addRow("Nickname:", self.profile_inputs["nickname"])
        p_form.addRow("Email:", self.profile_inputs["email"])
        p_form.addRow("Role / Occupation:", self.profile_inputs["role"])
        p_form.addRow("Preferred Style / Tone:", self.profile_inputs["response_style"])
        p_form.addRow("Key Goals:", self.profile_inputs["goals"])
        p_form.addRow("Working Hours / TZ:", self.profile_inputs["working_hours"])

        self.custom_instructions_edit = QTextEdit()
        self.custom_instructions_edit.setPlaceholderText(
            "Custom instructions for how Luna should respond and work with you..."
        )
        self.custom_instructions_edit.setMaximumHeight(75)
        p_form.addRow("Custom Instructions:", self.custom_instructions_edit)
        p_layout.addLayout(p_form)

        facts_group = QGroupBox("Learned Memory & Facts")
        fg_layout = QVBoxLayout(facts_group)

        self.facts_list = QListWidget()
        fg_layout.addWidget(self.facts_list)

        fact_edit_row = QHBoxLayout()
        self.fact_key_input = QLineEdit()
        self.fact_key_input.setPlaceholderText("Fact key (e.g., editor)")
        self.fact_val_input = QLineEdit()
        self.fact_val_input.setPlaceholderText("Value (e.g., VS Code)")
        self.fact_add_btn = QPushButton("Save Fact")
        self.fact_add_btn.clicked.connect(self._save_fact)
        self.fact_del_btn = QPushButton("Delete Selected")
        self.fact_del_btn.clicked.connect(self._delete_selected_fact)

        fact_edit_row.addWidget(self.fact_key_input, 1)
        fact_edit_row.addWidget(self.fact_val_input, 2)
        fact_edit_row.addWidget(self.fact_add_btn)
        fact_edit_row.addWidget(self.fact_del_btn)
        fg_layout.addLayout(fact_edit_row)
        p_layout.addWidget(facts_group)

        self.profile_tab = profile_tab
        self.tabs.addTab(profile_tab, "User Profile & Memory")
        self._load_profile_and_facts()

        # ---- Tab 4: Media Accounts & Cookies ----
        media_tab = QWidget()
        m_scroll = QScrollArea()
        m_scroll.setWidgetResizable(True)
        m_inner = QWidget()
        m_layout = QVBoxLayout(m_inner)

        browser_group = QGroupBox("Persistent Browser Session & Cookies")
        bg_layout = QVBoxLayout(browser_group)

        b_row = QHBoxLayout()
        b_row.addWidget(QLabel("Preferred Browser:"))
        self.media_browser_combo = QComboBox()
        for b in ("None", "Brave", "Chrome", "Edge", "Firefox"):
            self.media_browser_combo.addItem(b)
        m_settings = QSettings("Luna", "MediaDownloader")
        saved_b = m_settings.value("cookies_browser", "None", type=str)
        b_idx = self.media_browser_combo.findText(saved_b)
        if b_idx >= 0:
            self.media_browser_combo.setCurrentIndex(b_idx)
        b_row.addWidget(self.media_browser_combo)
        b_row.addStretch()
        bg_layout.addLayout(b_row)

        self.media_cookie_status = QLabel("")
        self.media_cookie_status.setStyleSheet("color: #9CA3AF; font-size: 9pt;")
        self._refresh_media_cookie_status()
        bg_layout.addWidget(self.media_cookie_status)

        login_btn_row = QHBoxLayout()
        for label, plat_key in (
            ("Sign in: Threads", "threads"),
            ("Instagram", "instagram"),
            ("Reddit", "reddit"),
            ("X", "x"),
            ("Facebook", "facebook"),
        ):
            btn = QPushButton(label)
            btn.clicked.connect(lambda _, pk=plat_key: self._launch_media_login(pk))
            login_btn_row.addWidget(btn)
        sync_btn = QPushButton("Sync Cookies")
        sync_btn.clicked.connect(self._sync_media_cookies)
        login_btn_row.addWidget(sync_btn)
        bg_layout.addLayout(login_btn_row)
        m_layout.addWidget(browser_group)

        creds_group = QGroupBox("Saved Platform Credentials (Optional — Auto-Login in Backend)")
        cg_layout = QFormLayout(creds_group)
        saved_creds = load_media_credentials()
        self.media_cred_inputs = {}
        for key, label in (
            ("meta", "Instagram / Threads"),
            ("reddit", "Reddit"),
            ("x", "X (Twitter)"),
            ("facebook", "Facebook"),
        ):
            u_edit = QLineEdit()
            u_edit.setPlaceholderText(f"{label} username or email")
            p_edit = QLineEdit()
            p_edit.setEchoMode(QLineEdit.EchoMode.Password)
            p_edit.setPlaceholderText("Password (stored locally in core/state/)")
            entry = saved_creds.get(key) or {}
            u_edit.setText(entry.get("username", ""))
            p_edit.setText(entry.get("password", ""))
            self.media_cred_inputs[key] = (u_edit, p_edit)
            row_w = QWidget()
            row_l = QHBoxLayout(row_w)
            row_l.setContentsMargins(0, 0, 0, 0)
            row_l.addWidget(u_edit)
            row_l.addWidget(p_edit)
            cg_layout.addRow(f"{label}:", row_w)
        m_layout.addWidget(creds_group)
        m_layout.addStretch()

        m_scroll.setWidget(m_inner)
        mt_outer = QVBoxLayout(media_tab)
        mt_outer.setContentsMargins(0, 0, 0, 0)
        mt_outer.addWidget(m_scroll)
        self.media_tab = media_tab
        self.tabs.addTab(media_tab, "Media Accounts")

        # ---- Dialog Buttons ----
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._on_save)
        buttons.rejected.connect(self.reject)
        self.buttons = buttons
        if embedded:
            buttons.hide()
        layout.addWidget(buttons)

    def _populate_mic_devices(self):
        try:
            for dev_idx, dev in enumerate(sd.query_devices()):
                if dev.get("max_input_channels", 0) > 0:
                    if self.mic_combo.findData(dev_idx) < 0:
                        self.mic_combo.addItem(f"{dev_idx}: {dev['name']}", dev_idx)
        except Exception:
            pass
        if self._initial_device is not None:
            pos = self.mic_combo.findData(self._initial_device)
            if pos >= 0:
                self.mic_combo.setCurrentIndex(pos)

    def _refresh_google_status(self, status: dict = None):
        status = status or get_auth_status()
        connected = status.get("connected", False)
        if connected:
            name = status.get("name", "")
            email = status.get("email", "")
            who = f"{name} <{email}>" if name and email and name != email else (email or name or "Connected")
            self.google_status_label.setText(f"Connected as: {who}")
            self.google_signin_btn.setEnabled(False)
            self.google_signout_btn.setEnabled(True)
        else:
            err = status.get("error") or "Not signed in."
            self.google_status_label.setText(f"Disconnected — {err}")
            self.google_signin_btn.setEnabled(True)
            self.google_signout_btn.setEnabled(False)

    def _start_google_signin(self):
        self.google_signin_btn.setEnabled(False)
        self.google_signout_btn.setEnabled(False)
        self.google_status_label.setText("Opening browser for Google sign-in...")

        self._auth_worker = GoogleAuthWorker()
        self._auth_worker.finished.connect(self._on_google_signin_finished)
        self._auth_worker.start()

    def _on_google_signin_finished(self, status: dict):
        self._refresh_google_status(status)
        if status.get("connected") and self.memory_store is not None:
            sync_google_profile_to_memory(self.memory_store, status=status, overwrite=True)
            self._load_profile_and_facts()

    def _handle_google_signout(self):
        status = sign_out()
        self._refresh_google_status(status)

    def _load_profile_and_facts(self):
        if self.memory_store is None:
            return
        sync_google_profile_to_memory(self.memory_store, overwrite=False)
        profile = self.memory_store.get_profile()
        for key, widget in self.profile_inputs.items():
            widget.setText(profile.get(key, ""))
        self.custom_instructions_edit.setPlainText(profile.get("custom_instructions", ""))
        self._refresh_facts_list()

    def _refresh_facts_list(self):
        self.facts_list.clear()
        if self.memory_store is None:
            return
        for fact in self.memory_store.get_facts_detailed():
            label = f"{fact['key']} = {fact['value']}  [{fact['category']} | {fact['source']}]"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, fact["key"])
            self.facts_list.addItem(item)

    def _save_fact(self):
        if self.memory_store is None:
            return
        k = self.fact_key_input.text().strip()
        v = self.fact_val_input.text().strip()
        if k and v:
            self.memory_store.set_fact(k, v, category="general", source="manual")
            self.fact_key_input.clear()
            self.fact_val_input.clear()
            self._refresh_facts_list()

    def _delete_selected_fact(self):
        if self.memory_store is None:
            return
        item = self.facts_list.currentItem()
        if item is None:
            return
        key = item.data(Qt.ItemDataRole.UserRole)
        if key:
            self.memory_store.delete_fact(key)
            self._refresh_facts_list()

    def _refresh_media_cookie_status(self):
        cnt = count_cached_cookies()
        self.media_cookie_status.setText(
            f"Cached session cookies: {cnt} cookie(s) ready for background downloads."
            if cnt > 0
            else "No cached session cookies yet. Click a Sign In button above to log in once."
        )

    def _launch_media_login(self, platform_key: str):
        pref = self.media_browser_combo.currentText()
        self.media_cookie_status.setText(f"Opened {platform_key} login window — close it after signing in to save cookies...")
        open_interactive_login(platform_key, preferred_browser=pref)
        self._refresh_media_cookie_status()

    def _sync_media_cookies(self):
        pref = self.media_browser_combo.currentText()
        cnt = sync_cookies_from_profile(preferred_browser=pref)
        self.media_cookie_status.setText(f"Synced {cnt} cookie(s) from Luna's media browser profile.")

    def save_all(self):
        if self.memory_store is not None:
            fields = {k: w.text() for k, w in self.profile_inputs.items()}
            fields["custom_instructions"] = self.custom_instructions_edit.toPlainText()
            self.memory_store.update_profile(fields)
        QSettings("Luna", "VoiceSettings").setValue(
            "stt_language", self.stt_lang_combo.currentData() or "en"
        )
        QSettings("Luna", "MediaDownloader").setValue(
            "cookies_browser", self.media_browser_combo.currentText()
        )
        creds = {
            key: {"username": u.text().strip(), "password": p.text()}
            for key, (u, p) in self.media_cred_inputs.items()
        }
        save_media_credentials(creds)

    def _on_save(self):
        self.save_all()
        self.accept()

    def _audition_selected_voice(self):
        data = self.voice_combo.currentData() or ""
        pid = data.split("profile:", 1)[1] if data.startswith("profile:") else data
        self.voice_combo.audition_voice(pid)

    def _on_ww_engine_changed(self):
        self._wake_cfg.engine = self.ww_engine_combo.currentData() or "sherpa_onnx"
        self._populate_alias_list()

    def _populate_alias_list(self):
        self.ww_alias_list.clear()
        engine = self._wake_cfg.engine
        mdir = self._wake_cfg.sherpa_model_dir
        for alias in self._wake_cfg.aliases:
            status = alias.status_label(engine=engine, sherpa_model_dir=mdir)
            warn = " [1-word: higher FA risk]" if alias.is_single_word() else ""
            item = QListWidgetItem(f"{alias.phrase}  [{alias.source}]{warn} — {status}")
            item.setData(Qt.ItemDataRole.UserRole, alias.phrase)
            if status == STATUS_READY:
                item.setToolTip(
                    "Ready for offline detection."
                    + (" Note: 1-word phrases are more prone to false activations." if alias.is_single_word() else "")
                )
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(
                    Qt.CheckState.Checked if alias.enabled else Qt.CheckState.Unchecked
                )
            else:
                item.setToolTip(f"Status: {status}")
                item.setFlags((item.flags() | Qt.ItemFlag.ItemIsUserCheckable) & ~Qt.ItemFlag.ItemIsEnabled)
                item.setCheckState(Qt.CheckState.Unchecked)
            self.ww_alias_list.addItem(item)

    def _test_selected_phrase(self):
        item = self.ww_alias_list.currentItem()
        phrase = item.data(Qt.ItemDataRole.UserRole) if item else (
            self.ww_primary_combo.currentData() or "Hey Luna"
        )
        if self._wake_cfg.engine != "sherpa_onnx":
            QMessageBox.information(self, "Test Phrase", "Live phrase testing is supported for the sherpa-onnx engine.")
            return
        self.ww_status_label.setText(f"Testing '{phrase}' — speak now (2.5s)...")
        from PyQt6.QtWidgets import QApplication
        QApplication.processEvents()
        try:
            from audio.audio_capture import MIC_OWNERSHIP, resample_to_16k_mono, resolve_input_device
            from audio.wake_word import SherpaOnnxKWS

            dev = self.mic_combo.currentData()
            with MIC_OWNERSHIP.hold("settings_test", timeout=2.0) as acquired:
                if not acquired:
                    self.ww_status_label.setText("Error: Microphone busy.")
                    return
                dev_idx, sr, ch = resolve_input_device(dev)
                rec = sd.rec(int(round(2.5 * sr)), samplerate=sr, channels=ch, dtype="float32", device=dev_idx)
                sd.wait()
            audio_16k = resample_to_16k_mono(rec, sr)
            kws = SherpaOnnxKWS(model_dir=self._wake_cfg.sherpa_model_dir)
            hit = kws.test_audio_clip(phrase, audio_16k, sensitivity=float(self.ww_sensitivity_spin.value()))
            self.ww_status_label.setText(
                f"Testing '{phrase}': {'Detected!' if hit else 'Not detected — try speaking clearly or lowering threshold.'}"
            )
        except Exception as exc:
            self.ww_status_label.setText(f"Error testing '{phrase}': {exc}")

    def _add_custom_alias(self):
        phrase = self.ww_custom_input.text().strip()
        if not phrase:
            return
        ok, _ = self._wake_cfg.add_alias(phrase, enabled=True, source="custom")
        if ok:
            self.ww_custom_input.clear()
            self._populate_alias_list()
            if self.ww_primary_combo.findData(phrase) < 0:
                self.ww_primary_combo.addItem(phrase, phrase)

    def _remove_selected_alias(self):
        item = self.ww_alias_list.currentItem()
        if item is None:
            return
        phrase = item.data(Qt.ItemDataRole.UserRole)
        if self._wake_cfg.remove_alias(phrase):
            self._populate_alias_list()
            idx = self.ww_primary_combo.findData(phrase)
            if idx >= 0:
                self.ww_primary_combo.removeItem(idx)

    def _sync_wake_word_config(self):
        self._wake_cfg.enabled = self.ww_enabled_chk.isChecked()
        self._wake_cfg.auto_start = self.ww_autostart_chk.isChecked()
        self._wake_cfg.engine = self.ww_engine_combo.currentData() or "sherpa_onnx"
        self._wake_cfg.initial_threshold = float(self.ww_sensitivity_spin.value())
        self._wake_cfg.verification_enabled = self.ww_verify_chk.isChecked()
        self._wake_cfg.cooldown_sec = float(self.ww_cooldown_spin.value())
        self._wake_cfg.mic_device = self.mic_combo.currentData()
        primary = self.ww_primary_combo.currentData() or self.ww_primary_combo.currentText()
        if primary:
            self._wake_cfg.set_primary_phrase(primary)
        for i in range(self.ww_alias_list.count()):
            it = self.ww_alias_list.item(i)
            phrase = it.data(Qt.ItemDataRole.UserRole)
            alias = self._wake_cfg.get_alias(phrase)
            if alias is not None:
                alias.enabled = (it.checkState() == Qt.CheckState.Checked)
                alias.sensitivity = self._wake_cfg.initial_threshold
        return self._wake_cfg

    def get_values(self) -> dict:
        return {
            "voice_choice": self.voice_combo.currentData(),
            "device": self.mic_combo.currentData(),
            "conversation_model": self.model_combo.currentText(),
            "stt_language": self.stt_lang_combo.currentData() or "en",
            "wake_word_config": self._sync_wake_word_config(),
        }
