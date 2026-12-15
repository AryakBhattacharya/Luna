"""ChatGPT-style '+' popup menu for Luna's chat and home composers."""

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMenu,
    QWidget,
    QWidgetAction,
)


def _make_menu_row(
    menu: QMenu,
    icon_text: str,
    title: str,
    subtitle: str = "",
    shortcut: str = "",
    active: bool = False,
) -> QWidgetAction:
    """Create a rich icon + title + subtitle menu row inside a QMenu."""
    action = QWidgetAction(menu)
    row = QWidget()
    row.setObjectName("composerMenuRowActive" if active else "composerMenuRow")
    row.setCursor(Qt.CursorShape.PointingHandCursor)

    layout = QHBoxLayout(row)
    layout.setContentsMargins(12, 8, 12, 8)
    layout.setSpacing(10)

    icon_lbl = QLabel(icon_text)
    icon_lbl.setFixedWidth(22)
    icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
    icon_lbl.setStyleSheet("font-size: 12pt; background: transparent;")
    layout.addWidget(icon_lbl)

    title_lbl = QLabel(title)
    title_lbl.setStyleSheet(
        "font-size: 9.5pt; font-weight: 600; color: #F4F3FA; background: transparent;"
    )
    layout.addWidget(title_lbl)

    if subtitle:
        sub_lbl = QLabel(subtitle)
        sub_lbl.setStyleSheet("font-size: 8.5pt; color: #9094A8; background: transparent;")
        layout.addWidget(sub_lbl)

    layout.addStretch()

    if active:
        check_lbl = QLabel("✓")
        check_lbl.setStyleSheet(
            "font-size: 10pt; font-weight: 700; color: #A78BFA; background: transparent;"
        )
        layout.addWidget(check_lbl)
    elif shortcut:
        kbd_lbl = QLabel(shortcut)
        kbd_lbl.setStyleSheet(
            "font-size: 8pt; color: #A6A8BC; background: #262835; "
            "border: 1px solid #353849; border-radius: 4px; padding: 1px 6px;"
        )
        layout.addWidget(kbd_lbl)

    action.setDefaultWidget(row)
    return action


def show_composer_plus_menu(
    anchor_widget: QWidget,
    *,
    active_mode: str = "chat",
    thinking_enabled: bool = False,
    on_attach=None,
    on_select_mode=None,
    on_toggle_thinking=None,
    on_open_tab=None,
    on_open_project=None,
) -> None:
    """Open the ChatGPT-style '+' menu anchored above/below `anchor_widget`."""
    menu = QMenu(anchor_widget)
    menu.setObjectName("composerPlusMenu")
    menu.setMinimumWidth(330)

    act_attach = _make_menu_row(
        menu, "📎", "Add photos & files", "Upload from computer", shortcut="Ctrl+U"
    )
    if on_attach:
        act_attach.triggered.connect(on_attach)
    menu.addAction(act_attach)

    menu.addSeparator()

    act_img = _make_menu_row(
        menu,
        "🖼",
        "Create image",
        "Generate an image in chat",
        active=(active_mode == "image"),
    )
    if on_select_mode:
        act_img.triggered.connect(lambda: on_select_mode("image"))
    menu.addAction(act_img)

    act_vid = _make_menu_row(
        menu,
        "🎬",
        "Create video",
        "Generate a video in chat",
        active=(active_mode == "video"),
    )
    if on_select_mode:
        act_vid.triggered.connect(lambda: on_select_mode("video"))
    menu.addAction(act_vid)

    act_think = _make_menu_row(
        menu,
        "🧠",
        "Thinking",
        "For detailed answers (reasoning_effort: high)",
        active=thinking_enabled,
    )
    if on_toggle_thinking:
        act_think.triggered.connect(on_toggle_thinking)
    menu.addAction(act_think)

    menu.addSeparator()

    act_img_tab = _make_menu_row(
        menu, "🎨", "Image Generation tab", "Open full Image Studio"
    )
    if on_open_tab:
        act_img_tab.triggered.connect(lambda: on_open_tab("image_gen"))
    menu.addAction(act_img_tab)

    act_vid_tab = _make_menu_row(
        menu, "🎞", "Video Generation tab", "Open full Video Studio"
    )
    if on_open_tab:
        act_vid_tab.triggered.connect(lambda: on_open_tab("video_gen"))
    menu.addAction(act_vid_tab)

    if on_open_project:
        act_proj = _make_menu_row(
            menu, "📁", "Work in a project", "Link a workspace folder"
        )
        act_proj.triggered.connect(on_open_project)
        menu.addAction(act_proj)

    menu_h = menu.sizeHint().height()
    pos_above = anchor_widget.mapToGlobal(anchor_widget.rect().topLeft())
    pos_above.setY(max(0, pos_above.y() - menu_h - 8))
    menu.exec(pos_above)
