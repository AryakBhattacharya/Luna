import json
from pathlib import Path
from utils.paths import get_config_path, resource_path
from PyQt6.QtCore import QSettings, Qt
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QComboBox,
    QDialogButtonBox, QLabel, QTabWidget, QWidget, QPushButton,
    QLineEdit, QTextEdit, QListWidget, QListWidgetItem, QGroupBox,
    QScrollArea
)
import sounddevice as sd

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
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Luna Settings")
        self.setMinimumSize(520, 500)
        self.memory_store = memory_store
        self._auth_worker = None

        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)

        # ---- Tab 1: General & Voice ----
        voice_tab = QWidget()
        form = QFormLayout(voice_tab)

        self.voice_combo = QComboBox()
        from audio.voice_profiles import VoiceProfileManager
        self._voice_mgr = VoiceProfileManager()
        for prof in self._voice_mgr.list_profiles():
            self.voice_combo.addItem(prof.name, f"profile:{prof.id}")

        idx = self.voice_combo.findData(current_voice)
        if idx < 0 and voice_sample:
            target_data = f"clone:{Path(voice_sample).as_posix()}"
            idx = self.voice_combo.findData(target_data)
        if idx >= 0:
            self.voice_combo.setCurrentIndex(idx)

        voice_row = QHBoxLayout()
        voice_row.addWidget(self.voice_combo, 1)
        self.audition_btn = QPushButton("Audition")
        self.audition_btn.clicked.connect(self._audition_selected_voice)
        voice_row.addWidget(self.audition_btn)
        form.addRow(QLabel("TTS Voice Profile:"), voice_row)

        self.mic_combo = QComboBox()
        self.mic_combo.addItem("System Default", None)
        try:
            for dev_idx, dev in enumerate(sd.query_devices()):
                if dev.get("max_input_channels", 0) > 0:
                    self.mic_combo.addItem(f"{dev_idx}: {dev['name']}", dev_idx)
        except Exception:
            pass
        if current_device is not None:
            pos = self.mic_combo.findData(current_device)
            if pos >= 0:
                self.mic_combo.setCurrentIndex(pos)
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
        self.tabs.addTab(voice_tab, "General & Voice")

        # ---- Tab 2: Google Account ----
        google_tab = QWidget()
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
        self.tabs.addTab(media_tab, "Media Accounts")

        # ---- Dialog Buttons ----
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._on_save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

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

    def _on_save(self):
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
        self.accept()

    def _audition_selected_voice(self):
        data = self.voice_combo.currentData() or ""
        if data.startswith("profile:"):
            pid = data.split("profile:", 1)[1]
            from audio.tts import TextToSpeech
            tts = TextToSpeech(profile_manager=self._voice_mgr)
            tts.audition_profile(pid)

    def get_values(self) -> dict:
        return {
            "voice_choice": self.voice_combo.currentData(),
            "device": self.mic_combo.currentData(),
            "conversation_model": self.model_combo.currentText(),
            "stt_language": self.stt_lang_combo.currentData() or "en",
        }
