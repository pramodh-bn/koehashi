"""Checks a video file on this computer before anything is sent.

MP4 files are used as they are. Other known types are converted to MP4 with
ffmpeg, if it is installed. Types are recognized by content, not by file name.
"""

import hashlib
import shutil
import subprocess
import tempfile
from pathlib import Path

MAX_SECONDS = 60
MAX_BYTES = 100 << 20
CONVERT_SECONDS = 180


class ClipProblem(Exception):
    """Why the file cannot be used, in words for the person running this."""


def load(path):
    """(what is known about the clip, the MP4 to send)"""
    path = Path(path)
    try:
        if not path.exists():
            raise ClipProblem("There is no file at %s." % path)
        if not path.is_file():
            raise ClipProblem("%s is not a file." % path)
        size = path.stat().st_size
        if size == 0:
            raise ClipProblem("The file is empty.")
        if size > MAX_BYTES:
            raise ClipProblem("The file has %.0f MB. The limit is %d MB." % (size / (1 << 20), MAX_BYTES >> 20))
        data = path.read_bytes()
    except OSError as err:
        raise ClipProblem("The file could not be read (%s)." % type(err).__name__) from None
    info = {"name": path.name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(), "type": kind(data)}
    if info["type"] is None:
        raise ClipProblem("This is not a video type that can be used. Use MP4, MOV, 3GP, WebM, MKV or AVI.")
    reason = None if info["type"] == "mp4" else "%s is not MP4" % info["type"]
    if not reason:
        seconds, tracks = inspect(data)
        if seconds is None:
            reason = "the file does not say how long it is"
    if reason:
        data = convert(path, info["type"], reason)
        seconds, tracks = inspect(data)
    if not seconds:
        raise ClipProblem("The length of the video could not be found.")
    if seconds > MAX_SECONDS:
        raise ClipProblem("The clip is longer than %d seconds, which is the limit." % MAX_SECONDS)
    info.update(seconds=round(seconds, 3), converted=bool(reason), converted_because=reason, sent_bytes=len(data),
                sent_sha256=hashlib.sha256(data).hexdigest(), sent_tracks=tracks)
    return info, data


def kind(data):
    if data[4:8] == b"ftyp":
        return "mov" if data[8:12] == b"qt  " else "3gp" if data[8:10] == b"3g" else "mp4"
    if data[4:8] in (b"moov", b"mdat", b"wide", b"free", b"skip", b"pnot"):
        return "mov"  # older QuickTime files have no type at the start
    if data[:4] == b"\x1a\x45\xdf\xa3":
        return "webm" if b"webm" in data[:64] else "mkv"
    if data[:4] == b"RIFF" and data[8:12] == b"AVI ":
        return "avi"
    return None


def boxes(data, at, end):
    """An MP4 file is a list of boxes: length, name, content."""
    while at < end:
        size, name, head = int.from_bytes(data[at:at + 4], "big"), data[at + 4:at + 8], 8
        if size == 1:
            size, head = int.from_bytes(data[at + 8:at + 16], "big"), 16
        elif size == 0:
            size = end - at
        if size < head or at + size > end:
            raise ClipProblem("The video file is damaged or incomplete.")
        yield name, at + head, at + size
        at += size


def inspect(data):
    """(seconds or None if the file does not say, kinds of track in it)"""
    parts = {name: (start, end) for name, start, end in boxes(data, 0, len(data))}
    if b"moov" not in parts or b"mdat" not in parts:
        raise ClipProblem("The file has no video in it, or is incomplete.")
    seconds, tracks = None, set()
    for name, start, end in boxes(data, *parts[b"moov"]):
        if name == b"mvhd":
            wide = data[start:start + 1] == b"\x01"  # 64-bit times
            scale_at = start + (20 if wide else 12)
            scale = int.from_bytes(data[scale_at:scale_at + 4], "big")
            length = int.from_bytes(data[scale_at + 4:scale_at + (12 if wide else 8)], "big")
            unknown = length in (0, 0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF)
            seconds = None if unknown or not scale else length / scale
        elif name == b"trak":
            for inner, media, media_end in boxes(data, start, end):
                if inner == b"mdia":
                    tracks |= {data[s + 8:s + 12] for n, s, _e in boxes(data, media, media_end) if n == b"hdlr"}
    if b"vide" not in tracks:
        raise ClipProblem("The file has no video in it.")
    names = {b"vide": "video", b"soun": "sound", b"text": "text", b"sbtl": "text", b"subt": "text", b"clcp": "text"}
    return seconds, sorted({names.get(track, "other data") for track in tracks})


def convert(path, type_, reason):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise ClipProblem("The clip must be converted to MP4 first (%s), and ffmpeg is not installed. "
                          "Install ffmpeg, or save the clip as MP4." % reason)
    source = {"mp4": "mov", "mov": "mov", "3gp": "mov", "webm": "matroska", "mkv": "matroska", "avi": "avi"}[type_]
    with tempfile.TemporaryDirectory(prefix="koehashi-clip-") as folder:
        out = Path(folder) / "clip.mp4"
        try:
            # Picture only: no sound, subtitles, title or other text goes along.
            # Two seconds more than the limit, so that a longer clip is noticed.
            done = subprocess.run(
                [ffmpeg, "-nostdin", "-v", "error", "-protocol_whitelist", "file", "-f", source,
                 "-i", "file:" + str(path.resolve()), "-map", "0:v:0", "-map_metadata", "-1", "-map_chapters", "-1",
                 "-t", str(MAX_SECONDS + 2), "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-c:v", "libx264",
                 "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=CONVERT_SECONDS)
            data = out.read_bytes() if done.returncode == 0 else b""
        except (OSError, subprocess.TimeoutExpired):
            data = b""
    if not data:
        raise ClipProblem("ffmpeg could not convert the clip to MP4. The file may be damaged.")
    if len(data) > MAX_BYTES:
        raise ClipProblem("The converted clip is larger than %d MB, which is the limit." % (MAX_BYTES >> 20))
    return data
