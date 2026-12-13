"""Extrai a forma de onda do áudio (picos) em segundo plano para desenhar na timeline."""
from __future__ import annotations

import array
import subprocess

from PySide6.QtCore import QThread, Signal

from .tools import NO_WINDOW, ffmpeg_path

PEAKS_PER_SEC = 50
SAMPLE_RATE = 4000


class WaveformWorker(QThread):
    ready = Signal(object)     # array('f') com picos 0..1
    partial = Signal(object)

    def __init__(self, path: str, duration: float):
        super().__init__()
        self.path = path
        self.duration = duration
        self._stop = False
        self._proc = None

    def stop(self) -> None:
        self._stop = True
        if self._proc and self._proc.poll() is None:
            self._proc.kill()

    def run(self) -> None:
        exe = ffmpeg_path()
        if not exe:
            return
        self._proc = subprocess.Popen(
            [exe, "-v", "error", "-nostdin", "-i", self.path, "-map", "0:a:0", "-vn", "-sn", "-dn",
             "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW,
        )
        block = SAMPLE_RATE // PEAKS_PER_SEC
        peaks = array.array("f")
        leftover = b""
        last_emit = 0
        while not self._stop:
            chunk = self._proc.stdout.read(block * 2 * 2000)
            if not chunk:
                break
            data = leftover + chunk
            usable = len(data) - (len(data) % (block * 2))
            samples = array.array("h", data[:usable])
            leftover = data[usable:]
            for i in range(0, len(samples), block):
                s = samples[i:i + block]
                peaks.append(max(max(s), -min(s)) / 32768.0)
            if len(peaks) - last_emit > PEAKS_PER_SEC * 60:
                last_emit = len(peaks)
                self.partial.emit(array.array("f", peaks))
        self._proc.wait()
        if not self._stop and peaks:
            # normaliza para o pico máximo, com leve compressão para ver detalhes
            top = max(peaks) or 1.0
            self.ready.emit(array.array("f", ((p / top) ** 0.7 for p in peaks)))
