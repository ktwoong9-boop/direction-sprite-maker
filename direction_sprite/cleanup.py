"""Clean a saved job again from its AI originals, without a new image request."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from direction_sprite.actions import reclean_actions
from direction_sprite.generator import export_job_zip, reclean_sheet
from direction_sprite.history import load_recent_sheet
from direction_sprite.sheet import CLEAN_LABELS
from direction_sprite.walk import MOTIONS, reclean_motion

Log = Callable[[str], None]


def reclean_job(
    output_dir: Path,
    *,
    remove_background: bool,
    tolerance: int,
    strength: str,
    log: Log,
) -> list[str]:
    """Rewrite the standing, walk, and action sheets from the saved originals. Returns what was redone."""
    log(f"배경 다시 정리 시작 (강도: {CLEAN_LABELS.get(strength, strength)})")
    options = {"remove_background": remove_background, "tolerance": tolerance, "strength": strength, "log": log}
    done: list[str] = []
    if reclean_sheet(output_dir, **options):
        done.append("서 있는 시트")
    idle_frames = load_recent_sheet(output_dir).result.frames
    for spec in MOTIONS.values():
        if reclean_motion(output_dir, kind=spec.kind, idle_frames=idle_frames, **options):
            done.append(spec.label)
    if reclean_actions(output_dir, idle_frames=idle_frames, **options):
        done.append("행동")
    if not done:
        raise ValueError("다시 정리할 AI 원본 그림이 없습니다.")
    try:
        names = export_job_zip(output_dir, output_dir / "sprites.zip")
        log(f"전체 ZIP 저장: sprites.zip ({len(names)}개 파일)")
    except (OSError, ValueError) as exc:
        log(f"전체 ZIP 저장 실패: {exc}")
    log(f"배경 다시 정리 완료: {', '.join(done)}")
    return done
