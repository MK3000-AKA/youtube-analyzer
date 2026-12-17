#!/usr/bin/env python3
"""Download with yt-dlp, then create time-coded subtitles with faster-whisper.

No API key, browser profile, cookie file or private configuration is loaded.
Whisper downloads its selected model on first use unless already cached.
"""
from __future__ import annotations

import argparse
import importlib.metadata
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse


WORKSPACE = Path.cwd()
PRIVATE_PYTHON = Path.home() / "Documents/Codex/.private/youtube-analyzer-venv/bin/python"


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def redact(value: object) -> str:
    text = str(value)
    text = re.sub(r"https?://[^\s<>\"']+", "[redacted-url]", text)
    text = re.sub(r"(?i)\b(cookie|authorization|api[_-]?key|access[_-]?token|signature|lsig)\s*[:=]\s*[^\s,;]+", r"\1=[redacted]", text)
    return text[-2400:]


def event(stage: str, message: str, **fields: object) -> None:
    print(json.dumps({"time": now(), "stage": stage, "message": message, **fields}, ensure_ascii=False), flush=True)


def save_json(path: Path, value: dict) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def package_version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def canonical_source(value: str | None) -> tuple[str | None, str | None]:
    if not value:
        return None, None
    candidate = value.strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", candidate):
        vid = candidate
    else:
        parsed = urlparse(candidate)
        host = (parsed.hostname or "").lower()
        parts = parsed.path.strip("/").split("/")
        if host == "youtu.be":
            vid = parts[0]
        elif host in {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}:
            vid = parse_qs(parsed.query).get("v", [""])[0]
            if not vid and len(parts) >= 2 and parts[0] in {"shorts", "embed", "live"}:
                vid = parts[1]
        else:
            raise ValueError("Provide a YouTube URL, an 11-character video ID, or only --audio-file.")
        if not re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
            raise ValueError("Could not identify an 11-character YouTube video ID.")
    return vid, f"https://www.youtube.com/watch?v={vid}"


def run_command(command: list[str], timeout: float) -> subprocess.CompletedProcess:
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"{Path(command[0]).name} exceeded {timeout:g}s timeout") from exc
    if result.returncode:
        raise RuntimeError(f"{Path(command[0]).name} exited {result.returncode}: {redact(result.stderr)}")
    return result


def probe_audio(path: Path, ffprobe: str) -> float:
    result = run_command([
        ffprobe, "-v", "error", "-select_streams", "a:0", "-show_entries",
        "format=duration:stream=index,codec_type", "-of", "json", str(path),
    ], 30)
    info = json.loads(result.stdout)
    if not info.get("streams"):
        raise ValueError("Input has no audio stream.")
    duration = float(info.get("format", {}).get("duration", 0))
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("ffprobe could not verify a positive audio duration.")
    return duration


def find_node() -> str | None:
    candidates = [shutil.which("node"), "/Applications/ChatGPT.app/Contents/Resources/node"]
    return next((str(x) for x in candidates if x and Path(x).is_file() and os.access(x, os.X_OK)), None)


def download_audio(source: str, out: Path, node: str | None, timeout: float) -> tuple[Path, str]:
    # yt-dlp performs all media selection/download work. Config is ignored so
    # private cookie paths, browser profiles and credentials are never inherited.
    command = [
        sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-playlist",
        "--no-progress", "--no-simulate", "--retries", "2", "--fragment-retries", "2",
        "--extractor-retries", "2", "--socket-timeout", "20",
        "-f", "bestaudio[ext=m4a]/bestaudio", "-o", str(out / "audio.%(ext)s"),
        "--print", "after_move:filepath",
    ]
    if node:
        command.extend(["--js-runtimes", f"node:{node}"])
    command.append(source)
    result = run_command(command, timeout)
    # A path is printed only after yt-dlp has completed the media download.
    for line in reversed(result.stdout.splitlines()):
        candidate = Path(line.strip())
        if candidate.is_file() and candidate.parent.resolve() == out:
            return candidate.resolve(), redact(result.stderr)
    raise RuntimeError("yt-dlp finished without a verified downloaded audio path.")


