"""AI generation for NPC base (front), idle (2x2), and walk (per-facing strips)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw

from direction_sprite.config import AppConfig
from direction_sprite.generator import FrameFile
from direction_sprite.layout import CAMERAS, walk_order
from direction_sprite.npc import (
    FORM_ANIMAL,
    FORM_AUTO,
    FORM_CHARACTER,
    FORM_OBJECT,
    DialogueFaceSettings,
    NpcSettings,
    npc_camera_prompt,
)
from direction_sprite.npc_library import make_dialogue_face
from direction_sprite.openai_client import edit_character_sheet
from direction_sprite.sheet import (
    SIDE_LABELS,
    clean_sprite_sheet,
    clear_edge_bleed,
    clipped_sides,
    slice_turnaround_grid,
    slice_walk_cycle,
    solidify_alpha,
)
from direction_sprite.structure import (
    DEFAULT_CAMERA,
    GUIDE_FILL,
    align_structure_frames,
    clamp_picture,
)
from direction_sprite.walk import (
    FACE_LOCK,
    PROPORTION_LOCK,
    align_to_feet,
    generate_motion,
    match_clips_by_facing,
    mirror_walk_strip,
    reference_height,
)

ATLAS_SIZE = 1024
# Larger creatures need more pixels per facing so ears/trunks do not cross seams.
LARGE_IDLE_SPAN = 2.5
HUGE_IDLE_SPAN = 4.0
DEFAULT_IDLE_GUTTER = 32
WALK_PHASES = 4
# Idle sheet: N E / S W
IDLE_ORDER = ("N", "E", "S", "W")
_GUIDE = (180, 190, 200, 255)
# Crisp black ink outlines (먹선) for RPG NPC sprites.
INK_OUTLINE_LOCK = (
    "Draw with crisp, high-contrast black ink outlines (clean 먹선) on the silhouette "
    "and all inner details. "
    "Line weight stays even and sharp — no soft glow, no blurry edges, no sketchy double lines, "
    "no gray fringe, and no watercolor bleed outside the ink."
)
INK_OUTLINE_HUMAN = (
    INK_OUTLINE_LOCK
    + " Outline face, hair, clothes, hands, and shoes clearly."
)
INK_OUTLINE_ANIMAL = (
    INK_OUTLINE_LOCK
    + " Outline fur, scales, feathers, claws, beak, snout, and tail clearly."
)
PROPORTION_KEEP = (
    "Keep a readable RPG character proportion: natural head-to-body ratio, "
    "not chibi, not oversized head, not shortened legs. "
    "When turning or walking, scale the whole body uniformly so proportions never drift."
)
ANIMAL_LOCK = (
    "The subject is a real animal or creature, painted like a wildlife / prop sprite, "
    "NOT a person and NOT an anthropomorphic character. "
    "Keep a pure animal body and natural anatomy. "
    "Do NOT humanize: no bipedal human stance, no human face, no human hands, "
    "no clothes, hats, jewelry, glasses, scarves, backpacks, belts, shoes, or handheld props. "
    "No kemonomimi, no furry mascot design, no chibi animal-person hybrid. "
    "Walk on its natural number of legs (four legs for quadrupeds), never stand upright like a person."
)
OBJECT_LOCK = (
    "The subject is an inanimate object or prop, painted like a game prop sprite, "
    "NOT a person, NOT an animal, and NOT a mascot character. "
    "Do NOT add a face, eyes, mouth, arms, hands, legs, or clothes unless the subject text explicitly asks for them. "
    "Keep the object's real shape, material, and proportions."
)
SIZE_LOCK = (
    "Keep the same overall body size in every cell or phase. "
    "Head, torso/body, and legs (or equivalent limbs) must keep the same relative proportions — "
    "do not enlarge the head, shorten the legs, or squash the body when the facing or pose changes. "
    "Scale the whole figure uniformly if it must shrink to fit."
)
# Subject words that should stay as animals (KR + EN). Explicit human words cancel this.
_ANIMAL_WORDS = (
    "뱀", "동물", "개", "강아지", "고양이", "냥이", "말", "소", "돼지", "양", "염소", "닭", "병아리",
    "새", "참새", "독수리", "올빼미", "펭귄", "물고기", "상어", "고래", "문어", "오징어",
    "토끼", "쥐", "햄스터", "여우", "늑대", "곰", "사자", "호랑이", "표범", "치타", "코끼리",
    "기린", "사슴", "다람쥐", "너구리", "너굴", "판다", "코알라", "캥거루", "악어", "도마뱀",
    "거북", "개구리", "두꺼비", "거미", "벌", "나비", "잠자리", "개미", "곤충", "벌레",
    "공룡", "용", "드래곤", "유니콘", "페가수스", "불사조", "봉황", "학", "까마귀", "비둘기",
    "snake", "serpent", "animal", "creature", "beast", "wildlife", "dog", "puppy", "cat", "kitten",
    "horse", "cow", "pig", "sheep", "goat", "chicken", "bird", "eagle", "owl", "penguin",
    "fish", "shark", "whale", "octopus", "rabbit", "bunny", "mouse", "rat", "fox", "wolf",
    "bear", "lion", "tiger", "leopard", "elephant", "deer", "squirrel", "raccoon", "panda",
    "crocodile", "lizard", "turtle", "frog", "spider", "insect", "bug", "dinosaur", "dragon",
    "고슴도치", "수달", "족제비", "두더지", "박쥐", "원숭이", "고릴라", "하마", "코뿔소", "낙타",
    "얼룩말", "알파카", "라마", "오리", "거위", "백조", "앵무새", "갈매기", "홍학", "게", "새우",
    "가재", "해파리", "불가사리", "달팽이", "지렁이", "전갈", "슬라임", "멧돼지", "들소", "물개",
    "바다표범", "펠리컨", "카멜레온", "이구아나", "도롱뇽", "고라니", "노루", "산양", "버팔로",
    "hedgehog", "otter", "weasel", "mole", "bat", "monkey", "ape", "gorilla", "hippo", "rhino",
    "camel", "zebra", "alpaca", "llama", "duck", "goose", "swan", "parrot", "seagull", "crab",
    "shrimp", "lobster", "jellyfish", "snail", "worm", "scorpion", "slime", "boar", "bison", "seal",
)
_HUMAN_OVERRIDE = (
    "사람", "인간", "남성", "여성", "남자", "여자", "아이", "소녀", "소년", "상인", "경비",
    "기사", "마법사", "바리스타", "점원", "주민", "npc사람",
    "person", "human", "woman", "boy", "girl", "merchant", "guard", "knight", "mage",
)
# Hints anywhere in subject or 추가 안내 that state the intended form outright.
_CHARACTER_HINTS = (
    "의인화", "사람형", "인간형", "캐릭터형", "수인", "이족보행", "두 발로", "옷을 입은",
    "anthropomorphic", "humanoid", "furry", "mascot",
)
_ANIMAL_HINTS = (
    "진짜 동물", "실제 동물", "순수 동물", "리얼 동물", "자연 그대로", "야생",
    "real animal", "realistic animal", "pure animal", "wild animal",
)
_OBJECT_WORDS = (
    "사물", "물체", "상자", "보물상자", "항아리", "화분", "바위", "돌덩이", "수레", "램프",
    "등불", "나무통", "술통", "의자", "표지판", "깃발", "허수아비",
    "object", "prop", "crate", "chest", "barrel", "pot", "boulder", "rock", "lamp", "cart",
)


@dataclass
class NpcBaseResult:
    output_dir: Path
    base_path: Path
    base: Image.Image
    settings: NpcSettings


@dataclass
class NpcIdleResult:
    output_dir: Path
    sheet_path: Path
    idle: dict[str, Image.Image]
    settings: NpcSettings


@dataclass
class NpcWalkResult:
    output_dir: Path
    sheet_path: Path
    walk: dict[str, list[Image.Image]]
    settings: NpcSettings
    idle: dict[str, Image.Image] | None = None


def generate_npc_base(config: AppConfig, settings: NpcSettings, *, log) -> NpcBaseResult:
    normalized = settings.normalized()
    if not normalized.subject:
        raise ValueError("NPC가 무엇인지 입력하세요.")
    if normalized.camera not in {DEFAULT_CAMERA, "side", "topdown", "iso"}:
        normalized.camera = DEFAULT_CAMERA
    output_dir = _make_dir(config, "base")
    guide = _render_base_guide(normalized)
    guide_path = output_dir / "guide.png"
    guide_path.write_bytes(_png_bytes(guide))
    prompt = _base_prompt(normalized)
    (output_dir / "prompt.txt").write_text(prompt, encoding="utf-8")
    log("NPC 정면 이미지 편집을 요청합니다.")
    raw = edit_character_sheet(
        config.api_key,
        images=[("guide.png", guide_path.read_bytes(), "image/png")],
        prompt=prompt,
        model=config.image_model,
        size=f"{ATLAS_SIZE}x{ATLAS_SIZE}",
        quality=config.image_quality,
    )
    painted = _finalize_npc_art(Image.open(BytesIO(raw)).convert("RGBA"))
    _warn_clipped(painted, "정면 이미지", log)
    cells = _slice_grid(painted, 1, 1)
    base = align_structure_frames(cells)[0]
    base_path = output_dir / "base.png"
    base.save(base_path, format="PNG")
    _write_settings_manifest(output_dir, "npc_base", normalized, extra={"base": "base.png"})
    log(f"NPC 정면 저장: {output_dir}")
    return NpcBaseResult(output_dir, base_path, base, normalized)


def generate_npc_idle(
    config: AppConfig,
    settings: NpcSettings,
    base: Image.Image,
    *,
    log,
) -> NpcIdleResult:
    normalized = settings.normalized()
    if not normalized.subject:
        raise ValueError("NPC가 무엇인지 입력하세요.")
    if base is None:
        raise ValueError("먼저 정면 이미지를 만드세요.")
    if normalized.camera not in {DEFAULT_CAMERA, "side", "topdown", "iso"}:
        normalized.camera = DEFAULT_CAMERA
    output_dir = _make_dir(config, "idle")
    guide = _render_idle_guide(normalized)
    guide_path = output_dir / "guide.png"
    guide_path.write_bytes(_png_bytes(guide))
    ref_path = output_dir / "reference_front.png"
    base.convert("RGBA").save(ref_path, format="PNG")
    prompt = _idle_prompt(normalized)
    (output_dir / "prompt.txt").write_text(prompt, encoding="utf-8")
    atlas = _idle_atlas_size(normalized)
    gutter = _idle_seam_gutter(normalized, atlas)
    log(f"NPC 정지(상하좌우) 이미지 편집을 요청합니다. ({atlas}px, 틈새 {gutter}px)")
    raw = edit_character_sheet(
        config.api_key,
        images=[
            ("guide.png", guide_path.read_bytes(), "image/png"),
            ("reference.png", ref_path.read_bytes(), "image/png"),
        ],
        prompt=prompt,
        model=config.image_model,
        size=f"{atlas}x{atlas}",
        quality=config.image_quality,
    )
    painted = _finalize_npc_art(Image.open(BytesIO(raw)).convert("RGBA"))
    sheet_path = output_dir / "sheet.png"
    sheet_path.write_bytes(_png_bytes(painted))
    _warn_clipped(painted, "정지 시트", log)
    idle = slice_idle_sheet(painted, base, seam_gutter=gutter)
    frame_dir = output_dir / "idle"
    frame_dir.mkdir(parents=True, exist_ok=True)
    for code, image in idle.items():
        image.save(frame_dir / f"{code}.png", format="PNG")
    face = make_dialogue_face(idle.get("S") or next(iter(idle.values())), normalized.dialogue_face.mode)
    face.save(output_dir / "dialogue_face.png", format="PNG")
    _write_idle_manifest(output_dir, normalized, atlas=atlas, seam_gutter=gutter)
    log(f"NPC 정지 저장: {output_dir}")
    return NpcIdleResult(output_dir, sheet_path, idle, normalized)


def generate_npc_walk(
    config: AppConfig,
    settings: NpcSettings,
    idle: dict[str, Image.Image],
    *,
    log,
) -> NpcWalkResult:
    """Build walk like the sheet tab: per-facing 2x2 strips, foot align, E mirrored from W."""
    normalized = settings.normalized()
    if not idle:
        raise ValueError("먼저 정지 이미지를 만드세요.")
    missing = [code for code in ("S", "W", "N", "E") if code not in idle]
    if missing:
        raise ValueError(f"정지 방향이 부족합니다: {', '.join(missing)}")

    camera = normalized.camera if normalized.camera in CAMERAS else DEFAULT_CAMERA
    output_dir = _make_dir(config, "walk")
    idle_dir = output_dir / "idle"
    idle_dir.mkdir(parents=True, exist_ok=True)
    idle_files: list[FrameFile] = []
    for index, direction in enumerate(walk_order(4), start=1):
        path = idle_dir / f"{direction.code}.png"
        idle[direction.code].save(path, format="PNG")
        idle_files.append(FrameFile(index, direction.code, direction.label, path))
    idle["S"].save(output_dir / "reference.png", format="PNG")

    log("NPC 걷기를 시트 탭과 같은 방식으로 만듭니다 (방향별 2×2, 발 맞춤, 동=서 대칭).")
    walk_extra = _walk_extra(normalized)
    result = generate_motion(
        config,
        kind="walk",
        idle_frames=idle_files,
        output_dir=output_dir,
        count=4,
        camera=camera,
        extra=walk_extra,
        remove_background=False,
        tolerance=28,
        only=None,
        log=log,
        mirror=True,
    )
    walk: dict[str, list[Image.Image]] = {}
    for frame in result.frames:
        with Image.open(frame.path) as source:
            image = source.convert("RGBA")
            image.load()
        walk.setdefault(frame.code, []).append(image)
    if not walk:
        detail = "; ".join(f"{code}: {message}" for code, message in result.errors.items())
        raise ValueError(detail or "걷기 시트를 만들지 못했습니다.")
    strip_dir = output_dir / "walk" / "strips"
    for code in ("S", "W", "N"):
        path = strip_dir / f"{code}_raw.png"
        if path.is_file():
            with Image.open(path) as source:
                _warn_clipped(source, f"걷기 {code} 스트립", log)

    # Per facing cells (no shared width pad), one body-height target (stable proportions).
    target = reference_height([idle["S"]]) if "S" in idle else reference_height(list(idle.values()))
    idle_matched, walk, _cell = match_clips_by_facing(idle, walk, target_height=target)
    for code, image in idle_matched.items():
        image.save(idle_dir / f"{code}.png", format="PNG")
    if "S" in idle_matched:
        idle_matched["S"].save(output_dir / "reference.png", format="PNG")
    frame_dir = output_dir / "frames"
    frame_dir.mkdir(parents=True, exist_ok=True)
    for code, frames in walk.items():
        for index, image in enumerate(frames, start=1):
            image.save(frame_dir / f"{code}_{index:02d}.png", format="PNG")
    sheet_path = result.sheet_path or (output_dir / "walk" / "walk_sheet.png")
    _write_walk_manifest(output_dir, normalized, list(walk.keys()), result.errors)
    log(f"NPC 걷기 저장: {output_dir}")
    return NpcWalkResult(output_dir, sheet_path, walk, normalized, idle=idle_matched)


def reslice_walk_job(
    folder: Path,
    idle: dict[str, Image.Image],
) -> tuple[dict[str, Image.Image], dict[str, list[Image.Image]]]:
    """Re-cut a finished walk job from its saved strips (no API) and overwrite its frames."""
    folder = Path(folder)
    strip_dir = folder / "walk" / "strips"
    walk: dict[str, list[Image.Image]] = {}
    for code in ("S", "W", "N"):
        path = strip_dir / f"{code}_raw.png"
        if not path.is_file():
            path = strip_dir / f"{code}.png"
        if not path.is_file():
            continue
        with Image.open(path) as source:
            strip = source.convert("RGBA")
        walk[code] = [clear_edge_bleed(cell) for cell in slice_walk_cycle(strip, WALK_PHASES)]
        if code == "W":
            walk["E"] = [
                clear_edge_bleed(cell)
                for cell in slice_walk_cycle(mirror_walk_strip(strip), WALK_PHASES)
            ]
    if not walk:
        raise ValueError("다시 나눌 걷기 스트립이 없습니다.")
    target = reference_height([idle["S"]]) if "S" in idle else reference_height(list(idle.values()))
    idle_matched, walk, _cell = match_clips_by_facing(idle, walk, target_height=target)
    frame_dir = folder / "frames"
    frame_dir.mkdir(parents=True, exist_ok=True)
    for code, frames in walk.items():
        for index, image in enumerate(frames, start=1):
            image.save(frame_dir / f"{code}_{index:02d}.png", format="PNG")
    return idle_matched, walk


def _warn_clipped(image: Image.Image, label: str, log) -> list[str]:
    sides = clipped_sides(image)
    if sides:
        names = ", ".join(SIDE_LABELS[side] for side in sides)
        log(
            f"⚠ {label}: 그림이 캔버스 {names} 끝에 닿아 원본부터 잘렸을 수 있습니다. "
            "다시 생성하거나 그림 크기(가로/세로 칸)를 키워 주세요."
        )
    return sides


def resolve_form(settings: NpcSettings) -> str:
    """Chosen form, or a guess from subject + 추가 안내 when left on 자동."""
    if settings.form in {FORM_ANIMAL, FORM_OBJECT, FORM_CHARACTER}:
        return settings.form
    subject = settings.subject.strip().lower()
    text = f"{subject} {settings.motion.strip().lower()}"
    if any(word in text for word in _CHARACTER_HINTS):
        return FORM_CHARACTER
    if any(word in text for word in _ANIMAL_HINTS):
        return FORM_ANIMAL
    if any(word in subject for word in _HUMAN_OVERRIDE):
        return FORM_CHARACTER
    if any(word in subject for word in _ANIMAL_WORDS):
        return FORM_ANIMAL
    if any(word in subject for word in _OBJECT_WORDS):
        return FORM_OBJECT
    return FORM_CHARACTER


def _form_lock(form: str) -> str:
    return OBJECT_LOCK if form == FORM_OBJECT else ANIMAL_LOCK


def _base_prompt(settings: NpcSettings) -> str:
    subject = settings.subject
    extra = settings.motion.strip()
    picture_w = clamp_picture(settings.picture_width)
    picture_h = clamp_picture(settings.picture_height)
    form = resolve_form(settings)
    animal = form != FORM_CHARACTER
    if form == FORM_OBJECT:
        lines = [
            "Paint one RPG game prop object on a transparent background.",
            "Single full view of the whole object only, resting on the ground.",
            OBJECT_LOCK,
            INK_OUTLINE_ANIMAL,
            npc_camera_prompt(settings.camera),
            "The pale gray corner marks and heavy bottom line frame the picture area.",
            "Draw the object large so its base sits on the bottom line and the top reaches the marks.",
            f"Picture area about {picture_w:g} by {picture_h:g} game tiles.",
            "No floor, soft drop shadow, text, labels, or the guide marks in the final paint.",
            f"The object is: {subject}.",
            "Cel-shaded or flat color fill inside the ink lines is fine; the ink itself must stay jet-black and sharp.",
        ]
    elif animal:
        lines = [
            "Paint one RPG game creature on a transparent background, like a wildlife prop sprite.",
            "Single full-body view only. Natural resting pose for that animal, on all its natural legs.",
            ANIMAL_LOCK,
            INK_OUTLINE_ANIMAL,
            "Keep the animal's natural proportions. Do not invent a humanoid torso or arms.",
            npc_camera_prompt(settings.camera),
            "The pale gray corner marks and heavy bottom line frame the picture area.",
            "Draw the creature large so the feet or belly sit on the bottom line and the top reaches the marks.",
            f"Picture area about {picture_w:g} by {picture_h:g} game tiles.",
            "No floor, soft drop shadow, text, labels, or the guide marks in the final paint.",
            f"The creature is: {subject}.",
            "Cel-shaded or flat color fill inside the ink lines is fine; the ink itself must stay jet-black and sharp.",
        ]
    else:
        lines = [
            "Paint one RPG NPC character on a transparent background.",
            "Single full-body front view only. Standing idle, arms relaxed.",
            INK_OUTLINE_HUMAN,
            PROPORTION_KEEP,
            npc_camera_prompt(settings.camera),
            "The pale gray corner marks and heavy bottom line frame the picture area.",
            "Draw the figure large so the feet sit on the bottom line and the head reaches the top marks.",
            f"Picture area about {picture_w:g} by {picture_h:g} game tiles.",
            "No floor, soft drop shadow, text, labels, or the guide marks in the final paint.",
            f"The NPC is: {subject}.",
            "Readable face and outfit suitable for a village / shop RPG scene.",
            "Cel-shaded or flat color fill inside the ink lines is fine; the ink itself must stay jet-black and sharp.",
        ]
    if extra:
        lines.append(f"Extra details: {extra}.")
        if animal:
            lines.append(
                "Extra details must not add clothes, jewelry, or human accessories unless the subject text explicitly requires them."
            )
    style = settings.style.strip()
    if style:
        lines.append(
            f"Art style: {style}. Still keep crisp black ink outlines"
            + (
                " and the plain object shape."
                if form == FORM_OBJECT
                else " and a pure animal body." if animal else " and locked body proportions."
            )
        )
    else:
        lines.append(
            "Art style: clean game sprite illustration with sharp black outlines and flat readable colors."
        )
    return "\n".join(lines)


def _idle_prompt(settings: NpcSettings) -> str:
    subject = settings.subject
    extra = settings.motion.strip()
    picture_w = clamp_picture(settings.picture_width)
    picture_h = clamp_picture(settings.picture_height)
    form = resolve_form(settings)
    animal = form != FORM_CHARACTER
    lines = [
        "Edit the attached front-view reference into one game-ready turnaround sprite sheet.",
        "Image 2 is the front reference. Keep the same identity, colors, silhouette, and proportions.",
    ]
    if animal:
        lines.extend(
            [
                _form_lock(form),
                SIZE_LOCK,
                INK_OUTLINE_ANIMAL,
                "Match Image 2's exact shape in every cell. Do not grow arms, clothes, or a human face while turning."
                if form == FORM_OBJECT
                else "Match Image 2's exact animal anatomy in every cell. Do not grow arms, clothes, or a human face while turning.",
                "Copy Image 2's ink outline weight and blackness in every cell — outlines must stay crisp.",
            ]
        )
    else:
        lines.extend(
            [
                PROPORTION_LOCK.replace("Image 1", "Image 2"),
                FACE_LOCK.replace("Image 1", "Image 2"),
                SIZE_LOCK,
                INK_OUTLINE_HUMAN,
                "Match Image 2's exact head-to-body ratio, torso length, leg length, and limb thickness in every cell. "
                "Do not enlarge the head or shorten the legs when the body turns.",
                "Copy Image 2's ink outline weight and blackness in every cell — outlines must stay crisp.",
            ]
        )
    lines.extend(
        [
            "The sheet is 2 columns by 2 rows of equal cells. Cell order: north, east / south, west.",
            "Full body in every cell, the same scale, contact on the same ground line, top at the same height.",
            "CRITICAL: leave a clear transparent gutter between cells. "
            "Ears, trunks, tusks, tails, wings, and limbs must NEVER cross a cell border or touch a neighbor.",
            "Each figure must fit entirely inside its own cell with empty margin on all four sides.",
            "Leave headroom: ears, antlers, hats, and hair must not touch or cross the top of the cell.",
            "Do not merge or overlap neighboring poses.",
            npc_camera_prompt(settings.camera),
            "Same subject in every cell. Only facing changes.",
            "North = back view, East = right profile, South = front view, West = left profile.",
            "The pale gray corner marks and heavy bottom line frame the picture area inside each cell.",
            "Pale vertical and horizontal divider bands mark the gutters — keep those bands empty.",
            "Draw the figure large inside its marks, but keep it inside the marks; do not spill past them.",
            "Scale the whole body down slightly if needed so the top of the head or ears stays below the top marks.",
            f"Picture area about {picture_w:g} by {picture_h:g} game tiles.",
            "No floor, soft drop shadow, text, labels, grid lines, or the guide marks in the final paint.",
            "The background of every cell is fully transparent.",
            f"The subject is: {subject}.",
            "Idle pose suitable for a field RPG scene.",
        ]
    )
    if extra:
        lines.append(f"Extra details: {extra}.")
    style = settings.style.strip()
    if style:
        lines.append(
            f"Art style: {style}. Still keep crisp black ink outlines and Image 2's proportions."
        )
    return "\n".join(lines)


def _walk_extra(settings: NpcSettings) -> str:
    form = resolve_form(settings)
    if form == FORM_OBJECT:
        bits = [
            OBJECT_LOCK,
            SIZE_LOCK,
            "Match the attached idle facing's exact shape; never add a face, limbs, or clothes.",
            "Keep crisp jet-black ink outlines (먹선) with the same line weight as the idle reference; no blurry edges.",
            "Move the object as an object would (slight hop, wobble, roll, or slide) — never grow legs to walk.",
        ]
    elif form == FORM_ANIMAL:
        bits = [
            ANIMAL_LOCK,
            SIZE_LOCK,
            "Match the attached idle facing's exact animal anatomy; never add human limbs, clothes, or jewelry.",
            "Keep crisp jet-black ink outlines (먹선) with the same line weight as the idle reference; no blurry edges.",
            "Use a natural animal locomotion for this creature (walk, slither, hop, or fly) — not a human bipedal stride unless the animal truly walks on two legs.",
            "Scale the whole body uniformly in every phase; head/body/leg proportions must match the idle reference.",
        ]
    else:
        bits = [
            SIZE_LOCK,
            "Match the attached idle facing's exact head-to-body ratio; never enlarge the head or shorten the legs.",
            "Keep crisp jet-black ink outlines (먹선) with the same line weight as the idle reference; no blurry edges.",
            "Scale the whole body uniformly in every walk phase; do not change face, torso, or leg proportions.",
        ]
    note = settings.motion.strip()
    if note:
        bits.append(note)
    style = settings.style.strip()
    if style:
        bits.append(f"Art style note: {style}.")
    return " ".join(bits)


def _render_base_guide(settings: NpcSettings) -> Image.Image:
    return _render_grid_guide(1, 1, settings.picture_width, settings.picture_height)


def _render_idle_guide(settings: NpcSettings) -> Image.Image:
    return _render_grid_guide(2, 2, settings.picture_width, settings.picture_height)


def _render_grid_guide(cols: int, rows: int, picture_w: float, picture_h: float) -> Image.Image:
    atlas = _idle_atlas_size_for(picture_w, picture_h) if cols * rows > 1 else ATLAS_SIZE
    image = Image.new("RGBA", (atlas, atlas), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    cell_w = atlas // cols
    cell_h = atlas // rows
    pw = clamp_picture(picture_w)
    ph = clamp_picture(picture_h)
    # Multi-cell sheets keep a visible empty gutter so large bodies do not touch seams.
    fill = GUIDE_FILL
    if cols >= 2 or rows >= 2:
        span = max(pw, ph)
        fill = 0.72 if span >= HUGE_IDLE_SPAN else 0.80 if span >= LARGE_IDLE_SPAN else 0.86
        gutter = max(8, min(cell_w, cell_h) // 16)
        band = (160, 170, 180, 70)
        for col in range(1, cols):
            x0 = col * cell_w - gutter
            draw.rectangle((x0, 0, x0 + gutter * 2 - 1, atlas - 1), fill=band)
        for row in range(1, rows):
            y0 = row * cell_h - gutter
            draw.rectangle((0, y0, atlas - 1, y0 + gutter * 2 - 1), fill=band)
    for row in range(rows):
        for col in range(cols):
            left, top, box_w, box_h = _picture_box(cell_w, cell_h, pw, ph, fill=fill)
            origin_x = col * cell_w + left
            origin_y = row * cell_h + top
            rect = (origin_x, origin_y, origin_x + box_w - 1, origin_y + box_h - 1)
            _draw_bounds(draw, rect)
    return image


def _picture_box(
    cell_w: int,
    cell_h: int,
    picture_w: float,
    picture_h: float,
    *,
    fill: float = GUIDE_FILL,
) -> tuple[int, int, int, int]:
    usable_w = cell_w * fill
    usable_h = cell_h * fill
    ratio = picture_w / max(picture_h, 0.01)
    if usable_w / usable_h > ratio:
        box_h = usable_h
        box_w = usable_h * ratio
    else:
        box_w = usable_w
        box_h = usable_w / ratio
    box_w = max(8, int(round(box_w)))
    box_h = max(8, int(round(box_h)))
    left = (cell_w - box_w) // 2
    top = cell_h - box_h - int(cell_h * (1 - fill) / 2)
    return left, top, box_w, box_h


def _draw_bounds(draw: ImageDraw.ImageDraw, rect: tuple[int, int, int, int]) -> None:
    left, top, right, bottom = rect
    span = max(right - left, bottom - top)
    tick = max(10, min(span // 8, 36))
    draw.line((left, bottom, right, bottom), fill=_GUIDE, width=3)
    corners = (
        ((left, top + tick), (left, top), (left + tick, top)),
        ((right - tick, top), (right, top), (right, top + tick)),
        ((left, bottom - tick), (left, bottom), (left + tick, bottom)),
        ((right - tick, bottom), (right, bottom), (right, bottom - tick)),
    )
    for start, corner, end in corners:
        draw.line((*start, *corner), fill=_GUIDE, width=2)
        draw.line((*corner, *end), fill=_GUIDE, width=2)


def _slice_grid(sheet: Image.Image, cols: int, rows: int) -> list[Image.Image]:
    width, height = sheet.size
    cell_w = width // cols
    cell_h = height // rows
    cells: list[Image.Image] = []
    for row in range(rows):
        for col in range(cols):
            box = (col * cell_w, row * cell_h, (col + 1) * cell_w, (row + 1) * cell_h)
            cell = solidify_alpha(sheet.crop(box))
            cells.append(cell)
    return cells


def _idle_atlas_size_for(picture_w: float, picture_h: float) -> int:
    span = max(clamp_picture(picture_w), clamp_picture(picture_h))
    if span >= HUGE_IDLE_SPAN:
        return 2048
    if span >= LARGE_IDLE_SPAN:
        return 1536
    return ATLAS_SIZE


def _idle_atlas_size(settings: NpcSettings) -> int:
    return _idle_atlas_size_for(settings.picture_width, settings.picture_height)


def _idle_seam_gutter(settings: NpcSettings, atlas: int | None = None) -> int:
    """Side-seam inset in pixels. Horizontal cleanup uses a smaller derived value."""
    size = atlas or _idle_atlas_size(settings)
    cell = size // 2
    span = max(settings.picture_width, settings.picture_height)
    # Cap so large side gutters do not get mistaken for head-cropping top insets.
    if span >= HUGE_IDLE_SPAN:
        return min(96, max(DEFAULT_IDLE_GUTTER, cell // 10))
    if span >= LARGE_IDLE_SPAN:
        return min(72, max(28, cell // 12))
    return min(48, max(20, cell // 14))


def slice_idle_sheet(
    sheet: Image.Image,
    base: Image.Image | None,
    *,
    seam_gutter: int | None = None,
) -> dict[str, Image.Image]:
    """Slice a 2×2 idle sheet with seam gutters, then pin each facing to the base height."""
    gutter = DEFAULT_IDLE_GUTTER if seam_gutter is None else max(0, int(seam_gutter))
    cells = slice_turnaround_grid(sheet, 2, 2, seam_gutter=gutter)
    if len(cells) != 4:
        raise ValueError("정지 시트를 2×2로 나누지 못했습니다.")
    idle_raw = {code: cells[index] for index, code in enumerate(IDLE_ORDER)}
    if base is None:
        base = idle_raw.get("S") or next(iter(idle_raw.values()))
    return _align_idle_to_base(idle_raw, base)


def _align_idle_to_base(
    frames: dict[str, Image.Image],
    base: Image.Image,
) -> dict[str, Image.Image]:
    """Pin each idle facing to the base torso height on its own cell.

    One shared cell across facings pads a narrow silhouette inside a wide one
    (elongated animals). Separate cells keep every facing filling its frame.
    """
    order = [code for code in IDLE_ORDER if code in frames]
    if not order:
        return {}
    target = reference_height([base]) or reference_height([frames[code] for code in order])
    aligned: dict[str, Image.Image] = {}
    for code in order:
        placed, _cell, _body = align_to_feet(
            [frames[code]],
            target_height=target,
            scale_groups=[0],
            measured=[True],
        )
        aligned[code] = placed[0]
    return aligned


def _finalize_npc_art(image: Image.Image) -> Image.Image:
    """Clean haze without peeling dark ink outlines, then solidify soft edge pixels."""
    cleaned = clean_sprite_sheet(
        image,
        remove_background=True,
        tolerance=28,
        strength="light",  # fringe peel=0 so thin 먹선 is not eaten
    )
    return solidify_alpha(cleaned, threshold=160)


def _make_dir(config: AppConfig, kind: str) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    folder = config.resolved_output_dir() / "npcs" / f"{kind}_{stamp}"
    folder.mkdir(parents=True, exist_ok=False)
    return folder


def _png_bytes(image: Image.Image) -> bytes:
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _settings_payload(settings: NpcSettings) -> dict[str, object]:
    return {
        "subject": settings.subject,
        "motion": settings.motion,
        "width_tiles": settings.width_tiles,
        "height_tiles": settings.height_tiles,
        "picture_width": settings.picture_width,
        "picture_height": settings.picture_height,
        "style": settings.style,
        "camera": settings.camera,
        "behavior": settings.behavior,
        "speed": settings.speed,
        "facing": settings.facing,
        "dialogue_face": settings.dialogue_face.to_json(),
        "form": settings.form,
        "resolved_form": resolve_form(settings),
    }


def _write_settings_manifest(
    folder: Path,
    kind: str,
    settings: NpcSettings,
    *,
    extra: dict[str, object] | None = None,
) -> None:
    payload: dict[str, object] = {"kind": kind, **_settings_payload(settings)}
    if extra:
        payload.update(extra)
    (folder / "manifest.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _write_idle_manifest(
    folder: Path,
    settings: NpcSettings,
    *,
    atlas: int | None = None,
    seam_gutter: int | None = None,
) -> None:
    extra: dict[str, object] = {"directions": list(IDLE_ORDER)}
    if atlas is not None:
        extra["atlas"] = int(atlas)
    if seam_gutter is not None:
        extra["seam_gutter"] = int(seam_gutter)
    _write_settings_manifest(folder, "npc_idle", settings, extra=extra)


def _write_walk_manifest(
    folder: Path,
    settings: NpcSettings,
    codes: list[str],
    errors: dict[str, str] | None = None,
) -> None:
    _write_settings_manifest(
        folder,
        "npc_walk",
        settings,
        extra={
            "pipeline": "sheet_tab_per_facing",
            "directions": codes,
            "phases": WALK_PHASES,
            "mirror_east_from_west": True,
            "errors": errors or {},
        },
    )


def list_recent_npc_jobs(output_dir: Path, limit: int = 20) -> list[Path]:
    root = Path(output_dir) / "npcs"
    if not root.is_dir():
        return []
    found: list[tuple[float, Path]] = []
    for folder in root.iterdir():
        if not folder.is_dir():
            continue
        manifest = folder / "manifest.json"
        if not manifest.is_file():
            continue
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        kind = str(data.get("kind") or "")
        if kind not in {"npc_base", "npc_idle", "npc_walk"}:
            continue
        found.append((folder.stat().st_mtime, folder))
    found.sort(key=lambda item: item[0], reverse=True)
    return [folder for _mtime, folder in found[:limit]]


def load_recent_npc_job(folder: Path) -> dict[str, object]:
    """Load a recent base/idle/walk job so the panel can continue authoring."""
    path = Path(folder)
    data = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    kind = str(data.get("kind") or "")
    settings = NpcSettings(
        subject=str(data.get("subject") or ""),
        motion=str(data.get("motion") or ""),
        width_tiles=int(data.get("width_tiles") or 1),
        height_tiles=int(data.get("height_tiles") or 1),
        picture_width=float(data.get("picture_width") or 1.0),
        picture_height=float(data.get("picture_height") or 2.0),
        style=str(data.get("style") or ""),
        camera=str(data.get("camera") or DEFAULT_CAMERA),
        behavior=str(data.get("behavior") or "wander"),
        speed=float(data.get("speed") or 1.0),
        facing=str(data.get("facing") or "S"),
        form=str(data.get("form") or FORM_AUTO),
    ).normalized()
    settings.dialogue_face = DialogueFaceSettings.from_json(data.get("dialogue_face"))

    def _load(rel: Path) -> Image.Image | None:
        file_path = path / rel
        if not file_path.is_file():
            return None
        with Image.open(file_path) as source:
            image = source.convert("RGBA")
            image.load()
            return image

    base = _load(Path("base.png")) or _load(Path(str(data.get("base") or "base.png")))
    idle: dict[str, Image.Image] = {}
    for code in IDLE_ORDER:
        image = _load(Path("idle") / f"{code}.png")
        if image is not None:
            idle[code] = image
    sheet = _load(Path("sheet.png"))
    walk: dict[str, list[Image.Image]] = {}
    for code in ("S", "W", "N", "E"):
        frames: list[Image.Image] = []
        for index in range(1, WALK_PHASES + 1):
            image = _load(Path("frames") / f"{code}_{index:02d}.png")
            if image is None:
                image = _load(Path("walk") / "frames" / f"{code}_{index:02d}.png")
            if image is None:
                break
            frames.append(image)
        if frames:
            walk[code] = frames
    if kind == "npc_base" and base is None:
        raise ValueError("정면 이미지가 없습니다.")
    if kind == "npc_idle" and not idle:
        raise ValueError("정지 시트가 없습니다.")
    if kind == "npc_walk" and not walk:
        raise ValueError("걷기 시트가 없습니다.")
    if base is None and "S" in idle:
        base = idle["S"]
    seam_gutter = data.get("seam_gutter")
    try:
        seam_gutter_value = int(seam_gutter) if seam_gutter is not None else None
    except (TypeError, ValueError):
        seam_gutter_value = None
    return {
        "kind": kind,
        "settings": settings,
        "base": base,
        "idle": idle,
        "walk": walk,
        "sheet": sheet,
        "seam_gutter": seam_gutter_value,
        "folder": path,
        "label": f"{path.name} · {settings.subject or kind}",
    }
