"""Ponto de entrada do TrimV.

Uso:  python main.py [arquivo_de_video]
      python main.py --selftest      (abre a janela, toca um vídeo de teste e sai; usado no CI)
"""
import sys

from trimv.tools import APP_DIR, BIN_DIR, NO_WINDOW, ffmpeg_path, find_binary, libmpv_install_hint, setup_environment

setup_environment()  # precisa vir antes de importar a libmpv e o Qt


def _icon_path():
    from pathlib import Path
    for base in (BIN_DIR.parent, APP_DIR):
        p = Path(base) / "assets" / "trimv.png"
        if p.exists():
            return str(p)
    return None


def main() -> int:
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QMessageBox

    from trimv import __version__

    selftest = "--selftest" in sys.argv
    args = [a for a in sys.argv[1:] if a != "--selftest"]

    app = QApplication(sys.argv[:1])
    app.setApplicationName("TrimV")
    app.setApplicationVersion(__version__)
    app.setDesktopFileName("trimv")
    icon = _icon_path()
    if icon:
        app.setWindowIcon(QIcon(icon))

    from trimv.style import apply_dark_theme
    apply_dark_theme(app)

    missing, hints = [], []
    if not ffmpeg_path() or not find_binary("ffprobe"):
        missing.append("FFmpeg / FFprobe")
        hints.append("Rode no terminal:\n    python setup_deps.py")
    try:
        import mpv  # noqa: F401
    except (OSError, AttributeError) as e:
        missing.append(f"libmpv ({e})" if selftest else "libmpv")
        hints.append(libmpv_install_hint())
    if missing:
        msg = "Componentes não encontrados: " + ", ".join(missing) + "\n\n" + "\n\n".join(dict.fromkeys(hints))
        if selftest:
            print("SELFTEST FALHOU:", msg)
        else:
            QMessageBox.critical(None, "TrimV", msg)
        return 1

    from trimv.app import MainWindow

    win = MainWindow()
    if selftest:
        from PySide6.QtCore import Qt
        win.setAttribute(Qt.WA_ShowWithoutActivating)
    win.show()
    if selftest:
        return _selftest(app, win)
    if args:
        win.open_file(args[0])
    return app.exec()


def _selftest(app, win) -> int:
    """Gera um vídeo curto, abre no player, toca e confere se a posição avançou."""
    import subprocess
    import tempfile
    from pathlib import Path

    from PySide6.QtCore import QTimer

    tmp = Path(tempfile.mkdtemp()) / "selftest.mp4"
    subprocess.run([ffmpeg_path(), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x240:r=25:d=3",
                    "-f", "lavfi", "-i", "sine=d=3", "-c:v", "libx264", "-c:a", "aac", "-shortest", str(tmp)],
                   check=True, creationflags=NO_WINDOW)
    result = {"ok": False}
    win.move(-4000, -4000)  # o autoteste não precisa aparecer na tela
    win.set_mode("player")
    win.open_file(str(tmp))

    def check():
        pos = win.video.position
        result["ok"] = pos > 0.3 and win.info is not None
        print(f"SELFTEST posição={pos:.2f}s info={'ok' if win.info else 'falhou'} "
              f"-> {'OK' if result['ok'] else 'FALHOU'}", flush=True)
        win.close()
        app.quit()

    QTimer.singleShot(4000, check)
    app.exec()
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