def timestamp(seconds: float, separator: str = ",") -> str:
    millis = max(0, round(seconds * 1000))
    hours, millis = divmod(millis, 3_600_000)
    minutes, millis = divmod(millis, 60_000)
    secs, millis = divmod(millis, 1000)
    return f"{hours:02}:{minutes:02}:{secs:02}{separator}{millis:03}"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("video", nargs="?", help="YouTube URL/ID; optional with --audio-file")
    parser.add_argument("--output-dir", required=True, type=Path, help="Directory for diagnostic and subtitle files")
    parser.add_argument("--audio-file", type=Path, help="Use an existing local audio/video file without downloading")
    parser.add_argument("--model", default="base", help="Whisper model name or local model directory (default: base)")
    parser.add_argument("--model-dir", type=Path, default=Path(os.environ.get("YOUTUBE_MODEL_DIR", str(WORKSPACE / ".cache/youtube-models"))), help="Model download/cache directory")
    parser.add_argument("--language", default="auto", help="Language code such as zh or en; auto detects (default: auto)")
    parser.add_argument("--cpu-threads", type=int, default=4)
    parser.add_argument("--clip-seconds", type=float, help="Transcribe only the first N seconds; marked as a sample")
    parser.add_argument("--download-timeout", type=float, default=1800, help="Total download timeout in seconds (default: 1800)")
    args = parser.parse_args()
    if not args.video and not args.audio_file:
        parser.error("provide a YouTube URL/ID or --audio-file")
    for name in ("cpu_threads", "download_timeout", "clip_seconds"):
        value = getattr(args, name)
        if value is not None and (not math.isfinite(value) or value <= 0):
            parser.error(f"--{name.replace('_', '-')} must be positive")
    return args


