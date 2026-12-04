"""API key dialog."""

from __future__ import annotations

from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from direction_sprite.config import AppConfig
from direction_sprite.ui.workers import connection_worker


class SettingsDialog(QDialog):
    def __init__(self, config: AppConfig, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("ChatGPT API 설정")
        self.setMinimumWidth(520)
        self._config = config
        self._worker = None

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("OpenAI API 키"))

        row = QHBoxLayout()
        self.api_key_edit = QLineEdit(config.api_key)
        self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key_edit.setPlaceholderText("sk-...")
        self.show_button = QPushButton("표시")
        self.show_button.setCheckable(True)
        self.show_button.toggled.connect(self._toggle_visibility)
        self.clear_button = QPushButton("키 삭제")
        self.clear_button.clicked.connect(self._clear_key)
        row.addWidget(self.api_key_edit, 1)
        row.addWidget(self.show_button)
        row.addWidget(self.clear_button)
        layout.addLayout(row)

        test_row = QHBoxLayout()
        self.test_button = QPushButton("연결 테스트")
        self.test_button.clicked.connect(self._test_connection)
        self.test_label = QLabel("키는 이 PC의 config.json에만 저장됩니다.")
        self.test_label.setObjectName("hint")
        self.test_label.setWordWrap(True)
        test_row.addWidget(self.test_button)
        test_row.addWidget(self.test_label, 1)
        layout.addLayout(test_row)

        hint = QLabel(
            "키 발급: platform.openai.com → API keys\n"
            "이미지는 계정 크레딧으로 청구됩니다. gpt-image-1은 종료되어 "
            "gpt-image-2.6 계열을 사용합니다.\n"
            "폴더를 다른 사람에게 주기 전에 「키 삭제」를 누르세요."
        )
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def api_key(self) -> str:
        return self.api_key_edit.text().strip()

    def _toggle_visibility(self, visible: bool) -> None:
        self.api_key_edit.setEchoMode(
            QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password
        )
        self.show_button.setText("숨기기" if visible else "표시")

    def _clear_key(self) -> None:
        reply = QMessageBox.warning(
            self,
            "API 키 삭제",
            "이 PC에 저장된 API 키를 지웁니다. 계속할까요?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self.api_key_edit.clear()
        self._config.api_key = ""
        self._config.save()
        self.test_label.setText("저장된 키를 삭제했습니다.")

    def _test_connection(self) -> None:
        key = self.api_key()
        if not key:
            self.test_label.setText("키를 입력하세요.")
            return
        self.test_button.setEnabled(False)
        self.test_label.setText("연결 확인 중...")
        self._worker = connection_worker(key)
        self._worker.succeeded.connect(self._test_ok)
        self._worker.failed.connect(self._test_failed)
        self._worker.finished.connect(lambda: self.test_button.setEnabled(True))
        self._worker.start()

    def _test_ok(self, message: str) -> None:
        self.test_label.setText(message)

    def _test_failed(self, message: str) -> None:
        self.test_label.setText(message)
