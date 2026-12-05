import os
import subprocess
from PyQt6.QtCore import QSettings, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from services.media_downloader import (
    FORMAT_PRESETS,
    DownloadResult,
    default_download_dir,
    detect_platform,
)
from ui.worker import MediaDownloadWorker


class _DownloadHistoryCard(QFrame):
    """Card displaying a completed or failed media download item."""

    def __init__(self, result: DownloadResult, parent=None):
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
        badge = QLabel(result.platform)
        badge.setObjectName("platformBadge")
        top_row.addWidget(badge)

        title_text = result.title or result.resolved_url or result.original_url
        title_lbl = QLabel(title_text)
        title_lbl.setStyleSheet("font-weight: 600; color: #E5E7EB;")
        title_lbl.setWordWrap(True)
        top_row.addWidget(title_lbl, 1)
        info_col.addLayout(top_row)

        if result.success:
            count = len(result.file_paths)
            sub_text = (
                f"{count} files saved to {os.path.dirname(result.file_path)}"
                if count > 1
                else result.file_path
            )
            sub = QLabel(sub_text)
            sub.setStyleSheet("color: #9CA3AF; font-size: 8.5pt;")
            sub.setWordWrap(True)
            info_col.addWidget(sub)
        else:
            err = QLabel(result.error or "Download failed")
            err.setStyleSheet("color: #F87171; font-size: 8.5pt;")
            err.setWordWrap(True)
            info_col.addWidget(err)

        layout.addLayout(info_col, 1)

        if result.success and result.file_path and os.path.exists(result.file_path):
            open_btn = QPushButton("Open")
            open_btn.setObjectName("secondaryBtn")
            open_btn.clicked.connect(self._open_file)
            layout.addWidget(open_btn)

            folder_btn = QPushButton("Show in Folder")
            folder_btn.setObjectName("secondaryBtn")
            folder_btn.clicked.connect(self._show_in_folder)
            layout.addWidget(folder_btn)

    def _open_file(self):
        if self._file_path and os.path.exists(self._file_path):
            os.startfile(self._file_path)

    def _show_in_folder(self):
        if self._file_path and os.path.exists(self._file_path):
            subprocess.Popen(["explorer", "/select,", os.path.normpath(self._file_path)])


