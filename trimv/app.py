"""Janela principal do TrimV: reprodutor de vídeo + editor de cortes."""
from __future__ import annotations

import os
import time
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QActionGroup, QCursor, QDesktopServices, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDockWidget, QFileDialog, QHBoxLayout, QLabel, QMainWindow, QMenu,
    QMessageBox, QPushButton, QScrollBar, QSizePolicy, QSlider, QStyle, QToolButton,
    QVBoxLayout, QWidget,
)

from .edit_model import EditModel
from .export_dialog import ExportDialog
from .media_info import MediaInfo, probe
from .player_widget import MpvWidget
from .playlist_panel import PlaylistPanel, natural_key, videos_in_folder
from .timeline import TimelineWidget
from .tools import AUDIO_EXTS, SUB_EXTS, VIDEO_EXTS, fmt_time
from .waveform import WaveformWorker

APP_NAME = "TrimV"


class SeekSlider(QSlider):
    """Slider que pula direto para onde foi clicado."""

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self.maximum() > 0:
            v = QStyle.sliderValueFromPosition(self.minimum(), self.maximum(),
                                               int(e.position().x()), self.width())
            self.setValue(v)
            self.sliderMoved.emit(v)
        super().mousePressEvent(e)


class ElideLabel(QLabel):
    """Rótulo que encurta o texto com "…" quando falta espaço (não força a largura da janela)."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._full = ""
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

    def setText(self, text: str):
        self._full = text
        self.setToolTip(text)
        self._elide()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._elide()

    def _elide(self):
        el = self.fontMetrics().elidedText(self._full, Qt.ElideRight, max(0, self.width()))
        if el in ("…", "...") or len(el) < 6:
            el = ""
        super().setText(el)


def choose(parent, title: str, text: str, options: list[str]) -> int:
    """Caixa de diálogo com botões personalizados. Retorna o índice escolhido (-1 = cancelar)."""
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setText(text)
    box.setIcon(QMessageBox.Question)
    buttons = [box.addButton(o, QMessageBox.AcceptRole) for o in options]
    cancel = box.addButton("Cancelar", QMessageBox.RejectRole)
    box.setDefaultButton(buttons[0])
    box.exec()
    clicked = box.clickedButton()
    return -1 if clicked is cancel or clicked not in buttons else buttons.index(clicked)


def _tool(text: str = "", tip: str = "", icon=None, checkable=False) -> QToolButton:
    b = QToolButton()
    if icon is not None:
        b.setIcon(icon)
    if text:
        b.setText(text)
    b.setToolTip(tip)
    b.setCheckable(checkable)
    b.setFocusPolicy(Qt.NoFocus)
    b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon if (text and icon is not None) else
                         Qt.ToolButtonIconOnly if icon is not None else Qt.ToolButtonTextOnly)
    return b


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = QSettings("TrimV", "TrimV")
        self.setWindowTitle(APP_NAME)
        self.resize(1280, 820)
        self.setAcceptDrops(True)

        self.info: MediaInfo | None = None
        self.path: str | None = None
        self.playlist: list[str] = []
        self.mode = self.settings.value("mode", "editor")
        self.wave_worker: WaveformWorker | None = None
        self._kept_cache: list[tuple[float, float]] = []
        self._preview_active = False
        self._last_hook_seek = 0.0
        self._fullscreen = False
        self._slider_dragging = False

        self.model = EditModel(self)
        self.video = MpvWidget()
        self.timeline = TimelineWidget(self.model)

        self._build_controls()
        self._build_editor_panel()

        central = QWidget()
        lay = QVBoxLayout(central)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.video, 1)
        lay.addWidget(self.controls)
        lay.addWidget(self.editor_panel)
        self.setCentralWidget(central)

        self._build_playlist_dock()
        self._build_menus()
        self._connect()

        self.status_label = QLabel()
        self.statusBar().addWidget(self.status_label, 1)

        vol = float(self.settings.value("volume", 100))
        self.video.set_volume(vol)
        self.volume_slider.setValue(int(vol))

        # clique simples x duplo no vídeo
        self._click_timer = QTimer(self)
        self._click_timer.setSingleShot(True)
        self._click_timer.setInterval(QApplication.doubleClickInterval())
        self._click_timer.timeout.connect(self._single_click)

        # auto-ocultar controles em tela cheia
        self._fs_timer = QTimer(self)
        self._fs_timer.timeout.connect(self._fs_poll)
        self._fs_last_move = time.monotonic()
        self._fs_last_cursor = QCursor.pos()

        self.set_mode(self.mode)
        self._update_edit_ui()

    # ================================================================== construção
    def _build_controls(self):
        st = self.style()
        self.controls = QWidget(objectName="controls")
        v = QVBoxLayout(self.controls)
        v.setContentsMargins(10, 6, 10, 6)
        v.setSpacing(4)

        # barra de busca (modo reprodutor)
        self.seek_row = QWidget()
        sr = QHBoxLayout(self.seek_row)
        sr.setContentsMargins(0, 0, 0, 0)
        self.seek_slider = SeekSlider(Qt.Horizontal)
        self.seek_slider.setFocusPolicy(Qt.NoFocus)
        self.seek_slider.setRange(0, 0)
        sr.addWidget(self.seek_slider)
        v.addWidget(self.seek_row)

        row = QHBoxLayout()
        row.setSpacing(4)
        self.btn_start = _tool(tip="Ir para o início (Home)", icon=st.standardIcon(QStyle.SP_MediaSkipBackward))
        self.btn_prev_frame = _tool(tip="Quadro anterior (D)", icon=st.standardIcon(QStyle.SP_MediaSeekBackward))
        self.btn_play = _tool(tip="Reproduzir / pausar (Espaço)", icon=st.standardIcon(QStyle.SP_MediaPlay))
        self.btn_play.setObjectName("play")
        self.btn_play.setIconSize(self.btn_play.iconSize() * 1.6)
        self.btn_next_frame = _tool(tip="Próximo quadro (F)", icon=st.standardIcon(QStyle.SP_MediaSeekForward))
        self.btn_end = _tool(tip="Ir para o fim (End)", icon=st.standardIcon(QStyle.SP_MediaSkipForward))
        self.btn_stop = _tool(tip="Parar", icon=st.standardIcon(QStyle.SP_MediaStop))
        for b in (self.btn_start, self.btn_prev_frame, self.btn_play, self.btn_next_frame, self.btn_end, self.btn_stop):
            row.addWidget(b)

        self.preview_check = QCheckBox("Play editado")
        self.preview_check.setToolTip("Quando marcado, o Play pula os trechos removidos\n"
                                      "e mostra o vídeo exatamente como será exportado.")
        self.preview_check.setChecked(True)
        self.preview_check.setFocusPolicy(Qt.NoFocus)
        row.addSpacing(8)
        row.addWidget(self.preview_check)

        row.addSpacing(6)
        self.time_label = QLabel("00:00:00.000 / 00:00:00.000", objectName="time")
        row.addWidget(self.time_label)
        self.edited_time_label = QLabel(objectName="hint")
        self.edited_time_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        row.addWidget(self.edited_time_label)
        row.addStretch()

        self.btn_prev_file = _tool(tip="Arquivo anterior da pasta (Page Up)", icon=st.standardIcon(QStyle.SP_ArrowBack))
        self.btn_next_file = _tool(tip="Próximo arquivo da pasta (Page Down)", icon=st.standardIcon(QStyle.SP_ArrowForward))
        self.speed_label = QLabel("1.00x", objectName="hint")
        self.btn_subs = _tool("Legendas", "Escolher legenda")
        self.btn_subs.setPopupMode(QToolButton.InstantPopup)
        self.btn_audio = _tool("Áudio", "Escolher faixa de áudio")
        self.btn_audio.setPopupMode(QToolButton.InstantPopup)
        self.btn_fullscreen = _tool("Tela cheia", "Tela cheia (F11, Enter ou duplo clique no vídeo) — Esc para sair",
                                    icon=st.standardIcon(QStyle.SP_TitleBarMaxButton))
        self.btn_playlist = _tool("☰ Playlist", "Mostrar / ocultar a playlist da pasta (F6)", checkable=True)
        self.btn_playlist.clicked.connect(lambda: self.toggle_playlist())
        row.addWidget(self.btn_playlist)
        self.player_widgets = [self.btn_prev_file, self.btn_next_file, self.speed_label]
        for w in (self.btn_prev_file, self.btn_next_file, self.speed_label, self.btn_subs, self.btn_audio, self.btn_fullscreen):
            row.addWidget(w)

        row.addSpacing(4)
        self.btn_mute = _tool(tip="Mudo (M)", icon=st.standardIcon(QStyle.SP_MediaVolume))
        self.volume_slider = QSlider(Qt.Horizontal)
        self.volume_slider.setRange(0, 150)
        self.volume_slider.setFixedWidth(80)
        self.volume_slider.setFocusPolicy(Qt.NoFocus)
        self.volume_slider.setToolTip("Volume (↑/↓ ou roda do mouse sobre o vídeo)")
        row.addWidget(self.btn_mute)
        row.addWidget(self.volume_slider)
        v.addLayout(row)

    def _build_editor_panel(self):
        self.editor_panel = QWidget(objectName="editorPanel")
        v = QVBoxLayout(self.editor_panel)
        v.setContentsMargins(10, 4, 10, 8)
        v.setSpacing(4)

        tools = QHBoxLayout()
        tools.setSpacing(5)
        self.btn_split = _tool("✂ Dividir", "Dividir o trecho na posição atual (S)\nDica: duplo clique na timeline também divide")
        self.btn_delete = _tool("🗑 Remover", "Remover o trecho selecionado (Delete)")
        self.btn_restore = _tool("↺ Restaurar", "Restaurar o trecho selecionado (Backspace)")
        self.btn_in = _tool("⟦ I", "Marcar início da seleção na posição atual (I)")
        self.btn_out = _tool("O ⟧", "Marcar fim da seleção na posição atual (O)")
        self.btn_cut_range = _tool("Remover I–O", "Remove o intervalo entre as marcas I e O (Shift+Delete)")
        self.btn_keep_range = _tool("Manter I–O", "Mantém apenas o intervalo entre I e O (Shift+K)")
        self.btn_undo = _tool("↶", "Desfazer (Ctrl+Z)")
        self.btn_redo = _tool("↷", "Refazer (Ctrl+Y)")
        self.btn_zoom_out = _tool("−", "Diminuir zoom da timeline (Ctrl+roda)")
        self.btn_zoom_fit = _tool("Ajustar", "Mostrar o vídeo inteiro na timeline")
        self.btn_zoom_in = _tool("+", "Aumentar zoom da timeline (Ctrl+roda)")
        for b in (self.btn_split, self.btn_delete, self.btn_restore):
            tools.addWidget(b)
        tools.addSpacing(6)
        for b in (self.btn_in, self.btn_out, self.btn_cut_range, self.btn_keep_range):
            tools.addWidget(b)
        tools.addSpacing(6)
        for b in (self.btn_undo, self.btn_redo):
            tools.addWidget(b)
        tools.addSpacing(6)
        for b in (self.btn_zoom_out, self.btn_zoom_fit, self.btn_zoom_in):
            tools.addWidget(b)
        tools.addStretch()
        self.edit_info = ElideLabel(objectName="hint")
        tools.addWidget(self.edit_info)
        tools.addSpacing(8)
        self.btn_export = QPushButton("Exportar...")
        self.btn_export.setObjectName("primary")
        self.btn_export.setFocusPolicy(Qt.NoFocus)
        self.btn_export.setToolTip("Gerar o novo arquivo de vídeo (Ctrl+E)")
        tools.addWidget(self.btn_export)
        v.addLayout(tools)

        v.addWidget(self.timeline)
        self.tl_scroll = QScrollBar(Qt.Horizontal)
        self.tl_scroll.setFocusPolicy(Qt.NoFocus)
        v.addWidget(self.tl_scroll)

    def _build_playlist_dock(self):
        self.playlist_panel = PlaylistPanel(self.settings)
        self.playlist_panel.play_requested.connect(lambda p: self.open_file(p, keep_playlist=True))
        dock = QDockWidget("Playlist", self)
        dock.setObjectName("playlistDock")
        dock.setWidget(self.playlist_panel)
        dock.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        dock.setFeatures(QDockWidget.DockWidgetClosable | QDockWidget.DockWidgetMovable)
        dock.setMinimumWidth(240)
        self.addDockWidget(Qt.RightDockWidgetArea, dock)
        self.resizeDocks([dock], [300], Qt.Horizontal)
        dock.hide()
        dock.visibilityChanged.connect(lambda v: self.btn_playlist.setChecked(dock.isVisible()))
        self.playlist_dock = dock

    def toggle_playlist(self):
        self.playlist_dock.setVisible(not self.playlist_dock.isVisible())

    def _act(self, menu: QMenu, text: str, slot, shortcut=None, checkable=False) -> QAction:
        a = QAction(text, self)
        if shortcut:
            if isinstance(shortcut, (list, tuple)):
                a.setShortcuts([QKeySequence(s) for s in shortcut])
            else:
                a.setShortcut(QKeySequence(shortcut))
        a.setCheckable(checkable)
        a.triggered.connect(slot)
        menu.addAction(a)
        self.addAction(a)  # atalhos valem mesmo com o menu oculto (tela cheia)
        return a

    def _build_menus(self):
        mb = self.menuBar()

        # ---- Arquivo
        m = mb.addMenu("&Arquivo")
        self._act(m, "Abrir vídeo...", self.open_dialog, "Ctrl+O")
        self._act(m, "Abrir URL / caminho...", self.open_url_dialog, "Ctrl+U")
        self.recent_menu = m.addMenu("Recentes")
        self._refresh_recent()
        m.addSeparator()
        self.act_export = self._act(m, "Exportar vídeo editado...", self.export, "Ctrl+E")
        self._act(m, "Informações do arquivo", self.show_info, "Ctrl+I")
        self._act(m, "Capturar quadro (imagem)", self.screenshot, "Ctrl+Shift+S")
        m.addSeparator()
        self._act(m, "Sair", self.close, "Alt+F4")

        # ---- Modo (reprodutor / editor)
        m = mb.addMenu("&Modo")
        grp = QActionGroup(self)
        self.act_mode_player = self._act(m, "▶  Reprodutor de vídeo", lambda: self.set_mode("player"), "Ctrl+1", True)
        self.act_mode_editor = self._act(m, "✂  Editor de cortes", lambda: self.set_mode("editor"), "Ctrl+2", True)
        grp.addAction(self.act_mode_player)
        grp.addAction(self.act_mode_editor)
        m.addSeparator()
        m.addAction("Tela cheia\tF11", lambda: self.toggle_fullscreen())
        m.addAction("Playlist\tF6", self.toggle_playlist)

        # ---- Reprodução
        m = mb.addMenu("&Reprodução")
        self._act(m, "Reproduzir / pausar", self.toggle_play, "Space")
        self._act(m, "Parar", self.stop)
        m.addSeparator()
        self._act(m, "Voltar 5 s", lambda: self.seek_rel(-5), "Left")
        self._act(m, "Avançar 5 s", lambda: self.seek_rel(5), "Right")
        self._act(m, "Voltar 1 s", lambda: self.seek_rel(-1), "Shift+Left")
        self._act(m, "Avançar 1 s", lambda: self.seek_rel(1), "Shift+Right")
        self._act(m, "Voltar 30 s", lambda: self.seek_rel(-30), "Ctrl+Left")
        self._act(m, "Avançar 30 s", lambda: self.seek_rel(30), "Ctrl+Right")
        self._act(m, "Quadro anterior", lambda: self.frame_step(False), "D")
        self._act(m, "Próximo quadro", lambda: self.frame_step(True), "F")
        self._act(m, "Ir para o início", lambda: self.seek_abs(0), "Home")
        self._act(m, "Ir para o fim", lambda: self.seek_abs(self.video.duration), "End")
        m.addSeparator()
        sm = m.addMenu("Velocidade")
        self._act(sm, "Mais rápido (+0,1x)", lambda: self.change_speed(0.1), "C")
        self._act(sm, "Mais lento (−0,1x)", lambda: self.change_speed(-0.1), "X")
        self._act(sm, "Velocidade normal", lambda: self.change_speed(0), "Z")
        m.addSeparator()
        self._act(m, "Vídeo anterior da playlist", lambda: self.playlist_step(-1), "PgUp")
        self._act(m, "Próximo vídeo da playlist", lambda: self.playlist_step(1), "PgDown")
        self._act(m, "Mostrar / ocultar playlist", self.toggle_playlist, "F6")
        m.addSeparator()
        self.act_fullscreen = self._act(m, "Tela cheia", lambda: self.toggle_fullscreen(), ["F11", "Return", "Alt+Return"], True)
        self._act(m, "Sair da tela cheia", lambda: self.toggle_fullscreen(False), "Esc")
        am = m.addMenu("Proporção da imagem")
        ag = QActionGroup(self)
        for label, val in (("Automática", "no"), ("16:9", "16:9"), ("4:3", "4:3"), ("21:9 (2.35:1)", "2.35:1"), ("1:1", "1:1")):
            a = self._act(am, label, lambda _=False, v=val: self.video.set_aspect(v), checkable=True)
            ag.addAction(a)
            if val == "no":
                a.setChecked(True)
        self.act_on_top = self._act(m, "Sempre visível (no topo)", self.toggle_on_top, "Ctrl+T", True)

        # ---- Áudio
        m = mb.addMenu("Á&udio")
        self.audio_tracks_menu = m.addMenu("Faixa de áudio")
        self._act(m, "Aumentar volume", lambda: self.change_volume(5), "Up")
        self._act(m, "Diminuir volume", lambda: self.change_volume(-5), "Down")
        self._act(m, "Mudo", self.toggle_mute, "M")
        m.addSeparator()
        self._act(m, "Atrasar áudio (+50 ms)", lambda: self._audio_delay(0.05), "Ctrl+.")
        self._act(m, "Adiantar áudio (−50 ms)", lambda: self._audio_delay(-0.05), "Ctrl+,")
        self._act(m, "Zerar atraso do áudio", lambda: self._audio_delay(None))
        self.btn_audio.setMenu(self.audio_tracks_menu)

        # ---- Legendas
        m = mb.addMenu("&Legendas")
        self.sub_tracks_menu = m.addMenu("Faixa de legenda")
        self._act(m, "Carregar legenda de arquivo...", self.load_subtitle_dialog, "Ctrl+L")
        self._act(m, "Mostrar / ocultar legenda", self.toggle_subs, "V")
        m.addSeparator()
        self._act(m, "Atrasar legenda (+100 ms)", lambda: self._sub_delay(0.1), ".")
        self._act(m, "Adiantar legenda (−100 ms)", lambda: self._sub_delay(-0.1), ",")
        self._act(m, "Zerar sincronia da legenda", lambda: self._sub_delay(None))
        m.addSeparator()
        self._act(m, "Aumentar tamanho", lambda: self._sub_scale(0.1), "Alt+Up")
        self._act(m, "Diminuir tamanho", lambda: self._sub_scale(-0.1), "Alt+Down")
        self._act(m, "Subir legenda", lambda: self._sub_pos(-2), "Alt+PgUp")
        self._act(m, "Descer legenda", lambda: self._sub_pos(2), "Alt+PgDown")
        self.btn_subs.setMenu(self.sub_tracks_menu)

        # ---- Editar (editor)
        m = mb.addMenu("&Editar")
        self.edit_menu = m
        self.act_undo = self._act(m, "Desfazer", self.model.undo, "Ctrl+Z")
        self.act_redo = self._act(m, "Refazer", self.model.redo, ["Ctrl+Y", "Ctrl+Shift+Z"])
        m.addSeparator()
        self.edit_actions = [
            self._act(m, "Dividir na posição atual", self.split, "S"),
            self._act(m, "Remover trecho selecionado", self.delete_selected, "Del"),
            self._act(m, "Restaurar trecho selecionado", self.restore_selected, "Backspace"),
            self._act(m, "Marcar início da seleção", self.mark_in, "I"),
            self._act(m, "Marcar fim da seleção", self.mark_out, "O"),
            self._act(m, "Limpar marcas I/O", self.model.clear_marks, "Shift+C"),
            self._act(m, "Remover intervalo I→O", lambda: self._apply_range(False), "Shift+Del"),
            self._act(m, "Manter só o intervalo I→O", lambda: self._apply_range(True), "Shift+K"),
            self._act(m, "Ir ao próximo corte", lambda: self._jump_boundary(1), "Ctrl+Down"),
            self._act(m, "Ir ao corte anterior", lambda: self._jump_boundary(-1), "Ctrl+Up"),
            self._act(m, "Juntar divisões desnecessárias", self.model.merge_all_kept),
            self._act(m, "Restaurar vídeo inteiro", self.model.restore_all),
        ]

        # ---- Ajuda
        m = mb.addMenu("Aj&uda")
        self._act(m, "Atalhos de teclado", self.show_shortcuts, "F1")
        self._act(m, "Sobre", self.show_about)

    def _connect(self):
        v = self.video
        v.position_changed.connect(self._on_position)
        v.duration_changed.connect(self._on_duration)
        v.pause_changed.connect(self._on_pause_changed)
        v.file_loaded.connect(self._on_file_loaded)
        v.tracks_changed.connect(self._rebuild_track_menus)
        v.end_reached.connect(self._on_eof)
        v.clicked.connect(lambda: self._click_timer.start())
        v.double_clicked.connect(self._double_click)
        v.wheel.connect(lambda d: self.change_volume(5 * d))
        v.seek_hook = self._preview_hook

        self.btn_play.clicked.connect(self.toggle_play)
        self.btn_stop.clicked.connect(self.stop)
        self.btn_start.clicked.connect(lambda: self.seek_abs(0))
        self.btn_end.clicked.connect(lambda: self.seek_abs(self.video.duration))
        self.btn_prev_frame.clicked.connect(lambda: self.frame_step(False))
        self.btn_next_frame.clicked.connect(lambda: self.frame_step(True))
        self.btn_prev_file.clicked.connect(lambda: self.playlist_step(-1))
        self.btn_next_file.clicked.connect(lambda: self.playlist_step(1))
        self.btn_fullscreen.clicked.connect(lambda: self.toggle_fullscreen())
        self.btn_mute.clicked.connect(self.toggle_mute)
        self.volume_slider.valueChanged.connect(lambda val: self.video.set_volume(val))
        self.preview_check.toggled.connect(lambda _: self._update_preview_flag())

        self.seek_slider.sliderPressed.connect(lambda: setattr(self, "_slider_dragging", True))
        self.seek_slider.sliderReleased.connect(self._slider_released)
        self.seek_slider.sliderMoved.connect(lambda val: self.video.seek(val / 1000.0, exact=False))

        self.btn_split.clicked.connect(self.split)
        self.btn_delete.clicked.connect(self.delete_selected)
        self.btn_restore.clicked.connect(self.restore_selected)
        self.btn_in.clicked.connect(self.mark_in)
        self.btn_out.clicked.connect(self.mark_out)
        self.btn_cut_range.clicked.connect(lambda: self._apply_range(False))
        self.btn_keep_range.clicked.connect(lambda: self._apply_range(True))
        self.btn_undo.clicked.connect(self.model.undo)
        self.btn_redo.clicked.connect(self.model.redo)
        self.btn_zoom_in.clicked.connect(lambda: self.timeline.zoom(1.6))
        self.btn_zoom_out.clicked.connect(lambda: self.timeline.zoom(1 / 1.6))
        self.btn_zoom_fit.clicked.connect(self.timeline.fit)
        self.btn_export.clicked.connect(self.export)

        self.timeline.seek_requested.connect(lambda t: self.video.seek(t))
        self.timeline.split_requested.connect(self._split_at)
        self.timeline.toggle_requested.connect(
            lambda i: self.model.set_enabled(i, not self.model.segments[i].enabled))
        self.timeline.view_changed.connect(self._on_view_changed)
        self.tl_scroll.valueChanged.connect(lambda val: self.timeline.set_offset(val / 1000.0))

        self.model.changed.connect(self._update_edit_ui)
        self.model.selection_changed.connect(self._update_edit_ui)

    # ================================================================== modos
    def set_mode(self, mode: str):
        self.mode = mode
        self.settings.setValue("mode", mode)
        editor = mode == "editor"
        self.act_mode_editor.setChecked(editor)
        self.act_mode_player.setChecked(not editor)
        self.editor_panel.setVisible(editor and not self._fullscreen)
        self.seek_row.setVisible(not editor)
        self.preview_check.setVisible(editor)
        self.edited_time_label.setVisible(editor)
        self.btn_stop.setVisible(not editor)
        self.btn_start.setVisible(editor)  # no reprodutor a barra de tempo já cumpre esse papel
        self.btn_end.setVisible(editor)
        for w in self.player_widgets:
            w.setVisible(not editor)
        self.edit_menu.menuAction().setVisible(editor)
        for a in self.edit_actions + [self.act_undo, self.act_redo, self.act_export]:
            a.setEnabled(editor)
        self._update_preview_flag()
        self._update_title()
        if editor and self.path:
            self.video.osd("Modo editor de cortes")
        elif self.path:
            self.video.osd("Modo reprodutor")

    # ================================================================== arquivos
    def _file_filter(self) -> str:
        vids = " ".join(f"*.{e}" for e in VIDEO_EXTS)
        auds = " ".join(f"*.{e}" for e in AUDIO_EXTS)
        return f"Vídeos ({vids});;Áudio ({auds});;Todos os arquivos (*)"

    def open_dialog(self):
        start = self.settings.value("last_dir", str(Path.home() / "Videos"))
        path, _ = QFileDialog.getOpenFileName(self, "Abrir vídeo", start, self._file_filter())
        if path:
            self.open_file(path)

    def open_url_dialog(self):
        from PySide6.QtWidgets import QInputDialog
        text, ok = QInputDialog.getText(self, "Abrir", "URL ou caminho do arquivo:")
        if ok and text.strip():
            self.open_file(text.strip().strip('"'))

    def _confirm_discard(self) -> bool:
        if self.path and self.model.is_modified:
            r = QMessageBox.question(
                self, APP_NAME, "Há cortes que ainda não foram exportados. Descartar as edições?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            return r == QMessageBox.Yes
        return True

    def open_file(self, path: str, keep_playlist: bool = False):
        if not self._confirm_discard():
            return
        self._save_resume()
        is_local = os.path.exists(path)
        self.path = os.path.abspath(path) if is_local else path
        self.info = None
        if is_local:
            self.settings.setValue("last_dir", str(Path(path).parent))
            self._add_recent(self.path)
            try:
                self.info = probe(self.path)
            except Exception as e:  # noqa: BLE001
                self.statusBar().showMessage(f"Não foi possível analisar o arquivo: {e}", 8000)
            if not keep_playlist:
                self._build_playlist(self.path)
        if not keep_playlist and not self._fullscreen:
            self.playlist_dock.show()
        self.playlist_panel.set_current(self.path)

        self.model.reset(self.info.duration if self.info else 0.0)
        self.timeline.reset()
        self._start_waveform()

        start = 0.0
        if self.mode == "player" and is_local:
            start = float(self.settings.value(f"resume/{self.path}", 0) or 0)
        self.video.load(self.path, start=start, pause=(self.mode == "editor"))
        if start > 0:
            QTimer.singleShot(600, lambda: self.video.osd(f"Retomando de {fmt_time(start, False)}", 2500))
        self.status_label.setText(self.info.summary() if self.info else "")
        self._update_title()

    def _on_file_loaded(self):
        d = self.video.duration
        if d > 0 and (self.model.duration <= 0 or not self.info):
            self.model.reset(d)
            self.timeline.reset()
        self.timeline.fit()
        self._on_duration(d)

    def _build_playlist(self, path: str, files: list[str] | None = None):
        """Playlist = todos os vídeos da pasta (ou os arquivos arrastados juntos)."""
        if files is None:
            files = videos_in_folder(Path(path).parent)
        if not any(os.path.normcase(f) == os.path.normcase(path) for f in files):
            files = sorted(files + [path], key=natural_key)  # ex.: arquivo de áudio
        self.playlist = files
        self.playlist_panel.set_files(files, path)

    def playlist_step(self, d: int, wrap: bool = False):
        nxt = self.playlist_panel.next_file(d, wrap=wrap)
        if nxt:
            self.open_file(nxt, keep_playlist=True)
        elif self.path:
            self.video.osd("Fim da playlist" if d > 0 else "Início da playlist")

    def _start_waveform(self):
        if self.wave_worker:
            self.wave_worker.stop()
            self.wave_worker.wait()
            self.wave_worker = None
        if self.info and self.info.audio:
            w = WaveformWorker(self.info.path, self.info.duration)
            w.partial.connect(self.timeline.set_peaks)
            w.ready.connect(self.timeline.set_peaks)
            self.wave_worker = w
            w.start(priority=w.Priority.LowPriority)

    def _add_recent(self, path: str):
        rec = [p for p in (self.settings.value("recent", []) or []) if p != path]
        rec.insert(0, path)
        self.settings.setValue("recent", rec[:12])
        self._refresh_recent()

    def _refresh_recent(self):
        self.recent_menu.clear()
        rec = self.settings.value("recent", []) or []
        if isinstance(rec, str):
            rec = [rec]
        for p in rec:
            self.recent_menu.addAction(Path(p).name, lambda p=p: self.open_file(p)).setToolTip(p)
        if not rec:
            self.recent_menu.addAction("(vazio)").setEnabled(False)

    def _save_resume(self):
        if not self.path or self.mode != "player" or not os.path.exists(self.path):
            return
        pos, dur = self.video.position, self.video.duration
        key = f"resume/{self.path}"
        if 30 < pos < dur - 30:
            self.settings.setValue(key, pos)
        else:
            self.settings.remove(key)

    def _update_title(self):
        name = Path(self.path).name if self.path else ""
        mode = "Editor" if self.mode == "editor" else "Reprodutor"
        self.setWindowTitle(f"{name} — {APP_NAME} [{mode}]" if name else f"{APP_NAME} [{mode}]")

    # ================================================================== arrastar e soltar
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if not paths:
            return
        subs = [p for p in paths if Path(p).suffix.lower().lstrip(".") in SUB_EXTS]
        others = [p for p in paths if p not in subs]
        if len(others) > 1:
            if self._confirm_discard():
                self.model.reset(0)  # já confirmado; evita perguntar de novo
                files = sorted(others, key=natural_key)
                self._build_playlist(files[0], files)
                self.open_file(files[0], keep_playlist=True)
                self.playlist_dock.show()
        elif others:
            self.open_file(others[0])
        for s in subs:
            if self.path:
                self.video.add_subtitle(s)
                self.video.osd(f"Legenda carregada: {Path(s).name}")

    # ================================================================== reprodução
    def toggle_play(self):
        if not self.path:
            self.open_dialog()
            return
        if self.video.paused and self._preview_enabled():
            pos = self.video.position
            nxt = self.model.next_kept_position(pos)
            if nxt is None:
                ranges = self.model.kept_ranges()
                nxt = ranges[0][0] if ranges else None
            if nxt is None:
                self.video.osd("Nenhum trecho mantido")
                return
            if abs(nxt - pos) > 0.02:
                self.video.seek(nxt)
        elif self.video.paused and self.video.duration and self.video.position >= self.video.duration - 0.05:
            self.video.seek(0)
        self.video.toggle_pause()

    def stop(self):
        self.video.set_paused(True)
        self.video.seek(0)

    def seek_rel(self, d: float):
        if self.path:
            self.video.seek_relative(d)
            self.video.osd(f"{'+' if d > 0 else '−'}{abs(d):g} s   {fmt_time(self.video.position + d, False)}")

    def seek_abs(self, t: float):
        if self.path:
            self.video.seek(t)

    def frame_step(self, forward: bool):
        if self.path:
            self.video.frame_step(forward)

    def change_speed(self, d: float):
        s = 1.0 if d == 0 else round(self.video.speed() + d, 2)
        self.video.set_speed(s)
        self.speed_label.setText(f"{self.video.speed():.2f}x")
        self.video.osd(f"Velocidade: {self.video.speed():.2f}x")

    def change_volume(self, d: float):
        v = self.video.volume() + d
        self.video.set_volume(v)
        self.volume_slider.blockSignals(True)
        self.volume_slider.setValue(int(self.video.volume()))
        self.volume_slider.blockSignals(False)
        self.video.osd(f"Volume: {int(self.video.volume())}%")

    def toggle_mute(self):
        self.video.toggle_mute()
        muted = bool(self.video.mpv.mute)
        self.btn_mute.setIcon(self.style().standardIcon(QStyle.SP_MediaVolumeMuted if muted else QStyle.SP_MediaVolume))
        self.video.osd("Mudo" if muted else f"Volume: {int(self.video.volume())}%")

    def toggle_on_top(self):
        on = self.act_on_top.isChecked()
        self.setWindowFlag(Qt.WindowStaysOnTopHint, on)
        self.show()

    def screenshot(self):
        if not self.path:
            return
        base = Path(self.path).stem if os.path.exists(self.path) else "captura"
        folder = Path(self.path).parent if os.path.exists(self.path) else Path.home()
        default = folder / f"{base}_{fmt_time(self.video.position).replace(':', '-')}.png"
        path, _ = QFileDialog.getSaveFileName(self, "Salvar quadro", str(default), "PNG (*.png);;JPEG (*.jpg)")
        if path:
            self.video.screenshot(path)
            self.video.osd("Quadro salvo")

    # --- legendas / áudio
    def _rebuild_track_menus(self):
        for kind, menu, none_label in (("sub", self.sub_tracks_menu, "Desativada"),
                                       ("audio", self.audio_tracks_menu, "Sem áudio")):
            menu.clear()
            grp = QActionGroup(menu)
            current = self.video.current_track(kind)
            off = menu.addAction(none_label, lambda k=kind: self._select_track(k, None))
            off.setCheckable(True)
            off.setChecked(current in (False, None, "no"))
            grp.addAction(off)
            tracks = self.video.tracks(kind)
            for t in tracks:
                parts = [f"#{t.get('id')}"]
                if t.get("title"):
                    parts.append(str(t["title"]))
                if t.get("lang"):
                    parts.append(f"[{t['lang']}]")
                codec = t.get("codec")
                if codec:
                    parts.append(f"({codec})")
                if t.get("external"):
                    parts.append("— externa")
                if kind == "audio" and t.get("demux-channel-count"):
                    parts.append(f"{t['demux-channel-count']}ch")
                a = menu.addAction(" ".join(parts), lambda k=kind, i=t.get("id"): self._select_track(k, i))
                a.setCheckable(True)
                a.setChecked(bool(t.get("selected")))
                grp.addAction(a)
            if kind == "sub":
                menu.addSeparator()
                menu.addAction("Carregar legenda de arquivo...", self.load_subtitle_dialog)
                n = len(tracks)
                self.btn_subs.setText(f"Legendas ({n})" if n else "Legendas")
            else:
                self.btn_audio.setText(f"Áudio ({len(tracks)})" if len(tracks) > 1 else "Áudio")

    def _select_track(self, kind: str, tid):
        self.video.set_track(kind, tid)
        label = "Legenda" if kind == "sub" else "Áudio"
        self.video.osd(f"{label}: {'desativada' if tid is None else '#' + str(tid)}")
        QTimer.singleShot(100, self._rebuild_track_menus)

    def load_subtitle_dialog(self):
        if not self.path:
            return
        start = str(Path(self.path).parent) if os.path.exists(self.path) else ""
        exts = " ".join(f"*.{e}" for e in SUB_EXTS)
        path, _ = QFileDialog.getOpenFileName(self, "Carregar legenda", start, f"Legendas ({exts});;Todos (*)")
        if path:
            self.video.add_subtitle(path)
            self.video.osd(f"Legenda carregada: {Path(path).name}")

    def toggle_subs(self):
        vis = not bool(self.video.mpv.sub_visibility)
        self.video.mpv.sub_visibility = vis
        self.video.osd("Legenda visível" if vis else "Legenda oculta")

    def _sub_delay(self, d):
        if d is None:
            self.video.mpv.sub_delay = 0
            val = 0
        else:
            val = self.video.adjust_sub_delay(d)
        self.video.osd(f"Atraso da legenda: {val * 1000:+.0f} ms")

    def _audio_delay(self, d):
        if d is None:
            self.video.mpv.audio_delay = 0
            val = 0
        else:
            val = self.video.adjust_audio_delay(d)
        self.video.osd(f"Atraso do áudio: {val * 1000:+.0f} ms")

    def _sub_scale(self, d):
        self.video.osd(f"Tamanho da legenda: {self.video.adjust_sub_scale(d) * 100:.0f}%")

    def _sub_pos(self, d):
        self.video.osd(f"Posição da legenda: {self.video.adjust_sub_pos(d)}")

    # --- tela cheia
    def toggle_fullscreen(self, value: bool | None = None):
        value = (not self._fullscreen) if value is None else value
        if value == self._fullscreen:
            return
        self._fullscreen = value
        self.act_fullscreen.setChecked(value)
        if value:
            self._was_maximized = self.isMaximized()
            self._dock_was_visible = self.playlist_dock.isVisible()
            self.playlist_dock.hide()
            self.menuBar().hide()
            self.statusBar().hide()
            self._set_fs_bars(False)
            self.showFullScreen()
            self._fs_last_move = time.monotonic()
            self._fs_timer.start(100)
            self.btn_fullscreen.setText("Sair da tela cheia")
            self.btn_fullscreen.setIcon(self.style().standardIcon(QStyle.SP_TitleBarNormalButton))
            QTimer.singleShot(300, lambda: self.video.osd(
                "Tela cheia — leve o mouse para baixo para ver os controles  •  Esc para sair", 2500))
        else:
            self._fs_timer.stop()
            self.menuBar().show()
            self.statusBar().show()
            self.controls.show()
            self.playlist_dock.setVisible(getattr(self, "_dock_was_visible", False))
            self.editor_panel.setVisible(self.mode == "editor")
            self.showMaximized() if getattr(self, "_was_maximized", False) else self.showNormal()
            self.btn_fullscreen.setText("Tela cheia")
            self.btn_fullscreen.setIcon(self.style().standardIcon(QStyle.SP_TitleBarMaxButton))
        self._reclaim_focus()

    def _set_fs_bars(self, show: bool):
        """Em tela cheia: mostra/oculta os controles (e a timeline, no modo editor)."""
        self.controls.setVisible(show)
        self.editor_panel.setVisible(show and self.mode == "editor")

    def _fs_poll(self):
        pos = QCursor.pos()
        now = time.monotonic()
        if pos != self._fs_last_cursor:
            self._fs_last_cursor = pos
            self._fs_last_move = now
        geo = self.geometry()
        if not geo.contains(pos):
            return
        shown = self.controls.isVisible()
        # Altura da área inferior que revela os controles.
        bars_h = self.controls.sizeHint().height()
        if self.mode == "editor":
            bars_h += self.editor_panel.sizeHint().height()
        over_bars = pos.y() >= geo.bottom() - bars_h
        if not shown:
            # Revela ao encostar o mouse na parte de baixo da tela.
            if pos.y() >= geo.bottom() - 60 and now - self._fs_last_move < 1.5:
                self._set_fs_bars(True)
        else:
            # Mantém visível enquanto o mouse estiver sobre os controles ou se mexendo;
            # some após 2,5 s parado fora deles. Nunca some com um menu aberto.
            menu_open = QApplication.activePopupWidget() is not None
            if not over_bars and not menu_open and now - self._fs_last_move > 2.5:
                self._set_fs_bars(False)

    # --- mouse no vídeo
    def _single_click(self):
        if self.path:
            self.toggle_play()
        self._reclaim_focus()

    def _double_click(self):
        self._click_timer.stop()
        self.toggle_fullscreen()
        self._reclaim_focus()

    def _reclaim_focus(self):
        """A janela nativa do mpv pode pegar o foco do teclado; devolve para o Qt."""
        self.activateWindow()
        if os.name == "nt":
            import ctypes
            ctypes.windll.user32.SetFocus(int(self.winId()))
        self.timeline.setFocus()

    # ================================================================== atualização
    def _on_position(self, pos: float):
        dur = self.video.duration
        self.time_label.setText(f"{fmt_time(pos)} / {fmt_time(dur)}")
        if self.mode == "editor":
            self.timeline.set_position(pos, follow=not self.video.paused)
            idx = self.model.index_at(pos)
            if idx != self.model.selected and not self._preview_active:
                self.model.select(idx)
            if self.model.is_modified:
                ed = self._edited_position(pos)
                self.edited_time_label.setText(f"editado: {fmt_time(ed, False)} / {fmt_time(self.model.edited_duration(), False)}")
            else:
                self.edited_time_label.setText("")
        elif not self._slider_dragging:
            self.seek_slider.blockSignals(True)
            self.seek_slider.setValue(int(pos * 1000))
            self.seek_slider.blockSignals(False)

    def _edited_position(self, pos: float) -> float:
        total = 0.0
        for a, b in self.model.kept_ranges():
            if pos >= b:
                total += b - a
            elif pos > a:
                total += pos - a
                break
            else:
                break
        return total

    def _on_duration(self, d: float):
        self.seek_slider.setRange(0, int(d * 1000))
        self.time_label.setText(f"{fmt_time(self.video.position)} / {fmt_time(d)}")

    def _on_pause_changed(self, paused: bool):
        icon = QStyle.SP_MediaPlay if paused else QStyle.SP_MediaPause
        self.btn_play.setIcon(self.style().standardIcon(icon))
        self._update_preview_flag()

    def _on_eof(self):
        """Reprodução em sequência: ao terminar, abre o próximo vídeo da playlist.
        No modo editor não avança (para não perder os cortes em andamento)."""
        if self.mode != "player" or not self.playlist_panel.sequence.isChecked():
            return
        if self.path:
            self.settings.remove(f"resume/{self.path}")  # assistiu até o fim
        nxt = self.playlist_panel.next_file(1, wrap=self.playlist_panel.repeat.isChecked())
        if nxt:
            QTimer.singleShot(400, lambda: self.open_file(nxt, keep_playlist=True))

    def _slider_released(self):
        self._slider_dragging = False
        self.video.seek(self.seek_slider.value() / 1000.0)

    def _on_view_changed(self, offset: float, visible: float, duration: float):
        self.tl_scroll.blockSignals(True)
        self.tl_scroll.setRange(0, max(0, int((duration - visible) * 1000)))
        self.tl_scroll.setPageStep(max(1, int(visible * 1000)))
        self.tl_scroll.setSingleStep(max(1, int(visible * 100)))
        self.tl_scroll.setValue(int(offset * 1000))
        self.tl_scroll.blockSignals(False)
        self.tl_scroll.setVisible(duration - visible > 0.01)

    # --- pré-visualização do vídeo editado
    def _preview_enabled(self) -> bool:
        return self.mode == "editor" and self.preview_check.isChecked() and self.model.is_modified

    def _update_preview_flag(self):
        self._kept_cache = self.model.kept_ranges()
        self._preview_active = self._preview_enabled()

    def _preview_hook(self, pos: float):
        """Roda na thread de eventos do mpv a cada quadro: pula trechos removidos."""
        if not self._preview_active:
            return
        ranges = self._kept_cache
        target = None
        for a, b in ranges:
            if pos < a - 0.02:
                target = a
                break
            if pos < b - 0.01:
                return  # dentro de um trecho mantido
        now = time.monotonic()
        if now - self._last_hook_seek < 0.3:
            return
        self._last_hook_seek = now
        m = self.video.mpv
        if target is None:
            m.command_async("set", "pause", "yes")
            if ranges:
                m.command_async("seek", f"{ranges[-1][1] - 0.001:.4f}", "absolute+exact")
        else:
            m.command_async("seek", f"{target:.4f}", "absolute+exact")

    # ================================================================== edição
    def _require_file(self) -> bool:
        if not self.path or self.model.duration <= 0:
            self.statusBar().showMessage("Abra um vídeo primeiro.", 3000)
            return False
        return True

    def split(self):
        if self._require_file():
            self._split_at(self.video.position)

    def _split_at(self, t: float):
        if self.model.split(t):
            self.video.osd(f"Dividido em {fmt_time(t)}")
        else:
            self.statusBar().showMessage("Não é possível dividir aqui (muito perto de um corte).", 3000)

    def delete_selected(self):
        if not self._require_file():
            return
        m = self.model
        # Com marcas I/O definidas, "Remover" tira exatamente o intervalo marcado.
        if m.in_point is not None or m.out_point is not None:
            self._apply_range(False)
            return
        # Senão, remove o trecho que está sob a agulha de reprodução.
        idx = m.index_at(self.video.position)
        if len(m.segments) == 1:
            self.statusBar().showMessage(
                "Divida o vídeo primeiro (S) ou marque início/fim (I/O) para escolher o que remover.", 6000)
            self.video.osd("Divida (S) ou marque início/fim (I/O) antes de remover", 2500)
            return
        m.select(idx)
        m.set_enabled(idx, False)
        seg = m.segments[idx]
        self.video.osd(f"Trecho removido: {fmt_time(seg.start, False)} – {fmt_time(seg.end, False)}")

    def restore_selected(self):
        if self._require_file() and self.model.selected >= 0:
            self.model.set_enabled(self.model.selected, True)

    def mark_in(self):
        if self._require_file():
            self.model.set_in(self.video.position)

    def mark_out(self):
        if self._require_file():
            self.model.set_out(self.video.position)

    def _apply_range(self, keep: bool):
        if self._require_file() and not self.model.apply_range(keep):
            self.statusBar().showMessage("Marque o início (I) e/ou o fim (O) da seleção primeiro.", 4000)

    def _jump_boundary(self, d: int):
        if not self._require_file():
            return
        pos = self.video.position
        pts = self.model.boundaries()
        cand = [p for p in pts if p > pos + 0.01] if d > 0 else [p for p in pts if p < pos - 0.01]
        if cand:
            self.video.seek(cand[0] if d > 0 else cand[-1])

    def _update_edit_ui(self):
        m = self.model
        has = m.duration > 0
        sel = m.segments[m.selected] if 0 <= m.selected < len(m.segments) else None
        self.btn_split.setEnabled(has)
        self.btn_delete.setEnabled(has and (sel is None or sel.enabled))
        self.btn_restore.setEnabled(has and sel is not None and not sel.enabled)
        self.btn_in.setEnabled(has)
        self.btn_out.setEnabled(has)
        marks = m.in_point is not None or m.out_point is not None
        self.btn_cut_range.setEnabled(marks)
        self.btn_keep_range.setEnabled(marks)
        self.btn_undo.setEnabled(m.can_undo())
        self.btn_redo.setEnabled(m.can_redo())
        self.btn_export.setEnabled(has and bool(m.kept_ranges()))
        if has:
            kept = m.kept_ranges()
            removed = m.duration - m.edited_duration()
            txt = f"Resultado: {fmt_time(m.edited_duration(), False)}  •  {len(kept)} trecho(s)"
            if removed > 0.001:
                txt += f"  •  removido {fmt_time(removed, False)}"
            self.edit_info.setText(txt)
        else:
            self.edit_info.setText("")
        self._update_preview_flag()

    # ================================================================== exportação
    def export(self):
        if self.mode != "editor" or not self._require_file():
            return
        if not self.info:
            QMessageBox.warning(self, "Exportar", "Este arquivo não pôde ser analisado pelo FFmpeg; não é possível exportar.")
            return
        m = self.model
        # Marcas I/O que ainda não foram aplicadas: pergunta o que fazer com elas.
        if m.in_point is not None or m.out_point is not None:
            a = fmt_time(m.in_point if m.in_point is not None else 0, False)
            b = fmt_time(m.out_point if m.out_point is not None else m.duration, False)
            c = choose(self, "Exportar",
                       f"Você marcou o intervalo {a} → {b}, mas ele ainda não foi aplicado.\n\n"
                       "O que deseja fazer com ele?",
                       ["Exportar só esse intervalo", "Remover esse intervalo", "Ignorar as marcas"])
            if c == -1:
                return
            if c in (0, 1):
                m.apply_range(keep_inside=(c == 0))
            else:
                m.clear_marks()
        ranges = m.kept_ranges()
        if not ranges:
            QMessageBox.information(self, "Exportar", "Todos os trechos foram removidos.")
            return
        if m.edited_duration() >= m.duration - 0.001:
            r = QMessageBox.question(
                self, "Exportar",
                "Nenhum trecho foi removido: o arquivo exportado seria igual ao original.\n\n"
                "Para cortar: posicione a agulha, divida com S (ou ✂ Dividir), coloque a agulha no "
                "trecho indesejado e aperte Delete (🗑 Remover). Ele fica vermelho/hachurado.\n"
                "Ou marque início (I) e fim (O) e use Remover/Manter I–O.\n\n"
                "Exportar mesmo assim?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if r != QMessageBox.Yes:
                return
        self.video.set_paused(True)
        ExportDialog(self.info, ranges, self).exec()

    # ================================================================== diálogos
    def show_info(self):
        if not self.info:
            QMessageBox.information(self, "Informações", "Nenhum arquivo analisado.")
            return
        i = self.info
        lines = [f"<b>{Path(i.path).name}</b>", f"Formato: {i.format_name}",
                 f"Duração: {fmt_time(i.duration)}", f"Tamanho: {i.size / 1048576:.1f} MB",
                 f"Taxa total: {i.bitrate // 1000} kbps", ""]
        for v in i.video:
            lines.append(f"🎞 Vídeo #{v.index}: {v.codec} {v.width}x{v.height} {v.fps:.3f} fps, "
                         f"{v.pix_fmt} ({v.bit_depth}-bit){' HDR' if v.is_hdr else ''}"
                         + (f", {v.bitrate // 1000} kbps" if v.bitrate else ""))
        for a in i.audio:
            lines.append(f"🔊 Áudio #{a.index}: {a.codec} {a.sample_rate} Hz {a.channels}ch"
                         + (f", {a.bitrate // 1000} kbps" if a.bitrate else "")
                         + (f" [{a.language}]" if a.language else "") + (f" {a.title}" if a.title else ""))
        for s in i.subtitles:
            lines.append(f"💬 Legenda #{s.index}: {s.codec}" + (f" [{s.language}]" if s.language else "")
                         + (f" {s.title}" if s.title else ""))
        QMessageBox.information(self, "Informações do arquivo", "<br>".join(lines))

    def show_shortcuts(self):
        QMessageBox.information(self, "Atalhos de teclado", """
