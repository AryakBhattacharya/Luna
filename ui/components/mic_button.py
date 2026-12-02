from PyQt6.QtWidgets import QPushButton


class MicButton(QPushButton):
    def __init__(self, parent=None):
        super().__init__("🎤", parent)
        self.setObjectName("micButton")
        self.setToolTip("Speak to Luna")
