"""Leitura das propriedades do arquivo com ffprobe."""
from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field

from .tools import NO_WINDOW, ffprobe_path

TEXT_SUB_CODECS = {"subrip", "srt", "ass", "ssa", "webvtt", "mov_text", "text", "microdvd", "sami"}
BITMAP_SUB_CODECS = {"hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub"}


@dataclass
class VideoStream:
    index: int
    codec: str
    width: int
    height: int
    pix_fmt: str
    fps: float
    bitrate: int  # bits/s (0 se desconhecido)
    color_primaries: str | None = None
    color_trc: str | None = None
    colorspace: str | None = None
    color_range: str | None = None
    rotation: int = 0
    rate: str = ""  # taxa de quadros como fração exata (ex.: 30000/1001)

    @property
    def bit_depth(self) -> int:
        p = self.pix_fmt or ""
        for depth in (16, 14, 12, 10):
            if str(depth) in p:
                return depth
        return 8

    @property
    def is_hdr(self) -> bool:
        return self.color_trc in ("smpte2084", "arib-std-b67")


@dataclass
class AudioStream:
    index: int
    codec: str
    sample_rate: int
    channels: int
    bitrate: int
    language: str = ""
    title: str = ""


@dataclass
class SubtitleStream:
    index: int
    codec: str
    language: str = ""
    title: str = ""

    @property
    def is_text(self) -> bool:
        return self.codec in TEXT_SUB_CODECS


@dataclass
class MediaInfo:
    path: str
    format_name: str
    duration: float
    bitrate: int
    size: int
    start_time: float = 0.0
    video: list[VideoStream] = field(default_factory=list)
    audio: list[AudioStream] = field(default_factory=list)
    subtitles: list[SubtitleStream] = field(default_factory=list)

    @property
    def main_video(self) -> VideoStream | None:
        return self.video[0] if self.video else None

    def summary(self) -> str:
        parts = []
        v = self.main_video
        if v:
            parts.append(
                f"{v.codec.upper()} {v.width}x{v.height} {v.fps:.3f} fps {v.bit_depth}-bit"
                + (" HDR" if v.is_hdr else "")
            )
        for a in self.audio[:1]:
            kbps = f" {a.bitrate // 1000} kbps" if a.bitrate else ""
            parts.append(f"{a.codec.upper()} {a.sample_rate} Hz {a.channels}ch{kbps}")
        if len(self.audio) > 1:
            parts.append(f"{len(self.audio)} faixas de áudio")
        if self.subtitles:
            parts.append(f"{len(self.subtitles)} legenda(s)")
        return "  |  ".join(parts)


def _int(v, default=0) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return default


def _fps(rate: str | None) -> float:
    if not rate or rate in ("0/0",):
        return 0.0
    try:
        if "/" in rate:
            n, d = rate.split("/")
            return float(n) / float(d) if float(d) else 0.0
        return float(rate)
    except (ValueError, ZeroDivisionError):
        return 0.0


def probe(path: str) -> MediaInfo:
    exe = ffprobe_path()
    if not exe:
        raise RuntimeError("ffprobe não encontrado. Rode 'python setup_deps.py'.")
    out = subprocess.run(
        [exe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
        capture_output=True, creationflags=NO_WINDOW,
    )
    if out.returncode != 0:
        raise RuntimeError(out.stderr.decode("utf-8", "replace").strip() or "ffprobe falhou")
    data = json.loads(out.stdout.decode("utf-8", "replace"))
    fmt = data.get("format", {})
    info = MediaInfo(
        path=path,
        format_name=fmt.get("format_name", ""),
        duration=float(fmt.get("duration") or 0.0),
        bitrate=_int(fmt.get("bit_rate")),
        size=_int(fmt.get("size")),
        start_time=float(fmt.get("start_time") or 0.0),
    )
    for s in data.get("streams", []):
        kind = s.get("codec_type")
        tags = {k.lower(): v for k, v in (s.get("tags") or {}).items()}
        disp = s.get("disposition") or {}
        if kind == "video":
            if disp.get("attached_pic"):
                continue  # capa de álbum, não é vídeo de verdade
            rotation = 0
            for sd in s.get("side_data_list", []) or []:
                if "rotation" in sd:
                    rotation = _int(sd["rotation"])
            info.video.append(VideoStream(
                index=s["index"], codec=s.get("codec_name", "?"),
                width=_int(s.get("width")), height=_int(s.get("height")),
                pix_fmt=s.get("pix_fmt", "yuv420p"),
                fps=_fps(s.get("avg_frame_rate")) or _fps(s.get("r_frame_rate")),
                bitrate=_int(s.get("bit_rate") or tags.get("bps")),
                color_primaries=s.get("color_primaries"),
                color_trc=s.get("color_transfer"),
                colorspace=s.get("color_space"),
                color_range=s.get("color_range"),
                rotation=rotation,
                rate=(s.get("r_frame_rate") if _fps(s.get("r_frame_rate")) and abs(_fps(s.get("r_frame_rate")) - (_fps(s.get("avg_frame_rate")) or 0)) < 0.01 else s.get("avg_frame_rate")) or "",
            ))
        elif kind == "audio":
            info.audio.append(AudioStream(
                index=s["index"], codec=s.get("codec_name", "?"),
                sample_rate=_int(s.get("sample_rate"), 48000),
                channels=_int(s.get("channels"), 2),
                bitrate=_int(s.get("bit_rate") or tags.get("bps")),
                language=tags.get("language", ""), title=tags.get("title", ""),
            ))
        elif kind == "subtitle":
            info.subtitles.append(SubtitleStream(
                index=s["index"], codec=s.get("codec_name", "?"),
                language=tags.get("language", ""), title=tags.get("title", ""),
            ))
    if not info.duration:
        info.duration = max(
            (float(s.get("duration") or 0) for s in data.get("streams", [])), default=0.0
        )
    return info
