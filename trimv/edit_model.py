"""Modelo de edição: o vídeo é dividido em segmentos; cada um é mantido ou removido."""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal

MIN_SEG = 0.04  # segundos; evita segmentos minúsculos ao dividir


@dataclass
class Segment:
    start: float
    end: float
    enabled: bool = True

    @property
    def duration(self) -> float:
        return self.end - self.start


class EditModel(QObject):
    changed = Signal()
    selection_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.duration = 0.0
        self.segments: list[Segment] = []
        self.selected: int = -1
        self.in_point: float | None = None
        self.out_point: float | None = None
        self._undo: list[list[tuple]] = []
        self._redo: list[list[tuple]] = []

    # ---------------------------------------------------------------- estado
    def reset(self, duration: float) -> None:
        self.duration = max(0.0, duration)
        self.segments = [Segment(0.0, self.duration)] if self.duration > 0 else []
        self.selected = -1
        self.in_point = self.out_point = None
        self._undo.clear()
        self._redo.clear()
        self.changed.emit()
        self.selection_changed.emit()

    def _snapshot(self) -> list[tuple]:
        return [(s.start, s.end, s.enabled) for s in self.segments]

    def _restore(self, snap: list[tuple]) -> None:
        self.segments = [Segment(*t) for t in snap]
        if self.selected >= len(self.segments):
            self.selected = -1

    def _push_undo(self) -> None:
        self._undo.append(self._snapshot())
        if len(self._undo) > 200:
            self._undo.pop(0)
        self._redo.clear()

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo(self) -> None:
        if self._undo:
            self._redo.append(self._snapshot())
            self._restore(self._undo.pop())
            self.changed.emit()
            self.selection_changed.emit()

    def redo(self) -> None:
        if self._redo:
            self._undo.append(self._snapshot())
            self._restore(self._redo.pop())
            self.changed.emit()
            self.selection_changed.emit()

    @property
    def is_modified(self) -> bool:
        return not (len(self.segments) == 1 and self.segments[0].enabled)

    # ------------------------------------------------------------- consultas
    def index_at(self, t: float) -> int:
        for i, s in enumerate(self.segments):
            if s.start <= t < s.end:
                return i
        return len(self.segments) - 1 if self.segments and t >= self.duration else -1

    def kept_ranges(self) -> list[tuple[float, float]]:
        """Intervalos mantidos, com segmentos vizinhos mesclados."""
        out: list[list[float]] = []
        for s in self.segments:
            if not s.enabled or s.duration <= 0:
                continue
            if out and abs(out[-1][1] - s.start) < 1e-6:
                out[-1][1] = s.end
            else:
                out.append([s.start, s.end])
        return [(a, b) for a, b in out]

    def edited_duration(self) -> float:
        return sum(b - a for a, b in self.kept_ranges())

    def next_kept_position(self, t: float) -> float | None:
        """Posição de reprodução válida a partir de t (pula trechos removidos)."""
        for a, b in self.kept_ranges():
            if t < b - 0.01:
                return max(t, a)
        return None

    def boundaries(self) -> list[float]:
        pts = {0.0, self.duration}
        for s in self.segments:
            pts.add(s.start)
            pts.add(s.end)
        return sorted(pts)

    # ------------------------------------------------------------ operações
    def _split_no_undo(self, t: float) -> bool:
        i = self.index_at(t)
        if i < 0:
            return False
        s = self.segments[i]
        if t - s.start < MIN_SEG or s.end - t < MIN_SEG:
            return False
        self.segments[i:i + 1] = [Segment(s.start, t, s.enabled), Segment(t, s.end, s.enabled)]
        return True

    def split(self, t: float) -> bool:
        snap = self._snapshot()
        if self._split_no_undo(t):
            self._undo.append(snap)
            self._redo.clear()
            self.selected = self.index_at(t)
            self.changed.emit()
            self.selection_changed.emit()
            return True
        return False

    def select(self, index: int) -> None:
        if index != self.selected:
            self.selected = index if 0 <= index < len(self.segments) else -1
            self.selection_changed.emit()
            self.changed.emit()

    def set_enabled(self, index: int, enabled: bool) -> None:
        if 0 <= index < len(self.segments) and self.segments[index].enabled != enabled:
            self._push_undo()
            self.segments[index].enabled = enabled
            self.changed.emit()

    def toggle_selected(self) -> None:
        if 0 <= self.selected < len(self.segments):
            self.set_enabled(self.selected, not self.segments[self.selected].enabled)

    def set_in(self, t: float) -> None:
        self.in_point = t
        if self.out_point is not None and self.out_point <= t:
            self.out_point = None
        self.changed.emit()

    def set_out(self, t: float) -> None:
        self.out_point = t
        if self.in_point is not None and self.in_point >= t:
            self.in_point = None
        self.changed.emit()

    def clear_marks(self) -> None:
        self.in_point = self.out_point = None
        self.changed.emit()

    def _range(self) -> tuple[float, float] | None:
        a = self.in_point if self.in_point is not None else 0.0
        b = self.out_point if self.out_point is not None else self.duration
        if self.in_point is None and self.out_point is None:
            return None
        return (a, b) if b - a >= MIN_SEG else None

    def apply_range(self, keep_inside: bool) -> bool:
        """keep_inside=True: mantém só I→O; False: remove I→O."""
        r = self._range()
        if r is None:
            return False
        a, b = r
        self._push_undo()
        self._split_no_undo(a)
        self._split_no_undo(b)
        for s in self.segments:
            mid = (s.start + s.end) / 2
            inside = a <= mid <= b
            if keep_inside and not inside:
                s.enabled = False
            elif not keep_inside and inside:
                s.enabled = False
        self.in_point = self.out_point = None
        self.changed.emit()
        return True

    def merge_all_kept(self) -> None:
        """Remove divisões desnecessárias (vizinhos com o mesmo estado)."""
        if not self.segments:
            return
        merged = [Segment(self.segments[0].start, self.segments[0].end, self.segments[0].enabled)]
        for s in self.segments[1:]:
            if s.enabled == merged[-1].enabled:
                merged[-1].end = s.end
            else:
                merged.append(Segment(s.start, s.end, s.enabled))
        if len(merged) != len(self.segments):
            self._push_undo()
            self.segments = merged
            self.selected = -1
            self.changed.emit()
            self.selection_changed.emit()

    def restore_all(self) -> None:
        if self.is_modified:
            self._push_undo()
            self.segments = [Segment(0.0, self.duration)]
            self.selected = -1
            self.changed.emit()
            self.selection_changed.emit()
