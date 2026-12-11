"""Compara alterações de Notas usando coordenadas da versão-base."""

from dataclasses import dataclass
from difflib import SequenceMatcher


@dataclass(frozen=True)
class Change:
    start: int
    end: int
    lines: tuple[str, ...]


@dataclass(frozen=True)
class ReviewBlock:
    parts: tuple[int, ...]
    start: int
    end: int
    base: str
    current: str
    proposed: str
    state: str

    @property
    def key(self):
        return "-".join(map(str, self.parts))

    def public(self):
        return {"id": self.key, "base": self.base, "current": self.current, "proposed": self.proposed,
                "state": self.state, "line": self.start + 1}


def changes(base, text):
    """Retorna trechos consecutivos de Markdown, com limites exclusivos da base."""
    start = 0
    while start < min(len(base), len(text)) and base[start] == text[start]:
        start += 1
    left, right = len(base), len(text)
    while left > start and right > start and base[left - 1] == text[right - 1]:
        left -= 1
        right -= 1
    if start == left == right:
        return []
    # Documentos densos mantêm um trecho mais amplo para limitar o custo da comparação.
    if (left - start) * (right - start) > 2_000_000:
        return [Change(start, left, tuple(text[start:right]))]
    matcher = SequenceMatcher(None, base[start:left], text[start:right], autojunk=False)
    return [Change(start + i, start + j, tuple(text[start + k:start + m]))
            for tag, i, j, k, m in matcher.get_opcodes() if tag != "equal"]


def overlaps(a, b):
    if a.start == a.end and b.start == b.end:
        return a.start == b.start
    if a.start == a.end:
        return b.start <= a.start < b.end
    if b.start == b.end:
        return a.start <= b.start < a.end
    return a.start < b.end and b.start < a.end


def position(changes_in_current, boundary):
    return boundary + sum(len(change.lines) - (change.end - change.start) for change in changes_in_current
                          if change.end <= boundary and change.start < boundary)


def review_blocks(base, current, proposal, decided):
    """Mapeia os trechos pendentes para o vigente e agrupa sobreposições compartilhadas."""
    base_lines = base.splitlines(keepends=True)
    current_lines = current.splitlines(keepends=True)
    live = changes(base_lines, current_lines)
    suggested = changes(base_lines, proposal.splitlines(keepends=True))
    groups = []
    for number, change in enumerate(suggested):
        if number in decided:
            continue
        intersections = {index for index, edit in enumerate(live) if overlaps(change, edit)}
        if groups and groups[-1][1] & intersections:
            groups[-1][0].append(number)
            groups[-1][1].update(intersections)
        else:
            groups.append(([number], intersections))

    result = []
    for numbers, intersections in groups:
        edits = [suggested[number] for number in numbers]
        involved = edits + [live[index] for index in intersections]
        left = min(edit.start for edit in involved)
        right = max(edit.end for edit in involved)
        start, end = position(live, left), position(live, right)
        if left == right and intersections:
            end = start + len(live[next(iter(intersections))].lines)
        proposed_lines = base_lines[left:right]
        for edit in reversed(edits):
            proposed_lines[edit.start - left:edit.end - left] = edit.lines
        original, updated = "".join(base_lines[left:right]), "".join(proposed_lines)
        actual = "".join(current_lines[start:end])
        state = "already_applied" if actual == updated else "conflict" if intersections else "clean"
        result.append(ReviewBlock(tuple(numbers), start, end, original, actual, updated, state))
    return result
