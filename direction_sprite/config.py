"""Local settings. The API key stays in config.json on this PC."""

from __future__ import annotations

import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path


def _resolve_app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


APP_DIR = _resolve_app_dir()
CONFIG_PATH = APP_DIR / "config.json"
DEFAULT_OUTPUT_DIR = APP_DIR / "output"

IMAGE_MODELS = (
    "gpt-image-2.6-sunburst",
    "gpt-image-2.6-flare",
    "gpt-image-2.5-sunburst",
    "gpt-image-2",
)
IMAGE_SIZES = ("1024x1024", "1536x1536", "2048x2048")
IMAGE_QUALITIES = ("low", "medium", "high", "auto")
CLEANUP_STRENGTHS = ("normal", "light", "strong")


@dataclass
class AppConfig:
    api_key: str = ""
    image_model: str = "gpt-image-2.6-sunburst"
    image_size: str = "1024x1024"
    image_quality: str = "medium"
    output_dir: str = ""
    cleanup_strength: str = "normal"

    @classmethod
    def load(cls) -> AppConfig:
        if not CONFIG_PATH.exists():
            return cls()
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return cls()
        filtered = {key: value for key, value in data.items() if key in cls.__dataclass_fields__}
        cfg = cls(**filtered)
        return cfg.normalized()

    def normalized(self) -> AppConfig:
        if self.image_model not in IMAGE_MODELS:
            self.image_model = IMAGE_MODELS[0]
        if self.image_size not in IMAGE_SIZES:
            self.image_size = IMAGE_SIZES[0]
        if self.image_quality not in IMAGE_QUALITIES:
            self.image_quality = "medium"
        if self.cleanup_strength not in CLEANUP_STRENGTHS:
            self.cleanup_strength = CLEANUP_STRENGTHS[0]
        return self

    def save(self) -> None:
        normalized = self.normalized()
        CONFIG_PATH.write_text(
            json.dumps(asdict(normalized), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def resolved_output_dir(self) -> Path:
        if self.output_dir.strip():
            return Path(self.output_dir).expanduser().resolve()
        return DEFAULT_OUTPUT_DIR
