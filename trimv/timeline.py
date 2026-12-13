"""Timeline de edição: régua, segmentos (mantidos/removidos), forma de onda, marcas I/O."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QMenu, QWidget

from .edit_model import EditModel
from .tools import fmt_time
from .waveform import PEAKS_PER_SEC

RULER_H = 24
TICK_STEPS = [0.04, 0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600]

C_BG = QColor("#17181b")
C_RULER = QColor("#202227")
C_KEEP = QColor("#2f6fd6")
C_KEEP_SEL = QColor("#4a8bf0")
C_DEL = QColor("#4a2226")
C_WAVE = QColor(255, 255, 255, 120)
C_PLAYHEAD = QColor("#ff4d4d")
C_IN = QColor("#3ddc84")
C_OUT = QColor("#ff9f43")


class TimelineWidget(QWidget):
    seek_requested = Signal(float)
    split_requested = Signal(float)
    toggle_requested = Signal(int)
    view_changed = Signal(float, float, float)  # offset, visível (s), duração

    def __init__(self, model: EditModel, parent=None):
        super().__init__(parent)
        self.model = model
        self.model.changed.connect(self.update)
        self.position = 0.0
        self.offset = 0.0         # segundos na borda esquerda
        self.pps = 50.0           # pixels por segundo
        self.peaks = None
        self.hover_t: float | None = None
        self._dragging = False
        self.setMinimumHeight(130)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.ClickFocus)

    # ------------------------------------------------------------------ geometria
    @property
    def duration(self) -> float:
        return self.model.duration

    def visible_seconds(self) -> float:
        return self.width() / self.pps

    def t2x(self, t: float) -> float:
        return (t - self.offset) * self.pps

    def x2t(self, x: float) -> float:
        return max(0.0, min(self.duration, self.offset + x / self.pps))

    def min_pps(self) -> float:
        return self.width() / self.duration if self.duration > 0 else 1.0

    def fit(self) -> None:
        self.pps = self.min_pps()
        self.offset = 0.0
        self._emit_view()
        self.update()

    def zoom(self, factor: float, anchor_x: float | None = None) -> None:
        if self.duration <= 0:
            return
        if anchor_x is None:
            ax = self.t2x(self.position)
            anchor_x = ax if 0 <= ax <= self.width() else self.width() / 2
        t_anchor = self.offset + anchor_x / self.pps
        self.pps = max(self.min_pps(), min(2000.0, self.pps * factor))
        self.offset = t_anchor - anchor_x / self.pps
        self._clamp()
        self._emit_view()
        self.update()

    def set_offset(self, offset: float) -> None:
        self.offset = offset
        self._clamp()
        self._emit_view()
        self.update()

    def _clamp(self) -> None:
        max_off = max(0.0, self.duration - self.visible_seconds())
        self.offset = max(0.0, min(self.offset, max_off))

    def _emit_view(self) -> None:
        self.view_changed.emit(self.offset, self.visible_seconds(), self.duration)

    def resizeEvent(self, e):
        if self.duration > 0:
            self.pps = max(self.pps, self.min_pps())
            self._clamp()
            self._emit_view()
        super().resizeEvent(e)

    # ------------------------------------------------------------------ dados
    def reset(self) -> None:
        self.peaks = None
        self.position = 0.0
        self.fit()

    def set_peaks(self, peaks) -> None:
        self.peaks = peaks
        self.update()

    def set_position(self, t: float, follow: bool = True) -> None:
        self.position = t
        if follow and not self._dragging and self.duration > 0:
            x = self.t2x(t)
            if x < 0 or x > self.width() - 10:
                self.offset = t - self.visible_seconds() * 0.1
                self._clamp()
                self._emit_view()
        self.update()

    # ------------------------------------------------------------------ desenho
    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), C_BG)
        p.fillRect(0, 0, w, RULER_H, C_RULER)
        if self.duration <= 0:
            p.setPen(QColor("#777"))
            p.drawText(self.rect(), Qt.AlignCenter, "Abra um vídeo para começar (Ctrl+O ou arraste o arquivo aqui)")
            return

        track = QRectF(0, RULER_H + 6, w, h - RULER_H - 14)
        self._paint_ruler(p, w)
        self._paint_segments(p, track)
        self._paint_waveform(p, track)
        self._paint_marks(p, h)

        # cursor do mouse
        if self.hover_t is not None:
            x = self.t2x(self.hover_t)
            p.setPen(QPen(QColor(255, 255, 255, 60), 1))
            p.drawLine(QPointF(x, RULER_H), QPointF(x, h))

        # agulha de reprodução
        x = self.t2x(self.position)
        if -10 <= x <= w + 10:
            p.setPen(QPen(C_PLAYHEAD, 2))
            p.drawLine(QPointF(x, 0), QPointF(x, h))
            tri = QPainterPath()
            tri.moveTo(x - 7, 0)
            tri.lineTo(x + 7, 0)
            tri.lineTo(x, 10)
            tri.closeSubpath()
            p.fillPath(tri, C_PLAYHEAD)

    def _paint_ruler(self, p: QPainter, w: int) -> None:
        step = next((s for s in TICK_STEPS if s * self.pps >= 90), TICK_STEPS[-1])
        minor = step / 5
        t0 = math.floor(self.offset / minor) * minor
        f = QFont(self.font())
        f.setPointSizeF(8)
        p.setFont(f)
        t = t0
        end = self.offset + self.visible_seconds()
        while t <= end:
            x = self.t2x(t)
            major = abs(round(t / step) * step - t) < minor / 2
            p.setPen(QColor("#8a8f98") if major else QColor("#4a4e56"))
            p.drawLine(QPointF(x, RULER_H - (10 if major else 5)), QPointF(x, RULER_H))
            if major:
                label = fmt_time(t, ms=step < 1)
                if step >= 1:
                    label = fmt_time(t, ms=False)
                p.setPen(QColor("#b9bec7"))
                p.drawText(QPointF(x + 3, 11), label)
            t += minor

    def _paint_segments(self, p: QPainter, track: QRectF) -> None:
        hatch = QBrush(QColor(255, 90, 90, 70), Qt.BDiagPattern)
        f = QFont(self.font())
        f.setPointSizeF(8)
        p.setFont(f)
        for i, s in enumerate(self.model.segments):
            x1, x2 = self.t2x(s.start), self.t2x(s.end)
            if x2 < 0 or x1 > self.width():
                continue
            r = QRectF(x1, track.top(), max(1.0, x2 - x1), track.height())
            if s.enabled:
                p.fillRect(r, C_KEEP_SEL if i == self.model.selected else C_KEEP)
            else:
                p.fillRect(r, C_DEL)
                p.fillRect(r, hatch)
                if r.width() > 70:
                    p.setPen(QColor(255, 140, 140, 200))
                    p.drawText(r, Qt.AlignCenter, "removido")
            # bordas entre segmentos
            p.setPen(QPen(QColor(10, 10, 12), 2))
            p.drawLine(QPointF(x1, track.top()), QPointF(x1, track.bottom()))
            if i == self.model.selected:
                p.setPen(QPen(QColor("#ffd34d"), 2))
                p.drawRect(r.adjusted(1, 1, -1, -1))

    def _paint_waveform(self, p: QPainter, track: QRectF) -> None:
        if not self.peaks:
            return
        n = len(self.peaks)
        mid = track.center().y()
        half = track.height() / 2 - 4
        p.setPen(QPen(C_WAVE, 1))
        per_px = PEAKS_PER_SEC / self.pps  # picos por pixel
        x0 = max(0, int(self.t2x(0)))
        x1 = min(self.width(), int(self.t2x(self.duration)) + 1)
        for x in range(x0, x1):
            t = self.offset + x / self.pps
            i0 = int(t * PEAKS_PER_SEC)
            if i0 >= n:
                break
            i1 = min(n, max(i0 + 1, int(i0 + per_px)))
            v = max(self.peaks[i0:i1])
            dy = v * half
            if dy >= 0.5:
                p.drawLine(QPointF(x + 0.5, mid - dy), QPointF(x + 0.5, mid + dy))

    def _paint_marks(self, p: QPainter, h: int) -> None:
        ip, op = self.model.in_point, self.model.out_point
        if ip is None and op is None:
            return
        a = self.t2x(ip if ip is not None else 0.0)
        b = self.t2x(op if op is not None else self.duration)
        p.fillRect(QRectF(a, RULER_H, b - a, h - RULER_H), QColor(255, 255, 255, 28))
        p.fillRect(QRectF(a, RULER_H - 4, b - a, 4), QColor(255, 255, 255, 120))
        for t, color, label in ((ip, C_IN, "I"), (op, C_OUT, "O")):
            if t is None:
                continue
            x = self.t2x(t)
            p.setPen(QPen(color, 2))
            p.drawLine(QPointF(x, RULER_H - 4), QPointF(x, h))
            p.fillRect(QRectF(x - (14 if label == "O" else 0), RULER_H, 14, 14), color)
            p.setPen(QColor("#000"))
            p.drawText(QRectF(x - (14 if label == "O" else 0), RULER_H, 14, 14), Qt.AlignCenter, label)

    # ------------------------------------------------------------------ mouse
    def mousePressEvent(self, e):
        if self.duration <= 0:
            return
        if e.button() == Qt.LeftButton:
            t = self.x2t(e.position().x())
            self._dragging = True
            if e.position().y() > RULER_H:
                self.model.select(self.model.index_at(t))
            self.seek_requested.emit(t)
            self.position = t
            self.update()

    def mouseMoveEvent(self, e):
        if self.duration <= 0:
            return
        t = self.x2t(e.position().x())
        self.hover_t = t
        self.setToolTip(fmt_time(t))
        if self._dragging:
            self.position = t
            self.seek_requested.emit(t)
        self.update()

    def mouseReleaseEvent(self, e):
        self._dragging = False

    def mouseDoubleClickEvent(self, e):
        if self.duration > 0 and e.position().y() > RULER_H:
            self.split_requested.emit(self.x2t(e.position().x()))

    def leaveEvent(self, e):
        self.hover_t = None
        self.update()

    def wheelEvent(self, e):
        if self.duration <= 0:
            return
        dy = e.angleDelta().y() or e.angleDelta().x()
        if e.modifiers() & Qt.ControlModifier:
            self.zoom(1.25 if dy > 0 else 0.8, e.position().x())
        else:
            self.set_offset(self.offset - (dy / 120) * self.visible_seconds() * 0.1)

    def contextMenuEvent(self, e):
        if self.duration <= 0:
            return
        t = self.x2t(e.pos().x())
        idx = self.model.index_at(t)
        self.model.select(idx)
        m = QMenu(self)
        m.addAction(f"✂  Dividir aqui ({fmt_time(t)})", lambda: self.split_requested.emit(t))
        if 0 <= idx < len(self.model.segments):
            seg = self.model.segments[idx]
            label = "↺  Restaurar este trecho" if not seg.enabled else "🗑  Remover este trecho"
            m.addAction(label, lambda: self.toggle_requested.emit(idx))
        m.addSeparator()
        m.addAction("Marcar início aqui (I)", lambda: self.model.set_in(t))
        m.addAction("Marcar fim aqui (O)", lambda: self.model.set_out(t))
        m.exec(e.globalPos())
