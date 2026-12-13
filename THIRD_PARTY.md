# Componentes de terceiros

O TrimV é distribuído sob a GPL-2.0 (veja `LICENSE`). Os pacotes prontos incluem estes
programas e bibliotecas, cada um sob a sua própria licença:

| Componente | Uso | Licença | Código-fonte |
|---|---|---|---|
| FFmpeg / FFprobe (builds de BtbN) | exportação e análise dos vídeos | GPL-3.0 | https://ffmpeg.org · https://github.com/BtbN/FFmpeg-Builds |
| libmpv (Windows: builds de shinchiro) | reprodução de vídeo e legendas | GPL-2.0+ | https://mpv.io · https://github.com/shinchiro/mpv-winbuild-cmake |
| Qt 6 / PySide6 | interface gráfica | LGPL-3.0 | https://www.qt.io · https://wiki.qt.io/Qt_for_Python |
| python-mpv | ligação Python para a libmpv | GPL-2.0+ / LGPL-2.1+ | https://github.com/jaseg/python-mpv |
| Python | interpretador embutido | PSF | https://www.python.org |

O FFmpeg roda como programa separado (não é ligado ao TrimV). No Linux, a libmpv é a do
próprio sistema.
