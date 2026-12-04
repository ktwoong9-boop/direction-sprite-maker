#!/usr/bin/env python3
"""방향 스프라이트 메이커 — 정면 이미지로 4방향·8방향 시트를 만듭니다."""

import sys

from PyQt6.QtWidgets import QApplication, QMessageBox

from direction_sprite import __version__
from direction_sprite.config import AppConfig
from direction_sprite.theme import apply_dark_theme
from direction_sprite.ui.main_window import MainWindow
from direction_sprite.ui.settings_dialog import SettingsDialog


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("방향 스프라이트 메이커")
    app.setApplicationDisplayName(f"방향 스프라이트 메이커 {__version__}")
    apply_dark_theme(app)

    config = AppConfig.load()
    config.resolved_output_dir().mkdir(parents=True, exist_ok=True)
    if not config.api_key.strip():
        dialog = SettingsDialog(config)
        dialog.setWindowTitle("시작 설정 — ChatGPT API 키")
        if dialog.exec():
            config.api_key = dialog.api_key()
            config.save()
        else:
            reply = QMessageBox.question(
                None,
                "방향 스프라이트 메이커",
                "API 키 없이 계속할까요?\n나중에 「API 설정」에서 입력할 수 있습니다.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return 0

    window = MainWindow(config)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
