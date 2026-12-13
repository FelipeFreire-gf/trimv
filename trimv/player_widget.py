"""Widget de vídeo baseado na libmpv (mesmo motor de players como mpv/IINA).

A libmpv decodifica praticamente qualquer formato (MKV, MP4, AVI, MOV, WMV, FLV, TS,
WebM, RMVB...) com aceleração por hardware, e renderiza legendas embutidas ou
externas (SRT, ASS/SSA com estilos, VTT, PGS, VobSub...).
"""
from __future__ import annotations

import locale
import sys

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QPalette, QColor
from PySide6.QtWidgets import QWidget

import mpv  # noqa: E402  (PATH já preparado por tools.setup_environment)


class MpvWidget(QWidget):
    position_changed = Signal(float)
    duration_changed = Signal(float)
    pause_changed = Signal(bool)
    file_loaded = Signal()
    tracks_changed = Signal()
    end_reached = Signal()
    volume_changed = Signal(float, bool)
    # Eventos de mouse vindos da janela nativa do mpv
    clicked = Signal()
    double_clicked = Signal()
    wheel = Signal(int)
    _loaded_sig = Signal()
    _tracks_sig = Signal()
    _eof_sig = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DontCreateNativeAncestors)
        self.setAttribute(Qt.WA_NativeWindow)
        self.setAutoFillBackground(True)
        pal = self.palette()
        pal.setColor(QPalette.Window, QColor(0, 0, 0))
        self.setPalette(pal)
        self.setMinimumSize(320, 180)
        self.setFocusPolicy(Qt.StrongFocus)

        locale.setlocale(locale.LC_NUMERIC, "C")  # exigência da libmpv
        self.mpv = mpv.MPV(
            wid=str(int(self.winId())),
            # Saídas de vídeo em ordem de preferência; as últimas são fallback por software.
            vo="gpu-next,gpu,direct3d" if sys.platform == "win32" else "gpu-next,gpu,x11",
            hwdec="auto-safe",
            keep_open="yes",
            idle="yes",
            osc=False,
            input_default_bindings=False,
            input_vo_keyboard=False,
            input_cursor=True,
            cursor_autohide=1500,
            hr_seek="yes",
            hr_seek_framedrop=False,
            sub_auto="fuzzy",          # carrega legenda externa com o mesmo nome
            sub_file_paths="subs:Subs:legendas:Legendas:sub:Sub",
            sub_codepage="auto",
            slang="pt-BR,pt,por,pob,en,eng",
            alang="pt-BR,pt,por,pob,ja,jpn,en,eng",
            sub_font_size=46,
            sub_border_size=2.5,
            osd_font_size=34,
            osd_duration=1200,
            demuxer_max_back_bytes="300MiB",
            demuxer_max_bytes="300MiB",
            screenshot_format="png",
            ytdl=False,
            log_handler=None,
        )
        self._duration = 0.0
        self._last_pos = -1.0
        self.seek_hook = None  # callable(pos) chamado a cada atualização de posição (thread do mpv)

        self._loaded_sig.connect(self._on_loaded, Qt.QueuedConnection)
        self._tracks_sig.connect(self.tracks_changed, Qt.QueuedConnection)
        self._eof_sig.connect(self.end_reached, Qt.QueuedConnection)

        @self.mpv.event_callback("file-loaded")
        def _fl(_ev):
            self._loaded_sig.emit()

        @self.mpv.property_observer("track-list")
        def _tl(_name, _val):
            self._tracks_sig.emit()

        @self.mpv.property_observer("eof-reached")
        def _eof(_name, val):
            if val:
                self._eof_sig.emit()

        @self.mpv.property_observer("time-pos")
        def _tp(_name, val):
            hook = self.seek_hook
            if hook is not None and val is not None:
                try:
                    hook(val)
                except Exception:
                    pass

        # Mouse sobre a janela nativa do mpv
        for key, sig in (("MBTN_LEFT", self.clicked), ("MBTN_LEFT_DBL", self.double_clicked)):
            self.mpv.register_key_binding(key, self._binding(sig))
        self.mpv.register_key_binding("WHEEL_UP", lambda *a: self.wheel.emit(1))
        self.mpv.register_key_binding("WHEEL_DOWN", lambda *a: self.wheel.emit(-1))

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._poll)
        self._timer.start(33)

    @staticmethod
    def _binding(sig):
        def handler(state, _name, _char):
            if state and state[0] == "d":  # key down
                sig.emit()
        return handler

    # ------------------------------------------------------------------ eventos Qt
    def mouseDoubleClickEvent(self, e):
        self.double_clicked.emit()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit()

    def wheelEvent(self, e):
        self.wheel.emit(1 if e.angleDelta().y() > 0 else -1)

    # ------------------------------------------------------------------ polling
    def _poll(self):
        try:
            pos = self.mpv.time_pos
            pause = self.mpv.pause
        except Exception:
            return
        if pos is not None and abs(pos - self._last_pos) > 1e-4:
            self._last_pos = pos
            self.position_changed.emit(pos)
        if pause != getattr(self, "_last_pause", None):
            self._last_pause = pause
            self.pause_changed.emit(bool(pause))

    def _on_loaded(self):
        want = getattr(self, "_pause_on_load", None)
        if want is not None:
            self.mpv.pause = want
            self._pause_on_load = None
        try:
            self._duration = float(self.mpv.duration or 0.0)
        except Exception:
            self._duration = 0.0
        self.duration_changed.emit(self._duration)
        self.file_loaded.emit()
        self.tracks_changed.emit()

    # ------------------------------------------------------------------ API
    def load(self, path: str, start: float = 0.0, pause: bool = False) -> None:
        self._last_pos = -1.0
        # O estado de pausa é reaplicado quando o arquivo termina de carregar: no fim de um
        # vídeo o mpv se pausa sozinho (keep-open), e isso não pode passar para o próximo.
        self._pause_on_load = pause
        self.mpv.pause = pause
        opts = {"start": f"{start:.3f}"} if start > 0 else {}
        self.mpv.loadfile(path, "replace", **opts)

    def stop(self) -> None:
        self.mpv.command("stop")
        self._duration = 0.0

    @property
    def duration(self) -> float:
        return self._duration

    @property
    def position(self) -> float:
        try:
            return float(self.mpv.time_pos or 0.0)
        except Exception:
            return 0.0

    @property
    def paused(self) -> bool:
        return bool(self.mpv.pause)

    def set_paused(self, value: bool) -> None:
        self.mpv.pause = value

    def toggle_pause(self) -> None:
        self.mpv.pause = not self.mpv.pause

    def seek(self, t: float, exact: bool = True) -> None:
        if self._duration <= 0:
            return
        t = max(0.0, min(t, self._duration))
        try:
            self.mpv.command_async("seek", f"{t:.4f}", "absolute+exact" if exact else "absolute+keyframes")
        except Exception:
            pass

    def seek_relative(self, delta: float) -> None:
        self.seek(self.position + delta)

    def frame_step(self, forward: bool = True) -> None:
        self.mpv.command("frame-step" if forward else "frame-back-step")

    def osd(self, text: str, ms: int = 1200) -> None:
        try:
            self.mpv.command_async("show-text", text, str(ms))
        except Exception:
            pass

    # volume / velocidade
    def set_volume(self, v: float) -> None:
        self.mpv.volume = max(0.0, min(150.0, v))
        self.volume_changed.emit(self.mpv.volume, bool(self.mpv.mute))

    def volume(self) -> float:
        return float(self.mpv.volume or 0)

    def toggle_mute(self) -> None:
        self.mpv.mute = not self.mpv.mute
        self.volume_changed.emit(self.volume(), bool(self.mpv.mute))

    def set_speed(self, s: float) -> None:
        self.mpv.speed = max(0.1, min(8.0, s))

    def speed(self) -> float:
        return float(self.mpv.speed or 1.0)

    # faixas
    def tracks(self, kind: str) -> list[dict]:
        try:
            return [t for t in (self.mpv.track_list or []) if t.get("type") == kind]
        except Exception:
            return []

    def set_track(self, kind: str, track_id) -> None:
        prop = {"sub": "sid", "audio": "aid", "video": "vid"}[kind]
        self.mpv[prop] = track_id if track_id is not None else "no"

    def current_track(self, kind: str):
        prop = {"sub": "sid", "audio": "aid", "video": "vid"}[kind]
        try:
            return self.mpv[prop]
        except Exception:
            return None

    def add_subtitle(self, path: str) -> None:
        self.mpv.command("sub-add", path, "select")

    def adjust_sub_delay(self, delta: float) -> float:
        self.mpv.sub_delay = round(float(self.mpv.sub_delay or 0) + delta, 3)
        return self.mpv.sub_delay

    def adjust_audio_delay(self, delta: float) -> float:
        self.mpv.audio_delay = round(float(self.mpv.audio_delay or 0) + delta, 3)
        return self.mpv.audio_delay

    def adjust_sub_scale(self, delta: float) -> float:
        self.mpv.sub_scale = max(0.3, min(3.0, round(float(self.mpv.sub_scale or 1) + delta, 2)))
        return self.mpv.sub_scale

    def adjust_sub_pos(self, delta: int) -> int:
        self.mpv.sub_pos = max(0, min(150, int(self.mpv.sub_pos or 100) + delta))
        return self.mpv.sub_pos

    def screenshot(self, path: str) -> None:
        self.mpv.command("screenshot-to-file", path, "subtitles")

    def set_aspect(self, value: str) -> None:
        self.mpv.video_aspect_override = value

    def shutdown(self) -> None:
        self._timer.stop()
        self.seek_hook = None
        try:
            self.mpv.terminate()
        except Exception:
            pass
