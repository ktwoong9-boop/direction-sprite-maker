"""World links between saved maps: transfers, music, protagonist, dialogue."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


_OPPOSITE_FACING = {
    "N": "S",
    "S": "N",
    "E": "W",
    "W": "E",
    "NE": "SW",
    "SW": "NE",
    "NW": "SE",
    "SE": "NW",
}


def opposite_facing(facing: str) -> str:
    return _OPPOSITE_FACING.get(facing, "S")


@dataclass
class MapTransfer:
    """Step onto (from_x, from_y) on from_map to arrive on to_map."""

    from_map: str
    from_x: int
    from_y: int
    to_map: str
    to_x: int
    to_y: int
    facing: str = "S"

    def reversed(self) -> MapTransfer:
        return MapTransfer(
            from_map=self.to_map,
            from_x=self.to_x,
            from_y=self.to_y,
            to_map=self.from_map,
            to_x=self.from_x,
            to_y=self.from_y,
            facing=opposite_facing(self.facing),
        )


@dataclass
class DialogueChoice:
    """One player answer that continues to another dialogue node."""

    text: str
    next_id: str = ""


SPEAKER_NPC = "npc"
SPEAKER_HERO = "hero"


def normalize_speaker(value: str) -> str:
    text = str(value or "").strip().lower()
    if text in {SPEAKER_HERO, "player", "protagonist", "주인공"}:
        return SPEAKER_HERO
    return SPEAKER_NPC


@dataclass
class DialogueBranch:
    """One protagonist answer and the dialogue that follows it."""

    text: str
    beats: list["DialogueBeat"] = field(default_factory=list)


@dataclass
class DialogueBeat:
    """One authored line in conversation order."""

    speaker: str
    text: str
    choice: bool = False
    branches: list[DialogueBranch] = field(default_factory=list)


@dataclass
class DialogueNode:
    """One spoken beat. Choices branch; otherwise `next_id` continues or ends."""

    id: str
    text: str
    next_id: str = ""
    choices: list[DialogueChoice] = field(default_factory=list)
    speaker: str = SPEAKER_NPC


@dataclass
class NpcDialogue:
    """Dialogue graph for one placed NPC on a map (keyed by placement uid)."""

    map_name: str
    placement_uid: int
    lines: list[str] = field(default_factory=list)
    start: str = ""
    nodes: list[DialogueNode] = field(default_factory=list)
    script: list[DialogueBeat] = field(default_factory=list)

    def node_map(self) -> dict[str, DialogueNode]:
        return {node.id: node for node in self.nodes if node.id}

    def spoken_lines(self) -> list[str]:
        if self.nodes:
            return [node.text for node in self.nodes if node.text.strip()]
        return [line for line in self.lines if line.strip()]

    def start_node(self) -> DialogueNode | None:
        lookup = self.node_map()
        if self.start and self.start in lookup:
            return lookup[self.start]
        return self.nodes[0] if self.nodes else None


def nodes_from_lines(lines: list[str]) -> tuple[str, list[DialogueNode]]:
    """Turn a linear script into nodes that Space can walk in order."""
    return nodes_from_script([DialogueBeat(SPEAKER_NPC, line) for line in lines])


def _clone_beats(beats: list[DialogueBeat]) -> list[DialogueBeat]:
    return [
        DialogueBeat(
            speaker=beat.speaker,
            text=beat.text,
            choice=beat.choice,
            branches=[
                DialogueBranch(text=branch.text, beats=_clone_beats(branch.beats))
                for branch in beat.branches
            ],
        )
        for beat in beats
    ]


def clean_script(beats: list[DialogueBeat]) -> list[DialogueBeat]:
    """Normalize speakers and turn old consecutive choice flags into branches."""
    prepared: list[DialogueBeat] = []
    for beat in beats:
        text = beat.text.strip()
        if not text and not beat.branches:
            continue
        speaker = normalize_speaker(beat.speaker)
        branches = []
        for branch in beat.branches:
            branch_text = branch.text.strip()
            if not branch_text:
                continue
            branches.append(DialogueBranch(text=branch_text, beats=clean_script(branch.beats)))
        prepared.append(
            DialogueBeat(
                speaker=speaker,
                text=text,
                choice=bool(beat.choice) and speaker == SPEAKER_HERO,
                branches=branches,
            )
        )
    cleaned: list[DialogueBeat] = []
    index = 0
    while index < len(prepared):
        beat = prepared[index]
        next_index = index + 1
        flagged: list[DialogueBeat] = []
        while next_index < len(prepared) and prepared[next_index].choice and not prepared[next_index].branches:
            flagged.append(prepared[next_index])
            next_index += 1
        if flagged and not beat.branches:
            tail = clean_script(prepared[next_index:])
            beat.branches = [
                DialogueBranch(
                    text=choice.text,
                    beats=[DialogueBeat(SPEAKER_HERO, choice.text)] + _clone_beats(tail),
                )
                for choice in flagged
            ]
            cleaned.append(beat)
            return cleaned
        cleaned.append(beat)
        index += 1
    return cleaned


def nodes_from_script(beats: list[DialogueBeat]) -> tuple[str, list[DialogueNode]]:
    """Compile an ordered script, including per-answer branches, into playable nodes."""
    cleaned = clean_script(beats)
    nodes: list[DialogueNode] = []
    counter = 0

    def exits(start_id: str) -> tuple[list[DialogueNode], list[DialogueChoice]]:
        lookup = {node.id: node for node in nodes}
        end_nodes: list[DialogueNode] = []
        end_choices: list[DialogueChoice] = []
        seen: set[str] = set()
        stack = [start_id]
        while stack:
            node_id = stack.pop()
            if not node_id or node_id in seen or node_id not in lookup:
                continue
            seen.add(node_id)
            node = lookup[node_id]
            if node.choices:
                for choice in node.choices:
                    if choice.next_id:
                        stack.append(choice.next_id)
                    else:
                        end_choices.append(choice)
            elif node.next_id:
                stack.append(node.next_id)
            else:
                end_nodes.append(node)
        return end_nodes, end_choices

    def compile_list(items: list[DialogueBeat]) -> str:
        nonlocal counter
        start = ""
        open_nodes: list[DialogueNode] = []
        open_choices: list[DialogueChoice] = []
        for beat in items:
            counter += 1
            node = DialogueNode(id=f"n{counter}", text=beat.text, speaker=beat.speaker)
            nodes.append(node)
            if not start:
                start = node.id
            for previous in open_nodes:
                if not previous.next_id:
                    previous.next_id = node.id
            for choice in open_choices:
                if not choice.next_id:
                    choice.next_id = node.id
            open_nodes = []
            open_choices = []
            if beat.branches:
                node.next_id = ""
                for branch in beat.branches:
                    if branch.beats:
                        next_id = compile_list(branch.beats)
                        node.choices.append(DialogueChoice(text=branch.text, next_id=next_id))
                        branch_nodes, branch_choices = exits(next_id)
                        open_nodes.extend(branch_nodes)
                        open_choices.extend(branch_choices)
                    else:
                        choice = DialogueChoice(text=branch.text, next_id="")
                        node.choices.append(choice)
                        open_choices.append(choice)
            else:
                open_nodes = [node]
        return start

    start = compile_list(cleaned)
    return start, nodes


def script_from_nodes(nodes: list[DialogueNode]) -> list[DialogueBeat]:
    lookup = {node.id: node for node in nodes}
    beats: list[DialogueBeat] = []
    for node in nodes:
        branches = []
        for choice in node.choices:
            if not choice.text.strip():
                continue
            follow: list[DialogueBeat] = []
            next_id = choice.next_id
            seen: set[str] = set()
            while next_id and next_id in lookup and next_id not in seen:
                seen.add(next_id)
                child = lookup[next_id]
                follow.append(
                    DialogueBeat(
                        speaker=normalize_speaker(child.speaker),
                        text=child.text,
                        branches=[],
                    )
                )
                if child.choices:
                    break
                next_id = child.next_id
            branches.append(DialogueBranch(text=choice.text.strip(), beats=follow))
        beats.append(
            DialogueBeat(
                speaker=normalize_speaker(node.speaker),
                text=node.text,
                choice=False,
                branches=branches,
            )
        )
        if node.choices:
            break
    return beats


def beat_to_json(beat: DialogueBeat) -> dict[str, object]:
    payload: dict[str, object] = {
        "speaker": normalize_speaker(beat.speaker),
        "text": beat.text,
        "choice": bool(beat.choice),
    }
    if beat.branches:
        payload["branches"] = [
            {"text": branch.text, "beats": [beat_to_json(child) for child in branch.beats]}
            for branch in beat.branches
        ]
    return payload


def beat_from_json(raw: dict) -> DialogueBeat | None:
    text = str(raw.get("text") or "").strip()
    branches: list[DialogueBranch] = []
    for item in raw.get("branches") or []:
        if not isinstance(item, dict):
            continue
        branch_text = str(item.get("text") or "").strip()
        if not branch_text:
            continue
        child_beats = []
        for child in item.get("beats") or []:
            if isinstance(child, dict):
                parsed = beat_from_json(child)
                if parsed is not None:
                    child_beats.append(parsed)
        branches.append(DialogueBranch(text=branch_text, beats=child_beats))
    if not text and not branches:
        return None
    return DialogueBeat(
        speaker=normalize_speaker(str(raw.get("speaker") or SPEAKER_NPC)),
        text=text,
        choice=bool(raw.get("choice")),
        branches=branches,
    )


def script_line_count(beats: list[DialogueBeat]) -> int:
    total = 0
    for beat in beats:
        total += 1
        for branch in beat.branches:
            total += script_line_count(branch.beats)
    return total


def dialogue_from_json(item: dict) -> NpcDialogue:
    lines = [str(line) for line in item.get("lines") or [] if str(line).strip()]
    nodes: list[DialogueNode] = []
    for raw in item.get("nodes") or []:
        if not isinstance(raw, dict):
            continue
        node_id = str(raw.get("id") or "").strip()
        if not node_id:
            continue
        choices = []
        for choice in raw.get("choices") or []:
            if not isinstance(choice, dict):
                continue
            text = str(choice.get("text") or "").strip()
            if not text:
                continue
            choices.append(DialogueChoice(text=text, next_id=str(choice.get("next") or "").strip()))
        nodes.append(
            DialogueNode(
                id=node_id,
                text=str(raw.get("text") or "").strip(),
                next_id=str(raw.get("next") or "").strip(),
                choices=choices,
                speaker=normalize_speaker(str(raw.get("speaker") or SPEAKER_NPC)),
            )
        )
    script: list[DialogueBeat] = []
    for raw in item.get("script") or []:
        if not isinstance(raw, dict):
            continue
        parsed = beat_from_json(raw)
        if parsed is not None:
            script.append(parsed)
    start = str(item.get("start") or "").strip()
    if script:
        start, nodes = nodes_from_script(script)
    elif not nodes and lines:
        start, nodes = nodes_from_lines(lines)
        script = [DialogueBeat(SPEAKER_NPC, line) for line in lines]
    elif nodes and not script:
        script = script_from_nodes(nodes)
    if nodes and start not in {node.id for node in nodes}:
        start = nodes[0].id
    if not lines:
        lines = [node.text for node in nodes if node.text.strip()]
    return NpcDialogue(
        map_name=str(item.get("map") or ""),
        placement_uid=int(item.get("uid") or 0),
        lines=lines,
        start=start,
        nodes=nodes,
        script=script,
    )


def dialogue_to_json(item: NpcDialogue) -> dict[str, object]:
    start = item.start
    nodes = list(item.nodes)
    if not nodes and item.lines:
        start, nodes = nodes_from_lines(item.lines)
    payload: dict[str, object] = {
        "map": item.map_name,
        "uid": item.placement_uid,
        "lines": item.spoken_lines(),
    }
    script = list(item.script) or script_from_nodes(nodes)
    if script:
        payload["script"] = [beat_to_json(beat) for beat in script]
    if nodes:
        payload["start"] = start or nodes[0].id
        payload["nodes"] = [
            {
                "id": node.id,
                "text": node.text,
                "speaker": normalize_speaker(node.speaker),
                "next": node.next_id,
                "choices": [{"text": choice.text, "next": choice.next_id} for choice in node.choices],
            }
            for node in nodes
        ]
    return payload


@dataclass
class WorldData:
    name: str
    main_map: str = ""
    protagonist: str = ""
    map_music: dict[str, str] = field(default_factory=dict)  # map name -> relative path under world folder
    transfers: list[MapTransfer] = field(default_factory=list)
    dialogues: list[NpcDialogue] = field(default_factory=list)

    def maps_used(self) -> list[str]:
        names: set[str] = set()
        if self.main_map.strip():
            names.add(self.main_map.strip())
        for transfer in self.transfers:
            if transfer.from_map.strip():
                names.add(transfer.from_map.strip())
            if transfer.to_map.strip():
                names.add(transfer.to_map.strip())
        for dialogue in self.dialogues:
            if dialogue.map_name.strip():
                names.add(dialogue.map_name.strip())
        for map_name in self.map_music:
            if map_name.strip():
                names.add(map_name.strip())
        return sorted(names)

    def transfer_at(self, map_name: str, x: int, y: int) -> MapTransfer | None:
        for transfer in self.transfers:
            if (
                transfer.from_map == map_name
                and transfer.from_x == x
                and transfer.from_y == y
            ):
                return transfer
        return None

    def set_transfer(self, transfer: MapTransfer, *, mutual: bool = True) -> None:
        """Link a cell to another map. By default also links the return path."""
        self.remove_transfer(transfer.from_map, transfer.from_x, transfer.from_y)
        self.transfers.append(transfer)
        if mutual:
            back = transfer.reversed()
            self.remove_transfer(back.from_map, back.from_x, back.from_y)
            self.transfers.append(back)

    def remove_transfer(self, map_name: str, x: int, y: int, *, mutual: bool = True) -> None:
        existing = self.transfer_at(map_name, x, y)
        self.transfers = [
            item
            for item in self.transfers
            if not (item.from_map == map_name and item.from_x == x and item.from_y == y)
        ]
        if mutual and existing is not None:
            self.transfers = [
                item
                for item in self.transfers
                if not (
                    item.from_map == existing.to_map
                    and item.from_x == existing.to_x
                    and item.from_y == existing.to_y
                    and item.to_map == existing.from_map
                    and item.to_x == existing.from_x
                    and item.to_y == existing.from_y
                )
            ]

    def linked_maps(self, map_name: str) -> list[str]:
        names = {
            item.to_map
            for item in self.transfers
            if item.from_map == map_name and item.to_map.strip()
        }
        return sorted(names)

    def dialogue_entry(self, map_name: str, placement_uid: int) -> NpcDialogue | None:
        for item in self.dialogues:
            if item.map_name == map_name and item.placement_uid == placement_uid:
                return item
        return None

    def dialogue_for(self, map_name: str, placement_uid: int) -> list[str]:
        item = self.dialogue_entry(map_name, placement_uid)
        return item.spoken_lines() if item is not None else []

    def set_dialogue(self, map_name: str, placement_uid: int, lines: list[str]) -> None:
        self.set_dialogue_script(
            map_name,
            placement_uid,
            [DialogueBeat(SPEAKER_NPC, line) for line in lines],
        )

    def set_dialogue_script(self, map_name: str, placement_uid: int, beats: list[DialogueBeat]) -> None:
        script = clean_script(beats)
        start, nodes = nodes_from_script(script)
        self.set_dialogue_graph(map_name, placement_uid, start, nodes, script=script)

    def set_dialogue_graph(
        self,
        map_name: str,
        placement_uid: int,
        start: str,
        nodes: list[DialogueNode],
        script: list[DialogueBeat] | None = None,
    ) -> None:
        cleaned_nodes: list[DialogueNode] = []
        seen: set[str] = set()
        for node in nodes:
            node_id = node.id.strip()
            text = node.text.strip()
            if not node_id or node_id in seen or not text:
                continue
            seen.add(node_id)
            choices = [
                DialogueChoice(text=choice.text.strip(), next_id=choice.next_id.strip())
                for choice in node.choices
                if choice.text.strip()
            ]
            cleaned_nodes.append(
                DialogueNode(
                    id=node_id,
                    text=text,
                    next_id="" if choices else node.next_id.strip(),
                    choices=choices,
                    speaker=normalize_speaker(node.speaker),
                )
            )
        self.dialogues = [
            item
            for item in self.dialogues
            if not (item.map_name == map_name and item.placement_uid == placement_uid)
        ]
        if not cleaned_nodes:
            return
        ids = {node.id for node in cleaned_nodes}
        start_id = start.strip() if start.strip() in ids else cleaned_nodes[0].id
        self.dialogues.append(
            NpcDialogue(
                map_name=map_name,
                placement_uid=placement_uid,
                lines=[node.text for node in cleaned_nodes],
                start=start_id,
                nodes=cleaned_nodes,
                script=list(script) if script is not None else script_from_nodes(cleaned_nodes),
            )
        )

    def music_for(self, map_name: str) -> str:
        return str(self.map_music.get(map_name) or "").strip()

    def set_music(self, map_name: str, relative: str) -> None:
        key = map_name.strip()
        if not key:
            return
        path = relative.strip()
        if path:
            self.map_music[key] = path
        else:
            self.map_music.pop(key, None)

    def to_json(self) -> dict[str, object]:
        return {
            "name": self.name,
            "main_map": self.main_map,
            "protagonist": self.protagonist,
            "map_music": dict(self.map_music),
            "transfers": [
                {
                    "from_map": item.from_map,
                    "from_x": item.from_x,
                    "from_y": item.from_y,
                    "to_map": item.to_map,
                    "to_x": item.to_x,
                    "to_y": item.to_y,
                    "facing": item.facing,
                }
                for item in self.transfers
            ],
            "dialogues": [dialogue_to_json(item) for item in self.dialogues],
        }

    @classmethod
    def from_json(cls, data: dict, *, folder: Path | None = None) -> WorldData:
        del folder
        transfers = [
            MapTransfer(
                from_map=str(item.get("from_map") or ""),
                from_x=int(item.get("from_x") or 0),
                from_y=int(item.get("from_y") or 0),
                to_map=str(item.get("to_map") or ""),
                to_x=int(item.get("to_x") or 0),
                to_y=int(item.get("to_y") or 0),
                facing=str(item.get("facing") or "S"),
            )
            for item in data.get("transfers") or []
            if isinstance(item, dict)
        ]
        dialogues = [
            dialogue_from_json(item)
            for item in data.get("dialogues") or []
            if isinstance(item, dict)
        ]
        music_raw = data.get("map_music") or {}
        music = {
            str(key): str(value)
            for key, value in music_raw.items()
            if str(key).strip() and str(value).strip()
        }
        return cls(
            name=str(data.get("name") or ""),
            main_map=str(data.get("main_map") or ""),
            protagonist=str(data.get("protagonist") or ""),
            map_music=music,
            transfers=transfers,
            dialogues=dialogues,
        )