class MediaDownloaderTab(QWidget):
    """
    Sidebar-accessible Media Downloader view supporting YouTube, Facebook,
    Instagram, Threads, X, Reddit, and /share/ or shortened reference links.
    """

    status_changed = pyqtSignal(str)
    open_accounts_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._settings = QSettings("Luna", "MediaDownloader")
        self._worker: MediaDownloadWorker | None = None
        self._output_dir = self._settings.value("output_dir", default_download_dir(), type=str)

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 6, 8, 6)
        root.setSpacing(12)

        # Header
        title = QLabel("Media Downloader")
        title.setStyleSheet("font-size: 16pt; font-weight: 700; color: #F9FAFB;")
        root.addWidget(title)

        subtitle = QLabel(
            "Paste any link from YouTube, Facebook, Instagram, Threads, X, or Reddit "
            "(including /share/ and shortened links)."
        )
        subtitle.setStyleSheet("color: #9CA3AF; font-size: 9.5pt;")
        subtitle.setWordWrap(True)
        root.addWidget(subtitle)

        # URL Input Card
        input_card = QFrame()
        input_card.setObjectName("composerBox")
        card_layout = QVBoxLayout(input_card)
        card_layout.setContentsMargins(14, 12, 14, 12)
        card_layout.setSpacing(10)

        url_row = QHBoxLayout()
        url_row.setSpacing(8)
        self.url_input = QLineEdit()
        self.url_input.setPlaceholderText("Paste media URL or /share/ link here...")
        self.url_input.returnPressed.connect(self.start_or_cancel_download)
        self.url_input.textChanged.connect(self._on_url_changed)
        url_row.addWidget(self.url_input, 1)

        self.paste_btn = QPushButton("Paste")
        self.paste_btn.setObjectName("secondaryBtn")
        self.paste_btn.clicked.connect(self._paste_from_clipboard)
        url_row.addWidget(self.paste_btn)

        self.download_btn = QPushButton("Download")
        self.download_btn.clicked.connect(self.start_or_cancel_download)
        url_row.addWidget(self.download_btn)
        card_layout.addLayout(url_row)

        # Options Row: Platform indicator | Format | Cookies | Output Folder
        opts_row = QHBoxLayout()
        opts_row.setSpacing(8)

        self.platform_lbl = QLabel("Platform: Auto-detect")
        self.platform_lbl.setStyleSheet("color: #93C5FD; font-size: 9pt; font-weight: 600;")
        opts_row.addWidget(self.platform_lbl)

        opts_row.addStretch()

        opts_row.addWidget(QLabel("Format:"))
        self.format_combo = QComboBox()
        for key, meta in FORMAT_PRESETS.items():
            self.format_combo.addItem(meta["label"], key)
        saved_fmt = self._settings.value("format_key", "best_mp4", type=str)
        idx = self.format_combo.findData(saved_fmt)
        if idx >= 0:
            self.format_combo.setCurrentIndex(idx)
        self.format_combo.currentIndexChanged.connect(self._save_prefs)
        opts_row.addWidget(self.format_combo)

        opts_row.addWidget(QLabel("Cookies:"))
        self.cookies_combo = QComboBox()
        for b in ("None", "Brave", "Chrome", "Edge", "Firefox"):
            self.cookies_combo.addItem(b)
        saved_cookie = self._settings.value("cookies_browser", "None", type=str)
        c_idx = self.cookies_combo.findText(saved_cookie)
        if c_idx >= 0:
            self.cookies_combo.setCurrentIndex(c_idx)
        self.cookies_combo.setToolTip("Optional browser cookies for private or login-gated posts")
        self.cookies_combo.currentIndexChanged.connect(self._save_prefs)
        opts_row.addWidget(self.cookies_combo)

        self.accounts_btn = QPushButton("Accounts / Sign In...")
        self.accounts_btn.setObjectName("secondaryBtn")
        self.accounts_btn.setToolTip("Sign in once or save credentials for Instagram, Threads, Reddit, X, and Facebook")
        self.accounts_btn.clicked.connect(self.open_accounts_requested.emit)
        opts_row.addWidget(self.accounts_btn)

        card_layout.addLayout(opts_row)

        # Save Location Row
        dir_row = QHBoxLayout()
        dir_row.setSpacing(8)
        dir_lbl = QLabel("Save to:")
        dir_lbl.setStyleSheet("color: #9CA3AF; font-size: 9pt;")
        dir_row.addWidget(dir_lbl)

        self.dir_value_lbl = QLabel(self._output_dir)
        self.dir_value_lbl.setStyleSheet("color: #D1D5DB; font-size: 9pt;")
        self.dir_value_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        dir_row.addWidget(self.dir_value_lbl, 1)

        self.browse_btn = QPushButton("Browse...")
        self.browse_btn.setObjectName("secondaryBtn")
        self.browse_btn.clicked.connect(self._choose_folder)
        dir_row.addWidget(self.browse_btn)

        self.open_folder_btn = QPushButton("Open Folder")
        self.open_folder_btn.setObjectName("secondaryBtn")
        self.open_folder_btn.clicked.connect(self._open_output_folder)
        dir_row.addWidget(self.open_folder_btn)
        card_layout.addLayout(dir_row)

        # Progress Row
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(6)
        self.progress_bar.hide()
        card_layout.addWidget(self.progress_bar)

        self.progress_lbl = QLabel("Ready")
        self.progress_lbl.setStyleSheet("color: #9CA3AF; font-size: 9pt;")
        card_layout.addWidget(self.progress_lbl)

        root.addWidget(input_card)

        # Downloads History Header + Scroll Area
        hist_hdr = QHBoxLayout()
        hist_title = QLabel("Recent Downloads")
        hist_title.setStyleSheet("font-weight: 600; color: #D1D5DB; font-size: 10pt;")
        hist_hdr.addWidget(hist_title)
        hist_hdr.addStretch()

        self.clear_btn = QPushButton("Clear")
        self.clear_btn.setObjectName("secondaryBtn")
        self.clear_btn.clicked.connect(self._clear_history)
        hist_hdr.addWidget(self.clear_btn)
        root.addLayout(hist_hdr)

        self.history_scroll = QScrollArea()
        self.history_scroll.setWidgetResizable(True)
        self.history_container = QWidget()
        self.history_layout = QVBoxLayout(self.history_container)
        self.history_layout.setContentsMargins(0, 0, 0, 0)
        self.history_layout.setSpacing(8)
        self.history_layout.addStretch()
        self.history_scroll.setWidget(self.history_container)
        root.addWidget(self.history_scroll, 1)

    def _on_url_changed(self, text: str):
        cleaned = text.strip()
        if cleaned:
            self.platform_lbl.setText(f"Platform: {detect_platform(cleaned)}")
        else:
            self.platform_lbl.setText("Platform: Auto-detect")

    def _paste_from_clipboard(self):
        clipboard = QApplication.clipboard()
        if clipboard:
            text = clipboard.text().strip()
            if text:
                self.url_input.setText(text)
                self.url_input.setFocus()

    def sync_settings_from_store(self):
        saved_cookie = self._settings.value("cookies_browser", "None", type=str)
        c_idx = self.cookies_combo.findText(saved_cookie)
        if c_idx >= 0:
            self.cookies_combo.blockSignals(True)
            self.cookies_combo.setCurrentIndex(c_idx)
            self.cookies_combo.blockSignals(False)

    def _save_prefs(self):
        self._settings.setValue("format_key", self.format_combo.currentData())
        self._settings.setValue("cookies_browser", self.cookies_combo.currentText())
        self._settings.setValue("output_dir", self._output_dir)

    def _choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Select Download Folder", self._output_dir)
        if folder:
            self._output_dir = os.path.abspath(folder)
            self.dir_value_lbl.setText(self._output_dir)
            self._save_prefs()

    def _open_output_folder(self):
        os.makedirs(self._output_dir, exist_ok=True)
        os.startfile(self._output_dir)

    def _clear_history(self):
        while self.history_layout.count() > 1:
            item = self.history_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    def _set_running(self, running: bool):
        if running:
            self.download_btn.setText("Cancel")
            self.download_btn.setStyleSheet("background-color: #DC2626; color: #FFFFFF;")
            self.url_input.setEnabled(False)
            self.paste_btn.setEnabled(False)
            self.progress_bar.show()
        else:
            self.download_btn.setText("Download")
            self.download_btn.setStyleSheet("")
            self.url_input.setEnabled(True)
            self.paste_btn.setEnabled(True)

    def start_or_cancel_download(self):
        if self._worker is not None and self._worker.isRunning():
            self._worker.cancel()
            self.progress_lbl.setText("Cancelling...")
            self.status_changed.emit("Cancelling download...")
            return

        url = self.url_input.text().strip()
        if not url:
            self.progress_lbl.setText("Paste a media link first.")
            return

        self._set_running(True)
        self.progress_bar.setRange(0, 0)  # Indeterminate while resolving
        self.progress_lbl.setText("Resolving link...")
        self.status_changed.emit("Downloading media...")

        self._worker = MediaDownloadWorker(
            url=url,
            output_dir=self._output_dir,
            format_key=self.format_combo.currentData(),
            cookies_browser=self.cookies_combo.currentText(),
        )
        self._worker.status_updated.connect(self._on_status_updated)
        self._worker.progress_updated.connect(self._on_progress_updated)
        self._worker.finished.connect(self._on_download_finished)
        self._worker.start()

    def _on_status_updated(self, msg: str):
        self.progress_lbl.setText(msg)
        self.status_changed.emit(msg)

    def _on_progress_updated(self, pct: float, msg: str):
        if self.progress_bar.maximum() == 0:
            self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(int(max(0, min(100, pct))))
        self.progress_lbl.setText(msg)

    def _on_download_finished(self, result: DownloadResult):
        self._set_running(False)
        self.progress_bar.setRange(0, 100)
        if result.success:
            self.progress_bar.setValue(100)
            self.progress_lbl.setText(f"Saved: {os.path.basename(result.file_path)}")
            self.status_changed.emit("Download complete")
            self.url_input.clear()
        else:
            self.progress_bar.hide()
            self.progress_lbl.setText(f"Failed: {result.error}")
            self.status_changed.emit("Download failed")

        card = _DownloadHistoryCard(result)
        self.history_layout.insertWidget(0, card)
