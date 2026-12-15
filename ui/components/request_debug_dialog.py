"""Request Debug Viewer dialog for inspecting sanitized generation requests and provenance."""

import json
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from services.generation_logger import GenerationLogger


class RequestDebugDialog(QDialog):
    """Displays stored generation logs and sanitized provider request payloads."""

    def __init__(self, parent=None, media_type: str = ""):
        super().__init__(parent)
        self.setWindowTitle("Generation Request Debugger")
        self.resize(820, 540)
        self._logger = GenerationLogger()
        self._entries = self._logger.list_logs(limit=40, media_type=media_type)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        hdr = QLabel("Recent Generation Requests (API keys/tokens redacted)")
        hdr.setStyleSheet("font-size: 11pt; font-weight: 700; color: #F4F3FA;")
        root.addWidget(hdr)

        body = QHBoxLayout()
        body.setSpacing(10)

        self.list_widget = QListWidget()
        self.list_widget.setMaximumWidth(280)
        self.list_widget.currentRowChanged.connect(self._on_selected)
        for e in self._entries:
            label = f"[{e.media_type.upper()}] {e.applied_style or e.requested_style} · {e.model[:22]}\n{e.created_at} · seed={e.seed}"
            self.list_widget.addItem(QListWidgetItem(label))
        body.addWidget(self.list_widget)

        self.detail_view = QPlainTextEdit()
        self.detail_view.setReadOnly(True)
        self.detail_view.setStyleSheet("font-family: Consolas, monospace; font-size: 9pt;")
        body.addWidget(self.detail_view, 1)
        root.addLayout(body, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        close_btn = QPushButton("Close")
        close_btn.setObjectName("secondaryBtn")
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        root.addLayout(btn_row)

        if self._entries:
            self.list_widget.setCurrentRow(0)
        else:
            self.detail_view.setPlainText("No generation requests logged yet.")

    def _on_selected(self, idx: int):
        if idx < 0 or idx >= len(self._entries):
            return
        e = self._entries[idx]
        payload = {
            "log_id": e.log_id,
            "job_id": e.job_id,
            "session_id": e.session_id,
            "media_type": e.media_type,
            "status": e.status,
            "error": e.error,
            "provider": e.provider,
            "pipeline": e.pipeline,
            "model": e.model,
            "prompt_mode": e.prompt_mode,
            "requested_style": e.requested_style,
            "applied_style": e.applied_style,
            "creative_template": e.creative_template,
            "seed": e.seed,
            "original_prompt": e.original_prompt,
            "processed_prompt": e.processed_prompt,
            "negative_prompt": e.negative_prompt,
            "parameters": e.parameters,
            "references": e.references,
            "request_payload": e.request_payload,
            "output_paths": e.output_paths,
        }
        self.detail_view.setPlainText(json.dumps(payload, indent=2))
