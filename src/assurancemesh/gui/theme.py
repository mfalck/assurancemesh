"""The look: the same colours as RiskMesh's desktop program. Widgets ask for a style by object name or by the `role`
property (muted, warning), and set no colours themselves."""

from typing import Any, Dict, Tuple

from PySide6.QtGui import QColor, QFont, QPalette

ACCENT, ACCENT_HOVER, ACCENT_SOFT = "#2563eb", "#1d4ed8", "#eff6ff"
INK, TEXT, MUTED, SUBTLE = "#0f172a", "#111827", "#64748b", "#94a3b8"
BORDER, BACKGROUND, SURFACE, SOFT = "#e5e7eb", "#f6f7f9", "#ffffff", "#f8fafc"

# (background, text) for a table cell; the cell's text always says the same
TINTS: Dict[str, Tuple[str, str]] = {
    "bad": ("#fef2f2", "#b91c1c"), "warn": ("#fefce8", "#a16207"), "good": ("#f0fdf4", "#15803d"),
    "quiet": ("#f8fafc", "#64748b")}

STYLE = f"""
QMainWindow, QDialog {{ background: {BACKGROUND}; }}
QWidget {{ color: {TEXT}; }}
QToolTip {{ background: {INK}; color: white; border: none; padding: 5px 8px; }}
#Sidebar {{ background: #0f1b2d; }}
#Brand {{ color: white; font-size: 12pt; font-weight: 600; }}
#Footer {{ color: {SUBTLE}; font-size: 8pt; }}
#Nav {{ background: transparent; border: none; outline: 0; color: #cbd5e1; }}
#Nav::item {{ padding: 7px 10px; margin: 1px 8px; border-radius: 6px; }}
#Nav::item:hover {{ background: #1a2a42; color: white; }}
#Nav::item:selected {{ background: #1e3a8a; color: white; }}
#PageTitle {{ font-size: 15pt; font-weight: 600; color: {INK}; }}
#SectionTitle {{ font-weight: 600; color: {INK}; }}
QLabel[role="muted"] {{ color: {MUTED}; }}
QLabel[role="warning"] {{ color: #b45309; }}
QPushButton {{ background: {SURFACE}; border: 1px solid #d1d5db; border-radius: 6px; padding: 5px 12px; }}
QPushButton:hover {{ background: {SOFT}; border-color: {SUBTLE}; }}
QPushButton:focus {{ border-color: {ACCENT}; }}
QPushButton:disabled {{ color: {SUBTLE}; background: {SOFT}; border-color: {BORDER}; }}
QPushButton[primary="true"] {{ background: {ACCENT}; color: white; border-color: {ACCENT}; }}
QPushButton[primary="true"]:hover {{ background: {ACCENT_HOVER}; }}
QPushButton[primary="true"]:disabled {{ background: #93c5fd; border-color: #93c5fd; color: white; }}
QTableView, QListView, QTextBrowser {{ background: {SURFACE}; alternate-background-color: #fafbfc;
    border: 1px solid {BORDER};
    border-radius: 8px; selection-background-color: {ACCENT_SOFT}; selection-color: {INK}; }}
QTableView::item {{ padding: 4px 6px; }}
QHeaderView::section {{ background: {SOFT}; color: {MUTED}; border: none; border-bottom: 1px solid {BORDER};
    padding: 6px 8px; font-weight: 600; }}
QSplitter::handle {{ background: transparent; }}
QStatusBar {{ background: {SURFACE}; border-top: 1px solid {BORDER}; color: {MUTED}; }}
"""


def apply(app: Any) -> None:
    app.setStyle("Fusion")
    palette = app.palette()
    for role, colour in ((QPalette.ColorRole.Window, BACKGROUND), (QPalette.ColorRole.Base, SURFACE),
                         (QPalette.ColorRole.Text, TEXT), (QPalette.ColorRole.WindowText, TEXT),
                         (QPalette.ColorRole.ButtonText, TEXT), (QPalette.ColorRole.Button, SURFACE),
                         (QPalette.ColorRole.Highlight, ACCENT), (QPalette.ColorRole.PlaceholderText, SUBTLE)):
        palette.setColor(role, QColor(colour))
    app.setPalette(palette)
    font = QFont()
    font.setFamilies(["Segoe UI", "Inter", "Helvetica Neue", "Arial"])
    font.setPointSize(10)
    app.setFont(font)
    app.setStyleSheet(STYLE)
