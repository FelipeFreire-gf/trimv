"""Diálogo de exportação: escolha de qualidade, formato e acompanhamento do progresso."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QGridLayout,
    QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QProgressBar,
    QPushButton, QRadioButton, QSpinBox, QVBoxLayout, QWidget,
)

from .exporter import ExportResult, ExportSettings, ExportWorker, auto_audio_kbps, copy_incompatible
from .media_info import MediaInfo
from .tools import reveal_in_file_manager, fmt_size, fmt_time

PRESETS = [
    ("copy", "Original — sem renderizar (cópia direta, sem nenhuma perda)",
     "Não renderiza: os trechos mantidos são copiados bit a bit do original e unidos, sem os "
     "trechos removidos. Por isso a qualidade é 100% idêntica e leva só segundos. Cada trecho "
     "começa no quadro-chave (keyframe) anterior ao corte, então podem aparecer alguns quadros "
     "a mais no início dos trechos."),
    ("lossless", "Sem perdas — renderiza sem compressão com perda",
     "Corte exato no quadro e qualidade matematicamente idêntica à decodificação do original "
     "(vídeo H.264 lossless + áudio FLAC). Arquivos muito grandes."),
    ("max", "Máxima — renderiza, visualmente idêntica",
     "Corte exato no quadro. Qualidade indistinguível do original a olho nu. Áudio com taxa "
     "igual ou maior que a original."),
    ("high", "Alta",
     "Corte exato no quadro, ótima qualidade com arquivo menor."),
    ("balanced", "Equilibrada — arquivo menor",
     "Boa qualidade para compartilhar, ocupando bem menos espaço."),
    ("custom", "Personalizada", "Escolha manualmente todos os parâmetros abaixo."),
]

CRF = {
    "max": {"libx264": 16, "libx265": 18, "libsvtav1": 22},
    "high": {"libx264": 19, "libx265": 21, "libsvtav1": 27},
    "balanced": {"libx264": 23, "libx265": 25, "libsvtav1": 32},
}
SPEED = {"max": "slow", "high": "medium", "balanced": "medium"}

VIDEO_CODECS = [
    ("libx264", "H.264 / AVC — compatível com tudo"),
    ("libx265", "H.265 / HEVC — ~40% menor, mesma qualidade"),
    ("libsvtav1", "AV1 — ainda menor, codificação mais lenta"),
]
SPEEDS = [
    ("veryslow", "Muito lenta (melhor compressão)"),
    ("slower", "Mais lenta"),
    ("slow", "Lenta (recomendado)"),
    ("medium", "Média"),
    ("fast", "Rápida"),
    ("faster", "Mais rápida"),
    ("veryfast", "Muito rápida"),
]
AUDIO_CODECS = {
    "mp4": [("aac", "AAC"), ("opus", "Opus"), ("flac", "FLAC (sem perdas)")],
    "mkv": [("aac", "AAC"), ("opus", "Opus"), ("flac", "FLAC (sem perdas)"), ("pcm", "PCM 24-bit (sem compressão)")],
    "mov": [("aac", "AAC"), ("pcm", "PCM 24-bit (sem compressão)")],
}
CONTAINERS = [("mp4", "MP4"), ("mkv", "MKV (aceita qualquer codec/legenda)"), ("mov", "MOV")]


class ExportDialog(QDialog):
    def __init__(self, info: MediaInfo, ranges: list[tuple[float, float]], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Exportar vídeo")
        self.setMinimumWidth(720)
        self.info = info
        self.ranges = ranges
        self.worker: ExportWorker | None = None

        lay = QVBoxLayout(self)

        # ---- resumo
        edited = sum(b - a for a, b in ranges)
        summary = QLabel(
            f"<b>Origem:</b> {Path(info.path).name}<br>"
            f"<span style='color:#9aa'>{info.summary()}</span><br>"
            f"<b>Resultado:</b> {len(ranges)} trecho(s), duração {fmt_time(edited)} "
            f"(original {fmt_time(info.duration)})"
        )
        summary.setWordWrap(True)
        lay.addWidget(summary)

        # ---- saída
        out_box = QGroupBox("Arquivo de saída")
        og = QGridLayout(out_box)
        self.container = QComboBox()
        for key, label in CONTAINERS:
            self.container.addItem(label, key)
        src_ext = Path(info.path).suffix.lower().lstrip(".")
        default_c = src_ext if src_ext in ("mp4", "mkv", "mov") else ("mp4" if src_ext == "m4v" else "mkv")
        if copy_incompatible(info, default_c):
            default_c = "mkv"
        self.container.setCurrentIndex([c for c, _ in CONTAINERS].index(default_c))
        base = Path(info.path)
        self.path_edit = QLineEdit(str(base.with_name(f"{base.stem}_editado.{default_c}")))
        browse = QPushButton("Procurar...")
        browse.clicked.connect(self._browse)
        og.addWidget(QLabel("Formato:"), 0, 0)
        og.addWidget(self.container, 0, 1, 1, 2)
        og.addWidget(QLabel("Salvar em:"), 1, 0)
        og.addWidget(self.path_edit, 1, 1)
        og.addWidget(browse, 1, 2)
        lay.addWidget(out_box)

        # ---- qualidade
        q_box = QGroupBox("Qualidade")
        ql = QVBoxLayout(q_box)
        self.preset_group = QButtonGroup(self)
        for i, (key, title, desc) in enumerate(PRESETS):
            rb = QRadioButton(title)
            rb.setProperty("preset", key)
            if key == "copy":
                rb.setText(title + "   ✓ recomendado")
            self.preset_group.addButton(rb, i)
            d = QLabel(desc)
            d.setWordWrap(True)
            d.setStyleSheet("color:#8f96a3; margin-left:22px; font-size:11px;")
            ql.addWidget(rb)
            ql.addWidget(d)
        self.preset_group.button(0).setChecked(True)
        lay.addWidget(q_box)

        # ---- parâmetros
        self.adv = QGroupBox("Parâmetros de codificação")
        form = QFormLayout(self.adv)
        self.vcodec = QComboBox()
        for key, label in VIDEO_CODECS:
            self.vcodec.addItem(label, key)
        self.crf = QSpinBox()
        self.crf.setRange(0, 51)
        self.crf.setValue(18)
        self.crf.setToolTip("CRF: quanto MENOR, maior a qualidade e o arquivo. 0 = sem perdas.")
        self.speed = QComboBox()
        for key, label in SPEEDS:
            self.speed.addItem(label, key)
        self.speed.setCurrentIndex(2)
        self.resolution = QComboBox()
        v = info.main_video
        self.resolution.addItem(f"Original ({v.width}x{v.height})" if v else "Original", None)
        if v:
            for hgt in (2160, 1440, 1080, 720, 480, 360):
                if hgt < v.height:
                    self.resolution.addItem(f"{hgt}p (reduz qualidade)", hgt)
        self.acodec = QComboBox()
        self.abitrate = QComboBox()
        self.abitrate.addItem("Automático (≥ original)", None)
        for k in (192, 256, 320, 384, 448, 512, 640):
            self.abitrate.addItem(f"{k} kbps", k)
        form.addRow("Codec de vídeo:", self.vcodec)
        form.addRow("Qualidade (CRF):", self.crf)
        form.addRow("Velocidade:", self.speed)
        form.addRow("Resolução:", self.resolution)
        form.addRow("Áudio:", self.acodec)
        form.addRow("Taxa de áudio:", self.abitrate)
        lay.addWidget(self.adv)

        self.keep_subs = QCheckBox(f"Manter legendas embutidas ({len(info.subtitles)})")
        self.keep_subs.setChecked(bool(info.subtitles))
        self.keep_subs.setEnabled(bool(info.subtitles))
        lay.addWidget(self.keep_subs)

        self.compat_warning = QLabel()
        self.compat_warning.setWordWrap(True)
        self.compat_warning.setStyleSheet("color:#ffb84d;")
        self.compat_warning.hide()
        lay.addWidget(self.compat_warning)

        self.estimate = QLabel()
        self.estimate.setStyleSheet("color:#9aa;")
        lay.addWidget(self.estimate)

        # ---- progresso
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.hide()
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(110)
        self.log.hide()
        lay.addWidget(self.progress)
        lay.addWidget(self.status)
        lay.addWidget(self.log)

        # ---- botões
        btns = QHBoxLayout()
        self.toggle_log = QPushButton("Detalhes")
        self.toggle_log.setCheckable(True)
        self.toggle_log.toggled.connect(self.log.setVisible)
        self.open_folder = QPushButton("Abrir pasta")
        self.open_folder.hide()
        self.open_folder.clicked.connect(self._open_folder)
        self.export_btn = QPushButton("Exportar")
        self.export_btn.setDefault(True)
        self.export_btn.setObjectName("primary")
        self.export_btn.clicked.connect(self._start)
        self.close_btn = QPushButton("Fechar")
        self.close_btn.clicked.connect(self._close_or_cancel)
        btns.addWidget(self.toggle_log)
        btns.addStretch()
        btns.addWidget(self.open_folder)
        btns.addWidget(self.export_btn)
        btns.addWidget(self.close_btn)
        lay.addLayout(btns)

        self.preset_group.idToggled.connect(lambda *_: self._update_ui())
        self.vcodec.currentIndexChanged.connect(lambda *_: self._apply_preset_values())
        self.container.currentIndexChanged.connect(self._container_changed)
        self._container_changed()
        self._update_ui()

    # ------------------------------------------------------------------ UI
    def _preset(self) -> str:
        return self.preset_group.checkedButton().property("preset")

    def _container_changed(self, *_):
        c = self.container.currentData()
        p = Path(self.path_edit.text())
        self.path_edit.setText(str(p.with_suffix("." + c)))
        current = self.acodec.currentData()
        self.acodec.clear()
        for key, label in AUDIO_CODECS[c]:
            self.acodec.addItem(label, key)
        idx = self.acodec.findData(current)
        self.acodec.setCurrentIndex(max(0, idx))
        if self.info.subtitles:
            bitmap = sum(1 for s in self.info.subtitles if not s.is_text)
            note = ""
            if c != "mkv" and bitmap:
                note = f" — {bitmap} legenda(s) em imagem só cabem em MKV"
            self.keep_subs.setText(f"Manter legendas embutidas ({len(self.info.subtitles)}){note}")
        self._update_ui()

    def _apply_preset_values(self):
        preset = self._preset()
        vc = self.vcodec.currentData()
        if preset in CRF:
            self.crf.setValue(CRF[preset][vc])
            self.speed.setCurrentIndex([k for k, _ in SPEEDS].index(SPEED[preset]))
            self.resolution.setCurrentIndex(0)
            self.acodec.setCurrentIndex(max(0, self.acodec.findData("aac")))
            self.abitrate.setCurrentIndex(0)
        elif preset == "lossless":
            self.crf.setValue(0)
            self.resolution.setCurrentIndex(0)
            idx = self.acodec.findData("flac")
            self.acodec.setCurrentIndex(idx if idx >= 0 else max(0, self.acodec.findData("pcm")))
        self._update_estimate()

    def _update_ui(self):
        preset = self._preset()
        encode = preset != "copy"
        custom = preset == "custom"
        self.adv.setVisible(encode)
        self.vcodec.setEnabled(encode and preset != "lossless")
        for w in (self.crf, self.speed, self.resolution, self.acodec, self.abitrate):
            w.setEnabled(custom)
        if preset == "lossless":
            self.acodec.setEnabled(True)
        self._apply_preset_values()
        self.adjustSize()

    def _update_compat(self):
        bad = copy_incompatible(self.info, self.container.currentData()) if self._preset() == "copy" else []
        if bad:
            self.compat_warning.setText(
                f"⚠ Na cópia direta, o formato {self.container.currentData().upper()} não aceita "
                f"{', '.join(c.upper() for c in bad)} deste arquivo. Escolha MKV (mantém a qualidade "
                "original) ou uma opção que recodifica, como “Máxima”.")
        self.compat_warning.setVisible(bool(bad))

    def _update_estimate(self):
        self._update_compat()
        edited = sum(b - a for a, b in self.ranges)
        if self._preset() == "copy":
            if self.info.duration > 0 and self.info.size:
                est = self.info.size * edited / self.info.duration
                self.estimate.setText(f"Tamanho estimado: ~{fmt_size(est)}  •  tempo: poucos segundos")
            else:
                self.estimate.setText("")
            return
        lines = []
        for a in self.info.audio[:1]:
            ac = self.acodec.currentData()
            if ac in ("aac", "opus"):
                kbps = self.abitrate.currentData() or auto_audio_kbps(
                    a.bitrate // 1000 if a.bitrate else 0, a.channels, ac)
                lines.append(f"Áudio: {ac.upper()} {kbps} kbps, {a.sample_rate} Hz, {a.channels} canais")
            else:
                lines.append(f"Áudio: {ac.upper()} sem perdas, {a.sample_rate} Hz, {a.channels} canais")
        v = self.info.main_video
        if v:
            hgt = self.resolution.currentData() or v.height
            wid = v.width if hgt == v.height else int(round(v.width * hgt / v.height / 2) * 2)
            depth = max(v.bit_depth, 10 if self.vcodec.currentData() == "libsvtav1" else 8)
            lines.insert(0, f"Vídeo: {wid}x{hgt}  {v.fps:.3f} fps  {depth}-bit"
                            + ("  HDR preservado" if v.is_hdr else ""))
        self.estimate.setText("  •  ".join(lines))

    def _browse(self):
        c = self.container.currentData()
        path, _ = QFileDialog.getSaveFileName(
            self, "Salvar vídeo", self.path_edit.text(), f"Vídeo {c.upper()} (*.{c})")
        if path:
            self.path_edit.setText(path)

    # ------------------------------------------------------------------ exportação
    def _settings(self) -> ExportSettings:
        preset = self._preset()
        out = self.path_edit.text().strip()
        c = self.container.currentData()
        if Path(out).suffix.lower() != "." + c:
            out = str(Path(out).with_suffix("." + c))
        s = ExportSettings(output=out, keep_subtitles=self.keep_subs.isChecked())
        if preset == "copy":
            s.mode = "copy"
            return s
        s.mode = "encode"
        s.video_codec = "lossless" if preset == "lossless" else self.vcodec.currentData()
        s.crf = self.crf.value()
        s.preset = self.speed.currentData()
        s.height = self.resolution.currentData()
        s.audio_codec = self.acodec.currentData()
        s.audio_kbps = self.abitrate.currentData()
        return s

    def _start(self):
        s = self._settings()
        if not s.output:
            return
        if os.path.abspath(s.output).lower() == os.path.abspath(self.info.path).lower():
            QMessageBox.warning(self, "Exportar", "Escolha um nome diferente do arquivo original.")
            return
        if os.path.exists(s.output):
            r = QMessageBox.question(self, "Exportar", f"O arquivo já existe:\n{s.output}\n\nSubstituir?")
            if r != QMessageBox.Yes:
                return
        self._set_running(True)
        self.log.clear()
        self.worker = ExportWorker(self.info, self.ranges, s)
        self.worker.progress.connect(self._on_progress)
        self.worker.log.connect(self.log.appendPlainText)
        self.worker.finished_result.connect(self._on_done)
        self.worker.start()

    def _set_running(self, running: bool):
        for w in (self.export_btn, self.adv, self.container, self.path_edit, self.keep_subs):
            w.setEnabled(not running)
        for b in self.preset_group.buttons():
            b.setEnabled(not running)
        self.progress.setVisible(True)
        self.close_btn.setText("Cancelar" if running else "Fechar")
        self.open_folder.hide()
        if not running:
            self._update_ui()

    def _on_progress(self, frac: float, text: str):
        self.progress.setValue(int(frac * 1000))
        self.status.setText(text)

    def _on_done(self, r: ExportResult):
        # Espera a thread encerrar de vez antes de soltar a referência: destruir um
        # QThread ainda em execução derruba o programa inteiro.
        w = self.worker
        self.worker = None
        if w is not None:
            w.wait()
            w.deleteLater()
        self._set_running(False)
        if not r.ok:
            self.progress.setValue(0)
            tip = ""
            if "FFmpeg falhou" in r.message and self.container.currentData() != "mkv":
                tip = "<br><i>Dica: alguns codecs não cabem neste formato; tente MKV.</i>"
            self.status.setText(f"<b style='color:#ff6b6b'>{r.message}</b>{tip}".replace("\n", "<br>"))
            return
        self.progress.setValue(1000)
        rows = "".join(
            f"<tr><td style='color:{'#3ddc84' if c.ok else '#ff6b6b'}'>{'✔' if c.ok else '✖'}</td>"
            f"<td><b>{c.label}</b></td><td style='color:#aab'>{c.detail}</td></tr>"
            for c in r.checks
        )
        size = ""
        try:
            size = f" ({fmt_size(os.path.getsize(self.worker_output))})"
        except Exception:
            pass
        color = "#3ddc84" if all(c.ok for c in r.checks) else "#ffb84d"
        edited = sum(b - a for a, b in self.ranges)
        removed = self.info.duration - edited
        how = "sem renderizar (cópia direta)" if self._preset() == "copy" else "renderizado"
        self.status.setText(
            f"<b style='color:{color}'>{r.message}</b>{size}<br>"
            f"Vídeo {how}: <b>{fmt_time(edited, False)}</b> de {fmt_time(self.info.duration, False)} "
            f"originais — {fmt_time(removed, False)} removidos em {len(self.ranges)} trecho(s) mantido(s).<br>"
            f"<span style='color:#aab'>Verificação do arquivo gerado:</span>"
            f"<table cellspacing=4>{rows}</table>"
        )
        self.open_folder.show()

    @property
    def worker_output(self) -> str:
        return self._settings().output

    def _open_folder(self):
        out = self.worker_output
        if os.path.exists(out):
            reveal_in_file_manager(out)

    def _close_or_cancel(self):
        if self.worker:
            self.worker.cancel()
            self.status.setText("Cancelando...")
        else:
            self.accept()

    def _confirm_stop(self) -> bool:
        """Se houver exportação rodando, pergunta e cancela; só libera ao terminar a thread."""
        if not self.worker:
            return True
        r = QMessageBox.question(self, "Exportar", "A exportação está em andamento. Cancelar?")
        if r != QMessageBox.Yes:
            return False
        w = self.worker
        w.finished_result.disconnect()
        self.worker = None
        w.cancel()
        w.wait()
        return True

    def reject(self):  # tecla Esc
        if self._confirm_stop():
            super().reject()

    def closeEvent(self, e):
        if not self._confirm_stop():
            e.ignore()
            return
        super().closeEvent(e)
