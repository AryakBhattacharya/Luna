import os
from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from services.media_job_store import ACTIVE_JOB_STATES, MediaJobStore


class GenerationCenterDialog(QDialog):
    """Centralized activity panel showing active, queued, completed, and failed media jobs."""

    cancel_job_requested = pyqtSignal(str)
    retry_job_requested = pyqtSignal(str)
    view_project_requested = pyqtSignal(str)

    def __init__(self, job_store: MediaJobStore, parent=None):
        super().__init__(parent)
        self.job_store = job_store
        self.setWindowTitle("Generation Center")
        self.resize(620, 460)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        hdr = QHBoxLayout()
        title = QLabel("Generation Center")
        title.setStyleSheet("font-size: 13pt; font-weight: 700; color: #F9FAFB;")
        hdr.addWidget(title)
        hdr.addStretch()
        refresh_btn = QPushButton("Refresh")
        refresh_btn.setObjectName("secondaryBtn")
        refresh_btn.clicked.connect(self.refresh)
        hdr.addWidget(refresh_btn)
        root.addLayout(hdr)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.container = QWidget()
        self.list_layout = QVBoxLayout(self.container)
        self.list_layout.setContentsMargins(0, 0, 0, 0)
        self.list_layout.setSpacing(8)
        self.list_layout.addStretch()
        scroll.setWidget(self.container)
        root.addWidget(scroll, 1)

        self.refresh()

    def refresh(self):
        while self.list_layout.count() > 1:
            item = self.list_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        jobs = self.job_store.list_jobs(limit=30)
        if not jobs:
            empty = QLabel("No media generation jobs yet. Ask Luna in chat to create an image or video!")
            empty.setStyleSheet("color: #6B7280; padding: 20px;")
            self.list_layout.insertWidget(0, empty)
            return

        for job in jobs:
            card = QFrame()
            card.setObjectName("downloadCard")
            row = QHBoxLayout(card)
            row.setContentsMargins(12, 10, 12, 10)
            row.setSpacing(10)

            info = QVBoxLayout()
            t_lbl = QLabel(f"[{job.stage}] {job.title}")
            t_lbl.setStyleSheet("font-weight: 600; color: #F4F3FA;")
            info.addWidget(t_lbl)

            sub = QLabel(
                f"{job.job_type} · {job.progress_pct}% · {job.updated_at}"
                + (f"\nError: {job.error}" if job.error else "")
            )
            sub.setStyleSheet("color: #9CA3AF; font-size: 8.5pt;")
            sub.setWordWrap(True)
            info.addWidget(sub)
            row.addLayout(info, 1)

            if job.stage in ACTIVE_JOB_STATES:
                c_btn = QPushButton("Cancel")
                c_btn.setObjectName("secondaryBtn")
                c_btn.clicked.connect(lambda _, jid=job.job_id: self.cancel_job_requested.emit(jid))
                row.addWidget(c_btn)
            elif job.stage in ("FAILED", "CANCELLED"):
                r_btn = QPushButton("Retry")
                r_btn.setObjectName("sendBtn")
                r_btn.clicked.connect(lambda _, jid=job.job_id: self.retry_job_requested.emit(jid))
                row.addWidget(r_btn)

            if job.project_id:
                p_btn = QPushButton("Project")
                p_btn.setObjectName("secondaryBtn")
                p_btn.clicked.connect(lambda _, pid=job.project_id: self.view_project_requested.emit(pid))
                row.addWidget(p_btn)

            if job.output_files and os.path.exists(job.output_files[0]):
                o_btn = QPushButton("Open")
                o_btn.setObjectName("secondaryBtn")
                o_btn.clicked.connect(lambda _, p=job.output_files[0]: os.startfile(p))
                row.addWidget(o_btn)

            self.list_layout.insertWidget(self.list_layout.count() - 1, card)
