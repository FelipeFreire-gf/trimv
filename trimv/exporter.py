"""Geração do arquivo final com FFmpeg, preservando a qualidade.

Dois caminhos:

* **copy**   – cópia direta dos fluxos (sem recodificar): qualidade idêntica ao original,
               muito rápido. Os cortes se alinham ao quadro-chave (keyframe) mais próximo.
* **encode** – recodifica com parâmetros de alta qualidade, cortes exatos no quadro.
               Resolução, taxa de quadros, profundidade de cor (8/10 bits), metadados de cor
               (HDR), taxa de amostragem e canais de áudio são mantidos do original.

Ao final, o arquivo gerado é analisado com ffprobe e comparado com o esperado.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from .media_info import MediaInfo, probe
from .tools import NO_WINDOW, ffmpeg_path, ffprobe_path, fmt_time

# Arquivos como AVI com H.264 ou VOB/MPG de DVD têm pacotes sem marcação de tempo;
# sem isto, a cópia direta para MKV falha com "Can't write packet with unknown timestamp".
GENPTS = ["-fflags", "+genpts"]

# Codecs que cada formato aceita sem recodificar (usado para avisar antes de exportar).
COPY_COMPAT = {
    "mp4": {
        "video": {"h264", "hevc", "av1", "vp9", "mpeg4", "mpeg2video", "mpeg1video", "mjpeg"},
        "audio": {"aac", "mp3", "mp2", "ac3", "eac3", "opus", "flac", "alac", "pcm_s16le", "pcm_s24le"},
    },
    "mov": {
        "video": {"h264", "hevc", "mpeg4", "mpeg2video", "mjpeg", "prores", "dnxhd"},
        "audio": {"aac", "mp3", "ac3", "alac", "pcm_s16le", "pcm_s24le", "pcm_s16be", "pcm_s24be"},
    },
}


def copy_incompatible(info: MediaInfo, container: str) -> list[str]:
    """Codecs do arquivo que não cabem no formato escolhido em cópia direta."""
    allowed = COPY_COMPAT.get(container)
    if not allowed:
        return []  # MKV aceita praticamente tudo
    bad = [v.codec for v in info.video[:1] if v.codec not in allowed["video"]]
    bad += [a.codec for a in info.audio if a.codec not in allowed["audio"]]
    return sorted(set(bad))


TEXT_SUB_OK = {
    "mkv": True,   # qualquer legenda
    "mp4": False,  # só texto (mov_text)
    "mov": False,
}


@dataclass
class ExportSettings:
    output: str
    mode: str = "copy"            # "copy" | "encode"
    video_codec: str = "libx264"  # libx264 | libx265 | libsvtav1 | lossless
    crf: int = 16
    preset: str = "slow"
    height: int | None = None     # None = resolução original
    audio_codec: str = "aac"      # aac | flac | opus | pcm
    audio_kbps: int | None = None  # None = automático (>= original)
    keep_subtitles: bool = True

    @property
    def container(self) -> str:
        ext = Path(self.output).suffix.lower().lstrip(".")
        return {"m4v": "mp4", "webm": "mkv", "mka": "mkv"}.get(ext, ext) or "mkv"


@dataclass
class CheckResult:
    label: str
    ok: bool
    detail: str


@dataclass
class ExportResult:
    ok: bool
    message: str
    checks: list[CheckResult] = field(default_factory=list)


# --------------------------------------------------------------------------- ajudantes
def auto_audio_kbps(src_kbps: int, channels: int, codec: str) -> int:
    """Taxa de áudio que não perde qualidade perceptível em relação ao original."""
    per_channel = {"aac": 160, "opus": 128}.get(codec, 160)
    floor = per_channel * max(1, channels)
    return min(max(floor, src_kbps, 320 if channels <= 2 else floor), 1024 if codec == "opus" else 768)


def list_keyframes(path: str, stream_index: int) -> list[float]:
    """Tempos dos quadros-chave (lê só os pacotes, sem decodificar: rápido)."""
    exe = ffprobe_path()
    out = subprocess.run(
        [exe, "-v", "error", "-select_streams", str(stream_index), "-show_entries",
         "packet=pts_time,flags", "-of", "csv=p=0", path],
        capture_output=True, creationflags=NO_WINDOW,
    )
    kfs = []
    for line in out.stdout.decode("ascii", "replace").splitlines():
        parts = line.split(",")
        if len(parts) >= 2 and "K" in parts[1]:
            try:
                kfs.append(float(parts[0]))
            except ValueError:
                pass
    return sorted(kfs)


def snap_to_keyframes(ranges: list[tuple[float, float]], kfs: list[float]) -> list[tuple[float, float]]:
    """Na cópia direta o trecho só pode começar num keyframe: usa o anterior ao corte."""
    import bisect
    if not kfs:
        return ranges
    out = []
    for a, b in ranges:
        i = bisect.bisect_right(kfs, a + 0.002) - 1
        ka = kfs[i] if i >= 0 else 0.0
        if out and ka <= out[-1][1] + 0.001:
            # O keyframe cai dentro do trecho anterior: os dois viram um trecho só.
            out[-1] = (out[-1][0], b)
        else:
            out.append((ka, b))
    return out


def _concat_line(path: str, duration: float) -> str:
    """Entrada da lista do concat. A duração explícita impede que uma legenda que
    passa do corte "estique" o trecho e atrase tudo o que vem depois."""
    p = Path(path).as_posix().replace("'", "'\\''")
    return f"file '{p}'\nduration {duration:.6f}\n"


def _subtitle_streams(info: MediaInfo, container: str) -> tuple[list[int], str | None]:
    """Índices das legendas que cabem no container e o codec de saída (None = copiar)."""
    if container == "mkv":
        return [s.index for s in info.subtitles], None
    text = [s.index for s in info.subtitles if s.is_text]
    return text, "mov_text"


def _pix_fmt(info: MediaInfo, codec: str) -> str:
    v = info.main_video
    ten = v is not None and v.bit_depth >= 10
    chroma444 = v is not None and "444" in (v.pix_fmt or "")
    chroma422 = v is not None and "422" in (v.pix_fmt or "")
    if codec == "libsvtav1":
        return "yuv420p10le"  # SVT-AV1 só faz 4:2:0; 10 bits sempre (melhor qualidade)
    base = "yuv444p" if chroma444 else "yuv422p" if chroma422 else "yuv420p"
    return base + ("10le" if ten else "")


def _color_args(info: MediaInfo) -> list[str]:
    v = info.main_video
    if not v:
        return []
    args = []
    for flag, val in (("-color_primaries", v.color_primaries), ("-color_trc", v.color_trc),
                      ("-colorspace", v.colorspace), ("-color_range", v.color_range)):
        if val and val not in ("unknown", "reserved"):
            args += [flag, val]
    return args


def video_encoder_args(info: MediaInfo, s: ExportSettings) -> list[str]:
    container = s.container
    pix = _pix_fmt(info, s.video_codec)
    v = info.main_video
    if s.video_codec == "lossless":
        args = ["-c:v", "libx264", "-preset", "veryfast", "-qp", "0", "-pix_fmt", pix]
    elif s.video_codec == "libx265":
        x265 = ["log-level=error"]
        if v and v.is_hdr:
            x265 += ["hdr10-opt=1", "repeat-headers=1"]
            for k, val in (("colorprim", v.color_primaries), ("transfer", v.color_trc),
                           ("colormatrix", v.colorspace)):
                if val and val != "unknown":
                    x265.append(f"{k}={val}")
        args = ["-c:v", "libx265", "-preset", s.preset, "-crf", str(s.crf), "-pix_fmt", pix,
                "-x265-params", ":".join(x265)]
        if container in ("mp4", "mov"):
            args += ["-tag:v", "hvc1"]  # compatibilidade com players da Apple / Windows
    elif s.video_codec == "libsvtav1":
        svt_preset = {"veryslow": "3", "slower": "4", "slow": "5", "medium": "6",
                      "fast": "8", "faster": "10", "veryfast": "12"}.get(s.preset, "6")
        args = ["-c:v", "libsvtav1", "-preset", svt_preset, "-crf", str(s.crf), "-pix_fmt", pix]
    else:
        args = ["-c:v", "libx264", "-preset", s.preset, "-crf", str(s.crf), "-pix_fmt", pix]
    return args + _color_args(info)


def audio_encoder_args(info: MediaInfo, s: ExportSettings) -> list[str]:
    args: list[str] = []
    for k, a in enumerate(info.audio):
        src_kbps = a.bitrate // 1000 if a.bitrate else 0
        if s.audio_codec == "flac":
            args += [f"-c:a:{k}", "flac"]
        elif s.audio_codec == "pcm":
            args += [f"-c:a:{k}", "pcm_s24le"]
        elif s.audio_codec == "opus":
            kbps = s.audio_kbps or auto_audio_kbps(src_kbps, a.channels, "opus")
            args += [f"-c:a:{k}", "libopus", f"-b:a:{k}", f"{kbps}k"]
            if a.channels > 2:
                args += [f"-mapping_family:a:{k}", "1"]
        else:
            kbps = s.audio_kbps or auto_audio_kbps(src_kbps, a.channels, "aac")
            args += [f"-c:a:{k}", "aac", f"-b:a:{k}", f"{kbps}k"]
        if s.audio_codec != "opus":
            args += [f"-ar:a:{k}", str(a.sample_rate)]
        if a.language:
            args += [f"-metadata:s:a:{k}", f"language={a.language}"]
        if a.title:
            args += [f"-metadata:s:a:{k}", f"title={a.title}"]
    return args


# --------------------------------------------------------------------------- worker
class ExportWorker(QThread):
    progress = Signal(float, str)   # 0..1, texto do passo
    log = Signal(str)
    finished_result = Signal(object)  # ExportResult

    def __init__(self, info: MediaInfo, ranges: list[tuple[float, float]], settings: ExportSettings):
        super().__init__()
        self.info = info
        self.ranges = ranges
        self.s = settings
        self._proc: subprocess.Popen | None = None
        self._cancel = threading.Event()
        self.total = sum(b - a for a, b in ranges)
        self.keyframe_extra = 0.0

    def cancel(self) -> None:
        self._cancel.set()
        p = self._proc
        if p and p.poll() is None:
            try:
                p.stdin.write(b"q")
                p.stdin.flush()
            except Exception:
                pass
            p.terminate()

    # ------------------------------------------------------------------ execução
    def run(self) -> None:
        ffmpeg = ffmpeg_path()
        if not ffmpeg:
            self.finished_result.emit(ExportResult(False, "FFmpeg não encontrado. Rode setup_deps.py."))
            return
        try:
            tmp = Path(tempfile.mkdtemp(prefix=".trimv_tmp_", dir=Path(self.s.output).parent))
        except OSError:
            tmp = Path(tempfile.mkdtemp(prefix="trimv_"))
        try:
            if self.s.mode == "copy":
                self._run_copy(ffmpeg, tmp)
            else:
                self._run_encode(ffmpeg, tmp)
            if self._cancel.is_set():
                raise _Cancelled()
            self.progress.emit(1.0, "Verificando qualidade do arquivo gerado...")
            checks = self._verify()
            ok = all(c.ok for c in checks)
            msg = "Exportação concluída." if ok else "Exportação concluída, mas há divergências."
            result = ExportResult(True, msg, checks)
        except _Cancelled:
            self._remove_output()
            result = ExportResult(False, "Exportação cancelada.")
        except Exception as e:  # noqa: BLE001
            self._remove_output()
            result = ExportResult(False, str(e) or repr(e))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        # Último passo da thread: o resultado só é avisado depois da limpeza.
        self.finished_result.emit(result)

    def _remove_output(self) -> None:
        try:
            if os.path.exists(self.s.output):
                os.remove(self.s.output)
        except OSError:
            pass

    def _ffmpeg(self, args: list[str], step: str, base: float, span: float, seconds: float) -> None:
        """Roda o ffmpeg reportando progresso. base/span: fatia da barra total."""
        if self._cancel.is_set():
            raise _Cancelled()
        cmd = [args[0], "-hide_banner", "-y", "-progress", "pipe:1",
               "-nostats", "-loglevel", "error"] + args[1:]
        self.log.emit(subprocess.list2cmdline(cmd))
        self.progress.emit(base, step)
        self._proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=NO_WINDOW,
        )
        err_chunks: list[bytes] = []
        t = threading.Thread(target=lambda: err_chunks.append(self._proc.stderr.read()), daemon=True)
        t.start()
        for raw in self._proc.stdout:
            line = raw.decode("utf-8", "replace").strip()
            if line.startswith("out_time_us=") and seconds > 0:
                try:
                    done = int(line.split("=", 1)[1]) / 1e6
                except ValueError:
                    continue
                frac = min(1.0, max(0.0, done / seconds))
                self.progress.emit(base + span * frac, f"{step}  {fmt_time(done, False)} / {fmt_time(seconds, False)}")
        self._proc.wait()
        t.join(timeout=5)
        code = self._proc.returncode
        self._proc = None
        if self._cancel.is_set():
            raise _Cancelled()
        if code != 0:
            err = b"".join(err_chunks).decode("utf-8", "replace").strip()
            self.log.emit(err)
            raise RuntimeError(f"FFmpeg falhou ({step}):\n{err[-1500:]}")

    # ----------------------------------------------------------------- cópia direta
    def _map_args(self, sub_idx: list[int]) -> list[str]:
        args = []
        for v in self.info.video[:1]:
            args += ["-map", f"0:{v.index}"]
        for a in self.info.audio:
            args += ["-map", f"0:{a.index}"]
        if self.s.keep_subtitles:
            for i in sub_idx:
                args += ["-map", f"0:{i}"]
        return args

    def _needs_clean_copy(self) -> bool:
        """AVI, VOB/MPG, TS, WMV, FLV... têm timestamps e índices pouco confiáveis para cortar
        sem recodificar. Só MP4/MOV e MKV/WebM são cortados diretamente."""
        f = self.info.format_name
        return not ("matroska" in f or "mov" in f or "mp4" in f)

    def _run_copy(self, ffmpeg: str, tmp: Path) -> None:
        whole = (len(self.ranges) == 1 and self.ranges[0][0] <= 0.001
                 and self.ranges[0][1] >= self.info.duration - 0.001)
        if whole or not self._needs_clean_copy():
            self._run_copy_from(ffmpeg, tmp)
            return
        # 1) Cópia bit a bit do arquivo inteiro para um MKV temporário (sem perda nenhuma),
        #    com marcações de tempo regeneradas; 2) os cortes são feitos a partir dele.
        clean = tmp / "fonte_limpa.mkv"
        maps = []
        for v in self.info.video[:1]:
            maps += ["-map", f"0:{v.index}"]
        for st in self.info.audio + self.info.subtitles:
            maps += ["-map", f"0:{st.index}"]
        self._ffmpeg([ffmpeg, *GENPTS, "-i", self.info.path, *maps, "-c", "copy",
                      "-map_metadata", "0", "-map_chapters", "-1", str(clean)],
                     "Preparando o arquivo (cópia sem perdas)", 0.0, 0.0, self.info.duration)
        original = self.info
        try:
            self.info = probe(str(clean))
            self._run_copy_from(ffmpeg, tmp)
        finally:
            self.info = original

    def _run_copy_from(self, ffmpeg: str, tmp: Path) -> None:
        src = self.info.path
        container = self.s.container
        sub_idx, sub_codec = _subtitle_streams(self.info, container)
        if not self.s.keep_subtitles:
            sub_idx = []
        out_extra = ["-movflags", "+faststart"] if container in ("mp4", "mov") else []
        sub_args = ["-c:s", sub_codec] if (sub_idx and sub_codec) else []

        n = len(self.ranges)
        whole = n == 1 and self.ranges[0][0] <= 0.001 and self.ranges[0][1] >= self.info.duration - 0.001
        if whole:
            self._ffmpeg([ffmpeg, *GENPTS, "-i", src, *self._map_args(sub_idx), "-c", "copy", *sub_args,
                          "-map_metadata", "0", "-map_chapters", "-1", *out_extra, self.s.output],
                         "Copiando fluxos", 0.0, 0.95, self.total)
            return

        kfs: list[float] = []
        if self.info.main_video:
            self.progress.emit(0.0, "Localizando quadros-chave...")
            kfs = [k - self.info.start_time for k in list_keyframes(src, self.info.main_video.index)]
            snapped = snap_to_keyframes(self.ranges, kfs)
            extra = sum(b - a for a, b in snapped) - self.total
            if extra > 0.01:
                self.log.emit(f"Cópia direta: início dos trechos ajustado aos keyframes (+{extra:.2f}s no total).")
            self.ranges = snapped
            self.total = sum(b - a for a, b in snapped)
            self.keyframe_extra = extra

        parts = []
        done = 0.0
        for i, (a, b) in enumerate(self.ranges):
            part = tmp / f"part{i:04d}.mkv"
            # Segmentos intermediários em MKV (aceita qualquer codec).
            # O ffmpeg recua ~0,13s na busca de arquivos com B-frames; buscando um pouco
            # depois do keyframe ele cai exatamente nele (e a duração compensa o deslocamento).
            off = 0.0005
            nxt = next((k for k in kfs if k > a + 0.002), None) if kfs else None
            if (nxt is None or nxt - a > 0.2) and b - a > 0.2:
                off = 0.17
            self._ffmpeg([ffmpeg, *GENPTS, "-ss", f"{a + off:.6f}", "-i", src, "-t", f"{b - a - off:.6f}",
                          *self._map_args([s.index for s in self.info.subtitles] if sub_idx else []),
                          "-c", "copy", "-avoid_negative_ts", "make_zero",
                          "-map_metadata", "0", "-map_chapters", "-1", str(part)],
                         f"Cortando trecho {i + 1}/{n}", 0.9 * done / self.total,
                         0.9 * (b - a) / self.total, b - a)
            parts.append(part)
            done += b - a

        lst = tmp / "list.txt"
        lst.write_text("".join(_concat_line(str(p), b - a) for p, (a, b) in zip(parts, self.ranges)),
                       encoding="utf-8")
        # Na junção, escolhe só as legendas compatíveis com o container final.
        final_map = ["-map", "0:v?", "-map", "0:a?"]
        if sub_idx:
            order = [s.index for s in self.info.subtitles]
            for i in sub_idx:
                final_map += ["-map", f"0:s:{order.index(i)}"]
        self._ffmpeg([ffmpeg, "-f", "concat", "-safe", "0", "-i", str(lst), *final_map,
                      "-c", "copy", *sub_args, *out_extra, self.s.output],
                     "Juntando trechos", 0.9, 0.08, self.total)

    # ------------------------------------------------------------------ recodificar
    def _run_encode(self, ffmpeg: str, tmp: Path) -> None:
        src = self.info.path
        container = self.s.container
        has_v = bool(self.info.video)
        n_a = len(self.info.audio)
        n = len(self.ranges)
        sub_idx, sub_codec = _subtitle_streams(self.info, container)
        want_subs = self.s.keep_subtitles and bool(sub_idx)

        inputs: list[str] = []
        for a, b in self.ranges:
            inputs += ["-ss", f"{a:.6f}", "-t", f"{b - a:.6f}", "-i", src]

        v = self.info.main_video
        chains = []
        concat_in = ""
        for i in range(n):
            if has_v:
                concat_in += f"[{i}:{v.index}]"
            for a in self.info.audio:
                concat_in += f"[{i}:{a.index}]"
        outs = ("[cv]" if has_v else "") + "".join(f"[ca{k}]" for k in range(n_a))
        chains.append(f"{concat_in}concat=n={n}:v={1 if has_v else 0}:a={n_a}{outs}")
        vlabel = "[cv]"
        if has_v and self.s.height and v and self.s.height < v.height:
            chains.append(f"[cv]scale=-2:{self.s.height}:flags=lanczos[sv]")
            vlabel = "[sv]"
        maps = (["-map", vlabel] if has_v else []) + sum((["-map", f"[ca{k}]"] for k in range(n_a)), [])

        venc = video_encoder_args(self.info, self.s) if has_v else []
        if has_v and self._needs_clean_copy() and v.rate and v.fps > 0:
            # Formatos antigos (VOB, TS, AVI...) têm taxa fixa: mantém exatamente a original,
            # preenchendo eventuais quadros descartados no início de cada trecho.
            venc += ["-fps_mode", "cfr", "-r", v.rate]
        aenc = audio_encoder_args(self.info, self.s)
        out_extra = ["-movflags", "+faststart"] if container in ("mp4", "mov") else []
        target = str(tmp / f"video.{container}") if want_subs else self.s.output

        self._ffmpeg([ffmpeg, *inputs, "-filter_complex", ";".join(chains), *maps, *venc, *aenc,
                      "-map_metadata", "0", "-map_chapters", "-1", *out_extra, target],
                     "Codificando", 0.0, 0.93 if want_subs else 0.97, self.total)

        if not want_subs:
            return
        # Legendas: corta cada trecho por cópia e junta, mantendo a sincronia.
        parts = []
        try:
            for i, (a, b) in enumerate(self.ranges):
                part = tmp / f"sub{i:04d}.mkv"
                self._ffmpeg([ffmpeg, *GENPTS, "-ss", f"{a:.6f}", "-i", src, "-t", f"{b - a:.6f}",
                              *sum((["-map", f"0:{j}"] for j in sub_idx), []),
                              "-c", "copy", str(part)],
                             f"Legendas {i + 1}/{n}", 0.93, 0.0, 0)
                parts.append(part)
            lst = tmp / "subs.txt"
            lst.write_text("".join(_concat_line(str(p), b - a) for p, (a, b) in zip(parts, self.ranges)),
                       encoding="utf-8")
            subs = tmp / "subs.mkv"
            self._ffmpeg([ffmpeg, "-f", "concat", "-safe", "0", "-i", str(lst), "-map", "0",
                          "-c", "copy", str(subs)], "Juntando legendas", 0.95, 0.0, 0)
            self._ffmpeg([ffmpeg, "-i", target, "-i", str(subs), "-map", "0", "-map", "1",
                          "-c", "copy", *(["-c:s", sub_codec] if sub_codec else []),
                          "-map_metadata", "0", *out_extra, self.s.output],
                         "Finalizando", 0.97, 0.02, self.total)
        except RuntimeError as e:
            if self._cancel.is_set():
                raise
            self.log.emit(f"Aviso: não foi possível manter as legendas ({e}). Salvando sem elas.")
            shutil.move(target, self.s.output)

    # ------------------------------------------------------------------- verificação
    def _verify(self) -> list[CheckResult]:
        checks: list[CheckResult] = []
        try:
            out = probe(self.s.output)
        except Exception as e:  # noqa: BLE001
            return [CheckResult("Arquivo legível", False, str(e))]
        checks.append(CheckResult("Arquivo legível", True, out.format_name))

        tol = 0.25 + 0.08 * len(self.ranges)
        diff = out.duration - self.total
        checks.append(CheckResult(
            "Duração", abs(diff) <= tol,
            f"{fmt_time(out.duration)} (esperado {fmt_time(self.total)}, diferença {diff:+.3f}s)"
            + (f"  – inclui {self.keyframe_extra:.2f}s antes dos cortes (alinhamento a keyframes)"
               if self.keyframe_extra > 0.01 else ""),
        ))
        sv, ov = self.info.main_video, out.main_video
        if sv:
            if not ov:
                checks.append(CheckResult("Vídeo", False, "faixa de vídeo ausente"))
            else:
                exp_h = self.s.height if (self.s.mode == "encode" and self.s.height and self.s.height < sv.height) else sv.height
                exp_w = sv.width if exp_h == sv.height else None
                ok_res = ov.height == exp_h and (exp_w is None or ov.width == exp_w)
                checks.append(CheckResult("Resolução", ok_res, f"{ov.width}x{ov.height} (original {sv.width}x{sv.height})"))
                checks.append(CheckResult("Profundidade de cor", ov.bit_depth >= sv.bit_depth,
                                          f"{ov.bit_depth}-bit {ov.pix_fmt} (original {sv.bit_depth}-bit {sv.pix_fmt})"))
                if sv.fps and ov.fps:
                    checks.append(CheckResult("Taxa de quadros", abs(ov.fps - sv.fps) < 0.05 * sv.fps + 0.01,
                                              f"{ov.fps:.3f} fps (original {sv.fps:.3f})"))
                if sv.is_hdr:
                    checks.append(CheckResult("HDR", ov.is_hdr, f"transferência {ov.color_trc} (original {sv.color_trc})"))
                if self.s.mode == "copy":
                    checks.append(CheckResult("Codec de vídeo", ov.codec == sv.codec,
                                              f"{ov.codec} (original {sv.codec}) – sem recodificação"))
        checks.append(CheckResult("Faixas de áudio", len(out.audio) == len(self.info.audio),
                                  f"{len(out.audio)} (original {len(self.info.audio)})"))
        for k, (sa, oa) in enumerate(zip(self.info.audio, out.audio)):
            ok = oa.channels == sa.channels and (oa.sample_rate == sa.sample_rate or oa.codec == "opus")
            br = f", {oa.bitrate // 1000} kbps" if oa.bitrate else ""
            sbr = f", {sa.bitrate // 1000} kbps" if sa.bitrate else ""
            checks.append(CheckResult(
                f"Áudio {k + 1}", ok,
                f"{oa.codec} {oa.sample_rate} Hz {oa.channels}ch{br} (original {sa.codec} {sa.sample_rate} Hz {sa.channels}ch{sbr})",
            ))
        if self.s.keep_subtitles and self.info.subtitles:
            exp, _ = _subtitle_streams(self.info, self.s.container)
            ok = len(out.subtitles) == len(exp)
            note = ""
            if len(exp) < len(self.info.subtitles):
                note = " – legendas em imagem (PGS/VobSub) só cabem em MKV"
            checks.append(CheckResult("Legendas", ok, f"{len(out.subtitles)} de {len(self.info.subtitles)}{note}"))
        return checks


class _Cancelled(Exception):
    pass
