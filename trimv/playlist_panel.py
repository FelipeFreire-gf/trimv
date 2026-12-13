"""Painel lateral de playlist: lista os vídeos da pasta e controla a reprodução em sequência."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMenu,
    QVBoxLayout, QWidget,
)

from .tools import reveal_in_file_manager, NO_WINDOW, VIDEO_EXTS, ffprobe_path, fmt_time

PATH_ROLE = Qt.UserRole


def natural_key(path: str):
    """Ordena como o Explorer: 'Ep 2' vem antes de 'Ep 10'."""
    name = Path(path).name.lower()
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", name)]


def videos_in_folder(folder: str | Path) -> list[str]:
    exts = set(VIDEO_EXTS)
    try:
        files = [str(p) for p in Path(folder).iterdir()
                 if p.is_file() and p.suffix.lower().lstrip(".") in exts]
    except OSError:
        return []
    return sorted(files, key=natural_key)


class DurationWorker(QThread):
    """Lê a duração de cada arquivo em segundo plano (ffprobe só lê o cabeçalho)."""
    found = Signal(str, float)

    def __init__(self, paths: list[str]):
        super().__init__()
        self.paths = list(paths)
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        exe = ffprobe_path()
        if not exe:
            return
        for p in self.paths:
            if self._stop:
                return
            try:
                out = subprocess.run(
                    [exe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", p],
                    capture_output=True, creationflags=NO_WINDOW, timeout=15,
                )
                d = float(out.stdout.decode("ascii", "replace").strip() or 0)
            except (ValueError, subprocess.TimeoutExpired, OSError):
                d = 0.0
            if d > 0:
                self.found.emit(p, d)


class PlaylistPanel(QWidget):
    play_requested = Signal(str)

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.files: list[str] = []
        self.current: str | None = None
        self._durations: dict[str, float] = {}
        self._worker: DurationWorker | None = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(6)

        self.header = QLabel(objectName="hint")
        self.header.setWordWrap(True)
        lay.addWidget(self.header)

        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.setTextElideMode(Qt.ElideMiddle)
        self.list.setUniformItemSizes(True)
        self.list.itemActivated.connect(self._activated)  # duplo clique ou Enter
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._context_menu)
        self.list.setStyleSheet(
            "QListWidget { background:#15161a; border:1px solid #2c2f36; border-radius:4px; }"
            "QListWidget::item { padding:5px 4px; color:#cfd3da; }"
            "QListWidget::item:selected { background:#2a3b5c; }"
            "QListWidget::item:hover { background:#22252b; }"
        )
        lay.addWidget(self.list, 1)

        opts = QHBoxLayout()
        self.sequence = QCheckBox("Reproduzir em sequência")
        self.sequence.setToolTip("Ao terminar um vídeo, começa o próximo da lista automaticamente")
        self.sequence.setChecked(settings.value("autonext", True, type=bool))
        self.sequence.toggled.connect(lambda v: settings.setValue("autonext", v))
        self.repeat = QCheckBox("Repetir lista")
        self.repeat.setToolTip("Depois do último vídeo, volta para o primeiro")
        self.repeat.setChecked(settings.value("repeat_list", False, type=bool))
        self.repeat.toggled.connect(lambda v: settings.setValue("repeat_list", v))
        for c in (self.sequence, self.repeat):
            c.setFocusPolicy(Qt.NoFocus)
            opts.addWidget(c)
        opts.addStretch()
        lay.addLayout(opts)

    # ------------------------------------------------------------------ dados
    def set_files(self, files: list[str], current: str | None = None):
        if self._worker:
            self._worker.stop()
            self._worker.wait()
            self._worker = None
        self.files = list(files)
        self.list.clear()
        for p in self.files:
            it = QListWidgetItem()
            it.setData(PATH_ROLE, p)
            it.setToolTip(p)
            self.list.addItem(it)
            self._render(it)
        self.set_current(current)
        missing = [p for p in self.files if p not in self._durations]
        if missing:
            self._worker = DurationWorker(missing)
            self._worker.found.connect(self._on_duration)
            self._worker.start(QThread.LowPriority)
        self._update_header()

    def set_current(self, path: str | None):
        i_cur = self.index_of(path)
        self.current = self.files[i_cur] if i_cur >= 0 else path
        for i in range(self.list.count()):
            it = self.list.item(i)
            self._render(it)
            if i == i_cur:
                self.list.setCurrentItem(it)
                self.list.scrollToItem(it, QAbstractItemView.PositionAtCenter)
        self._update_header()

    def index_of(self, path: str | None) -> int:
        if not path:
            return -1
        key = os.path.normcase(os.path.abspath(path))
        for i, f in enumerate(self.files):
            if os.path.normcase(os.path.abspath(f)) == key:
                return i
        return -1

    def next_file(self, step: int = 1, wrap: bool = False) -> str | None:
        i = self.index_of(self.current)
        if i < 0 or not self.files:
            return None
        j = i + step
        if wrap:
            j %= len(self.files)
        return self.files[j] if 0 <= j < len(self.files) else None

    def _render(self, it: QListWidgetItem):
        p = it.data(PATH_ROLE)
        n = self.files.index(p) + 1 if p in self.files else 0
        playing = p == self.current
        dur = self._durations.get(p)
        dur_txt = f"   {fmt_time(dur, ms=False)}" if dur else ""
        it.setText(f"{'▶ ' if playing else ''}{n:>2}. {Path(p).name}{dur_txt}")
        f = QFont(self.list.font())
        f.setBold(playing)
        it.setFont(f)
        it.setForeground(Qt.white if playing else Qt.lightGray)

    def _on_duration(self, path: str, d: float):
        self._durations[path] = d
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.data(PATH_ROLE) == path:
                self._render(it)
                break
        self._update_header()

    def _update_header(self):
        if not self.files:
            self.header.setText("Abra um vídeo para listar os vídeos da pasta.")
            return
        folder = Path(self.files[0]).parent.name or str(Path(self.files[0]).parent)
        i = self.index_of(self.current)
        total = sum(self._durations.get(p, 0) for p in self.files)
        pos = f"{i + 1} de {len(self.files)}" if i >= 0 else f"{len(self.files)} vídeos"
        tot = f"  •  total {fmt_time(total, ms=False)}" if total else ""
        self.header.setText(f"📁 {folder}\n{pos}{tot}")

    # ------------------------------------------------------------------ interação
    def _activated(self, it: QListWidgetItem):
        self.play_requested.emit(it.data(PATH_ROLE))

    def _context_menu(self, pos):
        it = self.list.itemAt(pos)
        if not it:
            return
        p = it.data(PATH_ROLE)
        m = QMenu(self)
        m.addAction("▶  Reproduzir", lambda: self.play_requested.emit(p))
        m.addAction("Mostrar na pasta",
                    lambda: reveal_in_file_manager(p))
        m.exec(self.list.mapToGlobal(pos))

    def shutdown(self):
        if self._worker:
            self._worker.stop()
            self._worker.wait()