<table cellspacing=6>
<tr><td colspan=2><b>Reprodução</b></td></tr>
<tr><td>Espaço / clique no vídeo</td><td>Reproduzir / pausar</td></tr>
<tr><td>← / →</td><td>Voltar / avançar 5 s (Shift: 1 s, Ctrl: 30 s)</td></tr>
<tr><td>D / F</td><td>Quadro anterior / próximo</td></tr>
<tr><td>↑ / ↓ / roda do mouse</td><td>Volume</td></tr>
<tr><td>M</td><td>Mudo</td></tr>
<tr><td>C / X / Z</td><td>Mais rápido / mais lento / normal</td></tr>
<tr><td>F11 / Enter / duplo clique</td><td>Tela cheia (Esc para sair; mouse embaixo mostra os controles)</td></tr>
<tr><td>Page Up / Page Down</td><td>Vídeo anterior / próximo da playlist</td></tr>
<tr><td>F6</td><td>Mostrar / ocultar a playlist</td></tr>
<tr><td colspan=2><b>Legendas</b></td></tr>
<tr><td>Ctrl+L</td><td>Carregar legenda (ou arraste o arquivo .srt/.ass)</td></tr>
<tr><td>V</td><td>Mostrar / ocultar</td></tr>
<tr><td>, / .</td><td>Adiantar / atrasar legenda 100 ms</td></tr>
<tr><td>Alt+↑ / Alt+↓</td><td>Tamanho da legenda</td></tr>
<tr><td colspan=2><b>Editor de cortes</b></td></tr>
<tr><td>S / duplo clique na timeline</td><td>Dividir</td></tr>
<tr><td>Delete / Backspace</td><td>Remover / restaurar trecho selecionado</td></tr>
<tr><td>I / O</td><td>Marcar início / fim da seleção</td></tr>
<tr><td>Shift+Delete / Shift+K</td><td>Remover seleção / manter só a seleção</td></tr>
<tr><td>Ctrl+↑ / Ctrl+↓</td><td>Ir ao corte anterior / próximo</td></tr>
<tr><td>Ctrl+Z / Ctrl+Y</td><td>Desfazer / refazer</td></tr>
<tr><td>Ctrl+roda na timeline</td><td>Zoom</td></tr>
<tr><td>Ctrl+E</td><td>Exportar</td></tr>
<tr><td>Ctrl+1 / Ctrl+2</td><td>Modo reprodutor / editor</td></tr>
</table>""")

    def show_about(self):
        QMessageBox.about(self, f"Sobre o {APP_NAME}",
                          f"<b>{APP_NAME}</b> — reprodutor e cortador de vídeos sem perda de qualidade.<br><br>"
                          "Reprodução: libmpv • Exportação: FFmpeg • Interface: Qt (PySide6)")

    # ================================================================== fechar
    def closeEvent(self, e):
        if not self._confirm_discard():
            e.ignore()
            return
        self._save_resume()
        self.settings.setValue("volume", self.video.volume())
        if self.wave_worker:
            self.wave_worker.stop()
            self.wave_worker.wait()
        self.playlist_panel.shutdown()
        self.video.shutdown()
        super().closeEvent(e)
