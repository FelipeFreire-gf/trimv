"""Tema escuro da aplicação."""
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QStyleFactory

QSS = """
QMainWindow, QDialog { background: #1b1c20; }
QMenuBar { background: #202227; color: #d6d9de; }
QMenuBar::item:selected { background: #2f333b; }
QMenu { background: #24262c; color: #d6d9de; border: 1px solid #33363e; }
QMenu::item:selected { background: #2f6fd6; }
QMenu::separator { height: 1px; background: #33363e; margin: 4px 8px; }
QToolTip { background: #24262c; color: #e6e6e6; border: 1px solid #44474f; }
QPushButton, QToolButton {
    background: #2a2d34; color: #dfe2e7; border: 1px solid #383c45;
    border-radius: 5px; padding: 5px 10px;
}
QPushButton:hover, QToolButton:hover { background: #343841; }
QPushButton:pressed, QToolButton:pressed { background: #23262c; }
QPushButton:checked, QToolButton:checked { background: #2f6fd6; border-color: #3b7bea; }
QPushButton:disabled, QToolButton:disabled { color: #6b7079; background: #24262b; }
QPushButton#primary { background: #2f6fd6; border-color: #3b7bea; color: white; font-weight: bold; }
QPushButton#primary:hover { background: #3b7bea; }
QToolButton#play { border-radius: 20px; padding: 6px; background: #2f6fd6; border-color: #3b7bea; }
QToolButton#play:hover { background: #3b7bea; }
QWidget#controls, QWidget#editorPanel { background: #202227; }
QLabel#time { color: #e6e9ee; font-family: Consolas, monospace; font-size: 13px; }
QLabel#hint { color: #8f96a3; }
QSlider::groove:horizontal { height: 5px; background: #3a3e47; border-radius: 2px; }
QSlider::sub-page:horizontal { background: #2f6fd6; border-radius: 2px; }
QSlider::handle:horizontal { background: #e8ebf0; width: 13px; height: 13px; margin: -5px 0; border-radius: 6px; }
QGroupBox { color: #c9cdd4; border: 1px solid #33363e; border-radius: 6px; margin-top: 10px; padding-top: 8px; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; }
QLineEdit, QComboBox, QSpinBox, QPlainTextEdit {
    background: #15161a; color: #e0e3e8; border: 1px solid #383c45; border-radius: 4px; padding: 3px 6px;
}
QProgressBar { background: #15161a; border: 1px solid #383c45; border-radius: 4px; text-align: center; color: white; }
QProgressBar::chunk { background: #2f6fd6; border-radius: 3px; }
QStatusBar { background: #202227; color: #9aa1ad; }
QScrollBar:horizontal { background: #17181b; height: 12px; }
QScrollBar::handle:horizontal { background: #3a3e47; border-radius: 5px; min-width: 30px; margin: 2px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; }
"""


def apply_dark_theme(app: QApplication) -> None:
    app.setStyle(QStyleFactory.create("Fusion"))
    pal = QPalette()
    pal.setColor(QPalette.Window, QColor("#1b1c20"))
    pal.setColor(QPalette.WindowText, QColor("#d6d9de"))
    pal.setColor(QPalette.Base, QColor("#15161a"))
    pal.setColor(QPalette.AlternateBase, QColor("#202227"))
    pal.setColor(QPalette.Text, QColor("#e0e3e8"))
    pal.setColor(QPalette.Button, QColor("#2a2d34"))
    pal.setColor(QPalette.ButtonText, QColor("#dfe2e7"))
    pal.setColor(QPalette.Highlight, QColor("#2f6fd6"))
    pal.setColor(QPalette.HighlightedText, QColor("#ffffff"))
    pal.setColor(QPalette.ToolTipBase, QColor("#24262c"))
    pal.setColor(QPalette.ToolTipText, QColor("#e6e6e6"))
    pal.setColor(QPalette.Disabled, QPalette.Text, QColor("#6b7079"))
    pal.setColor(QPalette.Disabled, QPalette.ButtonText, QColor("#6b7079"))
    pal.setColor(QPalette.Disabled, QPalette.WindowText, QColor("#6b7079"))
    app.setPalette(pal)
    app.setStyleSheet(QSS)
