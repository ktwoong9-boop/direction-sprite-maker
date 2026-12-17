"""Background workers for API calls."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PyQt6.QtCore import QThread, pyqtSignal

from direction_sprite.config import AppConfig
from direction_sprite.actions import ActionResult, generate_actions
from direction_sprite.cleanup import reclean_job
from direction_sprite.generator import FrameFile, GenerationResult, generate_sheet
from direction_sprite.openai_client import OpenAIError, test_api_key
from direction_sprite.tileset import TilesetResult, TilesetSettings, generate_tileset
from direction_sprite.npc import NpcSettings
from direction_sprite.npc_gen import (
    NpcBaseResult,
    NpcIdleResult,
    NpcWalkResult,
    generate_npc_base,
    generate_npc_idle,
    generate_npc_walk,
)
from direction_sprite.structure import StructureResult, StructureSettings, generate_structure
from direction_sprite.walk import WalkResult, generate_motion


class CallWorker(QThread):
    succeeded = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self, action: Callable[[], str]) -> None:
        super().__init__()
        self._action = action

    def run(self) -> None:
        try:
            self.succeeded.emit(self._action())
        except OpenAIError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:
            self.failed.emit(str(exc))


class CleanupWorker(QThread):
    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str)
    logged = pyqtSignal(str)

    def __init__(self, output_dir: Path, remove_background: bool, tolerance: int, strength: str) -> None:
        super().__init__()
        self._output_dir = output_dir
        self._remove_background = remove_background
        self._tolerance = tolerance
        self._strength = strength

    def run(self) -> None:
        try:
            done = reclean_job(
                self._output_dir,
                remove_background=self._remove_background,
                tolerance=self._tolerance,
                strength=self._strength,
                log=self.logged.emit,
            )
        except Exception as exc:
            self.failed.emit(str(exc))
            return
        self.succeeded.emit(done)


class GenerateWorker(QThread):
    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str)
    logged = pyqtSignal(str)

    def __init__(
        self,
        config: AppConfig,
        reference_path: Path,
        count: int,
        camera: str,
        extra: str,
        remove_background: bool,
        tolerance: int,
    ) -> None:
        super().__init__()
        self._config = config
        self._reference_path = reference_path
        self._count = count
        self._camera = camera
        self._extra = extra
        self._remove_background = remove_background
        self._tolerance = tolerance

    def run(self) -> None:
        try:
            result: GenerationResult = generate_sheet(
                self._config,
                reference_path=self._reference_path,
                count=self._count,
                camera=self._camera,
                extra=self._extra,
                remove_background=self._remove_background,
                tolerance=self._tolerance,
                log=self.logged.emit,
            )
        except OpenAIError as exc:
            self.failed.emit(str(exc))
            return
        except Exception as exc:
            self.failed.emit(str(exc))
            return
        self.succeeded.emit(result)


class WalkWorker(QThread):
    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str)
    logged = pyqtSignal(str)

    def __init__(
        self,
        config: AppConfig,
        idle_frames: list[FrameFile],
        output_dir: Path,
        count: int,
        camera: str,
        extra: str,
        remove_background: bool,
        tolerance: int,
        only: set[str] | None,
        mirror: bool = False,
        kinds: tuple[str, ...] = ("walk",),
        extras: dict[str, str] | None = None,
    ) -> None:
        super().__init__()
        self._config = config
        self._idle_frames = idle_frames
        self._output_dir = output_dir
        self._count = count
        self._camera = camera
        self._extra = extra
        self._extras = extras or {}
        self._remove_background = remove_background
        self._tolerance = tolerance
        self._only = only
        self._mirror = mirror
        self._kinds = kinds
        self._cancel = False

    def cancel(self) -> None:
        self._cancel = True

    def run(self) -> None:
        results: dict[str, WalkResult] = {}
        try:
            for kind in self._kinds:
                if self._cancel:
                    break
                note = self._extras.get(kind, self._extra)
                results[kind] = generate_motion(
                    self._config,
                    kind=kind,
                    idle_frames=self._idle_frames,
                    output_dir=self._output_dir,
                    count=self._count,
                    camera=self._camera,
                    extra=note,
                    remove_background=self._remove_background,
                    tolerance=self._tolerance,
                    only=self._only,
                    log=self.logged.emit,
                    should_cancel=lambda: self._cancel,
                    mirror=self._mirror,
                )
        except OpenAIError as exc:
            self.failed.emit(str(exc))
            return
        except Exception as exc:
            self.failed.emit(str(exc))
            return
        self.succeeded.emit(results)


class ActionWorker(QThread):
    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str)
    logged = pyqtSignal(str)

    def __init__(
        self,
        config: AppConfig,
        idle_frames: list[FrameFile],
        output_dir: Path,
        camera: str,
        extra: str,
        remove_background: bool,
        tolerance: int,
        only: set[str] | None,
    ) -> None:
        super().__init__()
        self._config = config
        self._idle_frames = idle_frames
        self._output_dir = output_dir
        self._camera = camera
        self._extra = extra
        self._remove_background = remove_background
        self._tolerance = tolerance
        self._only = only
        self._cancel = False

    def cancel(self) -> None:
        self._cancel = True

    def run(self) -> None:
        try:
            result: ActionResult = generate_actions(
                self._config,
                idle_frames=self._idle_frames,
                output_dir=self._output_dir,
                camera=self._camera,
                extra=self._extra,
                remove_background=self._remove_background,
                tolerance=self._tolerance,
                only=self._only,
                log=self.logged.emit,
                should_cancel=lambda: self._cancel,
            )
        except OpenAIError as exc:
            self.failed.emit(str(exc))
            return
        except Exception as exc:
            self.failed.emit(str(exc))
            return
        self.succeeded.emit(result)


class TilesetWorker(QThread):
    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str)
    logged = pyqtSignal(str)

    def __init__(
        self,
        config: AppConfig,
        settings: TilesetSettings,
        reference_path: Path | None,
    ) -> None:
        super().__init__()
        self._config = config
        self._settings = settings
        self._reference_path = reference_path

    def run(self) -> None:
        try:
            result: TilesetResult = generate_tileset(
                self._config,
                self._settings,
                reference_path=self._reference_path,
                log=self.logged.emit,
            )
        except (OpenAIError, ValueError) as exc:
            self.failed.emit(str(exc))
            return
        except Exception as exc:
            self.failed.emit(str(exc))
            return
        self.succeeded.emit(result)


class StructureWorker(QThread):
    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str)
    logged = pyqtSignal(str)

    def __init__(
        self,
        config: AppConfig,
        settings: StructureSettings,
        reference_path: Path | None,
    ) -> None:
        super().__init__()
        self._config = config
        self._settings = settings
        self._reference_path = reference_path

    def run(self) -> None:
        try:
            result: StructureResult = generate_structure(
                self._config,
                self._settings,
                reference_path=self._reference_path,
                log=self.logged.emit,
            )
        except (OpenAIError, ValueError) as exc:
            self.failed.emit(str(exc))
            return
        except Exception as exc:
            self.failed.emit(str(exc))
            return
        self.succeeded.emit(result)


class NpcBaseWorker(QThread):
    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str)
    logged = pyqtSignal(str)

    def __init__(self, config: AppConfig, settings: NpcSettings) -> None:
        super().__init__()
        self._config = config
        self._settings = settings

    def run(self) -> None:
        try:
            result: NpcBaseResult = generate_npc_base(
                self._config,
                self._settings,
                log=self.logged.emit,
            )
        except (OpenAIError, ValueError) as exc:
            self.failed.emit(str(exc))
            return
        except Exception as exc:
            self.failed.emit(str(exc))
            return
        self.succeeded.emit(result)


class NpcIdleWorker(QThread):
    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str)
    logged = pyqtSignal(str)

    def __init__(self, config: AppConfig, settings: NpcSettings, base) -> None:
        super().__init__()
        self._config = config
        self._settings = settings
        self._base = base

    def run(self) -> None:
        try:
            result: NpcIdleResult = generate_npc_idle(
                self._config,
                self._settings,
                self._base,
                log=self.logged.emit,
            )
        except (OpenAIError, ValueError) as exc:
            self.failed.emit(str(exc))
            return
        except Exception as exc:
            self.failed.emit(str(exc))
            return
        self.succeeded.emit(result)


class NpcWalkWorker(QThread):
    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str)
    logged = pyqtSignal(str)

    def __init__(
        self,
        config: AppConfig,
        settings: NpcSettings,
        idle: dict,
    ) -> None:
        super().__init__()
        self._config = config
        self._settings = settings
        self._idle = idle

    def run(self) -> None:
        try:
            result: NpcWalkResult = generate_npc_walk(
                self._config,
                self._settings,
                self._idle,
                log=self.logged.emit,
            )
        except (OpenAIError, ValueError) as exc:
            self.failed.emit(str(exc))
            return
        except Exception as exc:
            self.failed.emit(str(exc))
            return
        self.succeeded.emit(result)


def connection_worker(api_key: str) -> CallWorker:
    return CallWorker(lambda: test_api_key(api_key))
