"""Dark theme shared with the other desktop tools."""

from __future__ import annotations

from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import QApplication

_DARK_QSS = """
QWidget { background-color: #2d2d30; color: #d4d4d4; }
QMainWindow { background-color: #252526; }
QScrollArea { border: none; background: #252526; }
QGroupBox {
    border: 1px solid #3f3f46;
    border-radius: 6px;
    margin-top: 12px;
    padding-top: 8px;
    font-weight: bold;
}
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; }
QLineEdit, QTextEdit, QPlainTextEdit, QSpinBox, QComboBox {
    background-color: #1e1e1e;
    border: 1px solid #3f3f46;
    border-radius: 4px;
    padding: 6px;
    color: #d4d4d4;
}
QPushButton {
    background-color: #3e3e42;
    border: 1px solid #555;
    border-radius: 4px;
    padding: 6px 14px;
    color: #d4d4d4;
}
QPushButton:hover { background-color: #4e4e52; }
QPushButton:pressed { background-color: #094771; }
QPushButton:disabled { color: #666; background-color: #2d2d30; }
QPushButton#primary { background-color: #0e639c; border-color: #1177bb; font-weight: bold; }
QPushButton#primary:hover { background-color: #1177bb; }
QLabel#hint { color: #9a9aa3; }
QLabel#drop {
    border: 1px dashed #6a6a75;
    border-radius: 8px;
    background: #1e1e1e;
    color: #bdbdc7;
}
QLabel#frame {
    border: 1px solid #3f3f46;
    border-radius: 4px;
    background: #1a1a1c;
}
QTabWidget::pane { border: 1px solid #3f3f46; }
QTabBar::tab { background: #2d2d30; padding: 6px 14px; }
QTabBar::tab:selected { background: #094771; }
"""


def apply_dark_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor("#252526"))
    palette.setColor(QPalette.ColorRole.WindowText, QColor("#d4d4d4"))
    palette.setColor(QPalette.ColorRole.Base, QColor("#1e1e1e"))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor("#2d2d30"))
    palette.setColor(QPalette.ColorRole.Text, QColor("#d4d4d4"))
    palette.setColor(QPalette.ColorRole.Button, QColor("#3e3e42"))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor("#d4d4d4"))
    palette.setColor(QPalette.ColorRole.Highlight, QColor("#094771"))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    app.setPalette(palette)
    app.setStyleSheet(_DARK_QSS)