def main() -> int:
    args = parse_args()
    out = args.output_dir.expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    diagnostic_path = out / "diagnostics.json"
    diagnostic: dict = {
        "status": "running", "started_at": now(), "stages": {}, "source": None,
        "scope": "sample" if args.clip_seconds else "full_audio",
        "full_audio_completed": False, "transcript_files": [],
        "configuration": {"model": args.model, "model_dir": str(args.model_dir.expanduser().resolve()),
                          "language": args.language, "cpu_threads": args.cpu_threads,
                          "clip_seconds": args.clip_seconds, "device": "cpu", "compute_type": "int8", "vad_filter": True},
        "confidence_note": "avg_logprob and no_speech_prob are model diagnostics, not calibrated transcript accuracy.",
    }
    stage = "preflight"
    started = time.monotonic()

    def begin(name: str) -> None:
        nonlocal stage
        stage = name
        diagnostic["stages"][name] = {"status": "running", "started_at": now()}
        save_json(diagnostic_path, diagnostic)
        event(name, "started")

    def finish(**fields: object) -> None:
        diagnostic["stages"][stage].update(status="completed", completed_at=now(), **fields)
        save_json(diagnostic_path, diagnostic)

    try:
        begin("preflight")
        vid, source = canonical_source(args.video)
        diagnostic.update(video_id=vid, source=source)
        versions = {name: package_version(name) for name in ("yt-dlp", "yt-dlp-ejs", "faster-whisper", "ctranslate2", "av")}
        diagnostic["environment"] = {"python": sys.version.split()[0], "executable": sys.executable, "packages": versions}
        ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
        node = find_node()
        diagnostic["environment"].update(ffmpeg=ffmpeg, ffprobe=ffprobe, node=node)
        if node:
            diagnostic["environment"]["node_version"] = run_command([node, "--version"], 10).stdout.strip()
        diagnostic["warnings"] = []
        if not versions["yt-dlp-ejs"]:
            diagnostic["warnings"].append("Optional yt-dlp-ejs package is absent; some YouTube challenges may be unsupported. This alone is not a download failure.")
        if not node:
            diagnostic["warnings"].append("Node runtime not found; some YouTube downloads may require a JS runtime.")
        if not ffmpeg or not ffprobe:
            raise RuntimeError("ffmpeg and ffprobe must be available on PATH.")
        if not versions["faster-whisper"] or not versions["ctranslate2"]:
            raise RuntimeError(f"Missing local transcription dependency; use the installed interpreter at {PRIVATE_PYTHON}")
        if not args.audio_file and not versions["yt-dlp"]:
            raise RuntimeError("yt-dlp is not installed in this Python environment.")
        finish()

        begin("audio")
        if args.audio_file:
            audio = args.audio_file.expanduser().resolve()
            if not audio.is_file():
                raise ValueError("The local audio file does not exist.")
            diagnostic["audio_origin"] = "local_file"
        else:
            audio, warning_tail = download_audio(source, out, node, args.download_timeout)
            diagnostic["audio_origin"] = "yt_dlp"
            diagnostic["download_warning_tail"] = warning_tail
        duration = probe_audio(audio, ffprobe)
        diagnostic.update(audio_file=str(audio), source_duration_seconds=duration)
        finish(duration_seconds=duration)

        transcribe_path = audio
        effective_duration = duration
        if args.clip_seconds:
            begin("clip")
            transcribe_path = out / "sample.wav"
            if audio == transcribe_path:
                raise ValueError("--audio-file cannot be this output directory's sample.wav when creating a clip.")
            run_command([ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", str(audio),
                         "-t", str(args.clip_seconds), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(transcribe_path)],
                        max(60, min(duration, args.clip_seconds) * 2))
            effective_duration = probe_audio(transcribe_path, ffprobe)
            finish(duration_seconds=effective_duration, file=str(transcribe_path))
        diagnostic["requested_audio_duration_seconds"] = effective_duration

        begin("decode")
        # Supplying an ndarray bypasses faster-whisper's PyAV decoder, whose
        # av.open signature differs between some installed package versions.
        # FFmpeg writes straight to disk; memmap avoids a second full-sized
        # Python bytes buffer for long recordings (about 460 MiB per 2 hours).
        import numpy as np
        pcm_path = out / "decoded_audio.f32"
        run_command([ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                     "-i", str(transcribe_path), "-vn", "-ac", "1", "-ar", "16000",
                     "-c:a", "pcm_f32le", "-f", "f32le", str(pcm_path)],
                    max(120, effective_duration * 2))
        pcm_bytes = pcm_path.stat().st_size
        if not pcm_bytes or pcm_bytes % 4:
            raise RuntimeError("FFmpeg produced an empty or misaligned float32 audio stream.")
        audio_samples = np.memmap(pcm_path, dtype="<f4", mode="r")
        decoded_duration = len(audio_samples) / 16000
        if abs(decoded_duration - effective_duration) > max(1.0, effective_duration * 0.001):
            raise RuntimeError("Decoded audio duration does not match the ffprobe duration.")
        diagnostic["decoder"] = {"implementation": "ffmpeg_numpy_memmap", "sample_rate": 16000,
                                 "channels": 1, "dtype": "float32", "samples": len(audio_samples),
                                 "bytes": pcm_bytes, "duration_seconds": decoded_duration,
                                 "pyav_decode_bypassed": True}
        finish(**diagnostic["decoder"])

        begin("model")
        # Import lazily so --help and source validation need no heavy dependencies.
        # Public models need no saved Hugging Face token.
        os.environ["HF_HUB_DISABLE_IMPLICIT_TOKEN"] = "1"
        from faster_whisper import WhisperModel
        from faster_whisper.utils import download_model
        model_dir = args.model_dir.expanduser().resolve()
        model_dir.mkdir(parents=True, exist_ok=True)
        local_model = Path(args.model).expanduser()
        model_path = str(local_model.resolve()) if local_model.is_dir() else download_model(
            args.model, cache_dir=str(model_dir), use_auth_token=False)
        model = WhisperModel(model_path, device="cpu", compute_type="int8", cpu_threads=args.cpu_threads,
                             local_files_only=True)
        finish()

        begin("transcription")
        segments, info = model.transcribe(audio_samples, language=None if args.language == "auto" else args.language,
                                          vad_filter=True, beam_size=5, condition_on_previous_text=False)
        diagnostic["detected_language"] = info.language
        diagnostic["language_probability"] = float(info.language_probability)
        diagnostic["duration_after_vad_seconds"] = float(info.duration_after_vad)
        partials = {ext: out / f"transcript.partial.{ext}" for ext in ("txt", "jsonl", "srt", "vtt")}
        diagnostic["transcript_files"] = [str(x) for x in partials.values()]
        save_json(diagnostic_path, diagnostic)
        count = 0
        last_audio_progress = 0.0
        last_wall_progress = time.monotonic()
        last_end = 0.0
        with partials["txt"].open("w", encoding="utf-8") as txt, partials["jsonl"].open("w", encoding="utf-8") as jsonl, \
                partials["srt"].open("w", encoding="utf-8") as srt, partials["vtt"].open("w", encoding="utf-8") as vtt:
            files = (txt, jsonl, srt, vtt)
            vtt.write("WEBVTT\n\n")
            vtt.flush()
            for segment in segments:
                content = segment.text.strip()
                if not content:
                    continue
                count += 1
                row = {"id": count, "start": round(float(segment.start), 3), "end": round(float(segment.end), 3),
                       "text": content, "avg_logprob": float(segment.avg_logprob),
                       "no_speech_prob": float(segment.no_speech_prob), "compression_ratio": float(segment.compression_ratio),
                       "temperature": float(segment.temperature)}
                txt.write(content + "\n")
                jsonl.write(json.dumps(row, ensure_ascii=False) + "\n")
                srt.write(f"{count}\n{timestamp(row['start'])} --> {timestamp(row['end'])}\n{content}\n\n")
                vtt.write(f"{count}\n{timestamp(row['start'], '.')} --> {timestamp(row['end'], '.')}\n{content}\n\n")
                for handle in files:
                    handle.flush()
                last_end = row["end"]
                if last_end - last_audio_progress >= 60 or time.monotonic() - last_wall_progress >= 60:
                    diagnostic["progress"] = {"segments": count, "audio_seconds": last_end, "elapsed_seconds": round(time.monotonic() - started, 1)}
                    save_json(diagnostic_path, diagnostic)
                    event("transcription", "progress", **diagnostic["progress"])
                    last_audio_progress, last_wall_progress = last_end, time.monotonic()
        if not count:
            raise RuntimeError("No speech segments were produced; partial files are retained for diagnosis.")
        for ext, partial in partials.items():
            partial.replace(out / f"transcript.{ext}")
        # Segments are fully consumed, so the temporary decoded buffer is no
        # longer needed. Keep it on failure for debugging, remove on success.
        del audio_samples
        pcm_path.unlink()
        diagnostic["decoder"]["temporary_pcm_removed"] = True
        diagnostic["transcript_files"] = [str(out / f"transcript.{ext}") for ext in partials]
        diagnostic["progress"] = {"segments": count, "audio_seconds": last_end, "elapsed_seconds": round(time.monotonic() - started, 1)}
        finish(segments=count, last_segment_end_seconds=last_end)
        diagnostic.update(status="completed", completed_at=now(), full_audio_completed=not bool(args.clip_seconds))
        save_json(diagnostic_path, diagnostic)
        event("completed", "sample completed" if args.clip_seconds else "full audio completed", segments=count,
              scope=diagnostic["scope"], full_audio_completed=diagnostic["full_audio_completed"], diagnostic_file=str(diagnostic_path))
        return 0
    except (Exception, KeyboardInterrupt) as exc:
        diagnostic["status"] = "interrupted" if isinstance(exc, KeyboardInterrupt) else "failed"
        diagnostic.update(failed_at=now(), failed_stage=stage, error=redact(exc) or type(exc).__name__, full_audio_completed=False)
        diagnostic["stages"].setdefault(stage, {}).update(status=diagnostic["status"], error=diagnostic["error"])
        save_json(diagnostic_path, diagnostic)
        event(stage, diagnostic["status"], error=diagnostic["error"], diagnostic_file=str(diagnostic_path))
        return 130 if isinstance(exc, KeyboardInterrupt) else 1


if __name__ == "__main__":
    raise SystemExit(main())
