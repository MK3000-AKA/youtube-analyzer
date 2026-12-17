#!/usr/bin/env python3
from __future__ import annotations

import argparse
import html
import json
import os
import re
import math
import shutil
import subprocess
import sys
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPT_DIR.parent
TEMPLATE_PATH = SKILL_DIR / "template.html"
DEFAULT_SECRETS_CANDIDATES = [
    Path.home() / "Documents" / "Codex" / ".private" / "tool-apis.env",
    Path.home() / ".config" / "youtube-analyzer" / "env",
    Path.home() / ".youtube-analyzer.env",
]


def first_existing(paths: list[Path]) -> Optional[Path]:
    return next((path for path in paths if path.is_file()), None)


def load_local_secrets() -> None:
    """Load missing credentials from the private local config without overriding the process."""
    configured = os.environ.get("CODEX_TOOL_APIS_FILE")
    path = Path(configured).expanduser() if configured else first_existing(DEFAULT_SECRETS_CANDIDATES)
    if not path or not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if key and value:
            os.environ.setdefault(key, value)


def video_id(value: str) -> str:
    value = value.strip()
    patterns = [
        r"[?&]v=([A-Za-z0-9_-]{6,})",
        r"youtu\.be/([A-Za-z0-9_-]{6,})",
        r"youtube\.com/embed/([A-Za-z0-9_-]{6,})",
        r"^([A-Za-z0-9_-]{6,})$",
    ]
    for pat in patterns:
        m = re.search(pat, value)
        if m:
            return m.group(1)
    raise SystemExit(f"Could not parse YouTube video ID from: {value}")


def api_key() -> str:
    return os.environ.get("YOUTUBE_API_KEY") or os.environ.get("GOOGLE_YOUTUBE_API_KEY") or ""


def get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_video(vid: str, key: str) -> dict:
    url = (
        "https://www.googleapis.com/youtube/v3/videos"
        f"?part=snippet,statistics,contentDetails&id={vid}&key={key}"
    )
    data = get_json(url)
    if not data.get("items"):
        raise RuntimeError("YouTube Data API returned no video items; availability was not established.")
    return data


def fetch_comments(vid: str, key: str) -> dict:
    url = (
        "https://www.googleapis.com/youtube/v3/commentThreads"
        f"?part=snippet,replies&videoId={vid}&maxResults=100&order=relevance&key={key}"
    )
    return get_json(url)


def parse_duration(iso: str) -> str:
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    if not m:
        return iso or "未知"
    h, minutes, seconds = m.groups()
    parts = []
    if h:
        parts.append(f"{int(h)}小时")
    if minutes:
        parts.append(f"{int(minutes)}分")
    if seconds:
        parts.append(f"{int(seconds)}秒")
    return "".join(parts) or "未知"


def clean_comment(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def extract_comments(data: dict) -> list[dict]:
    out = []
    for item in data.get("items", []):
        snippet = item.get("snippet", {}).get("topLevelComment", {}).get("snippet", {})
        out.append({
            "author": snippet.get("authorDisplayName", ""),
            "text": clean_comment(snippet.get("textDisplay", "")),
            "likes": int(snippet.get("likeCount", 0) or 0),
            "replies": int(item.get("snippet", {}).get("totalReplyCount", 0) or 0),
            "publishedAt": snippet.get("publishedAt", ""),
        })
    return sorted(out, key=lambda x: x["likes"], reverse=True)


def save_json(path: Path, value: dict | list) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def redact(value: object) -> str:
    text = str(value)
    for name in ("YOUTUBE_API_KEY", "GOOGLE_YOUTUBE_API_KEY"):
        secret = os.environ.get(name)
        if secret:
            text = text.replace(secret, "[redacted]")
    text = re.sub(r"https?://[^\s<>\"']+", "[redacted-url]", text)
    text = re.sub(r"(?i)\b(cookie|authorization|api[_-]?key|access[_-]?token|signature|lsig)\s*[:=]\s*[^\s,;]+",
                  r"\1=[redacted]", text)
    return text[-2400:]


def find_node() -> Optional[str]:
    candidates = [shutil.which("node"), "/Applications/ChatGPT.app/Contents/Resources/node"]
    return next((str(p) for p in candidates if p and Path(p).is_file() and os.access(p, os.X_OK)), None)


def download_subtitles(vid: str, work_dir: Path) -> dict:
    """Use only this invocation's nonempty subtitle cues; always save diagnostics."""
    run_dir = work_dir / "subtitle_runs" / uuid.uuid4().hex
    run_dir.mkdir(parents=True, exist_ok=True)
    configured = os.environ.get("YOUTUBE_COOKIE_FILE")
    cookie = Path(configured).expanduser() if configured else None
    node = find_node()
    diagnostics = {"status": "running", "cookie_requested": bool(configured),
                   "cookie_used": bool(cookie and cookie.is_file()), "node_available": bool(node),
                   "run_dir": str(run_dir), "timeout_seconds": 120, "languages": []}
    cmd = [sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-playlist", "--no-progress",
           "--retries", "2", "--fragment-retries", "2", "--extractor-retries", "2", "--socket-timeout", "20",
           "--write-subs", "--write-auto-subs", "--skip-download", "--sub-format", "vtt",
           "--sub-langs", "en,en-US,en-GB,zh-CN,zh-Hans,zh-Hant,zh-TW,zh-HK", "-o", str(run_dir / f"{vid}.%(ext)s")]
    if node:
        cmd.extend(["--js-runtimes", f"node:{node}"])
    if cookie and cookie.is_file():
        cmd.extend(["--cookies", str(cookie)])
    elif configured:
        diagnostics["cookie_warning"] = "Explicit cookie export is not a readable file; continuing without cookies."
    cmd.append(f"https://www.youtube.com/watch?v={vid}")
    results = {}
    try:
        result = subprocess.run(cmd, cwd=Path.cwd(), capture_output=True, text=True, timeout=120)
        diagnostics.update(returncode=result.returncode, stderr_tail=redact(result.stderr))
        diagnostics["status"] = "completed" if result.returncode == 0 else "failed"
    except subprocess.TimeoutExpired as exc:
        diagnostics.update(status="timeout", error="yt-dlp subtitle collection exceeded the 120s total timeout",
                           stderr_tail=redact(exc.stderr or ""))
    except Exception as exc:
        diagnostics.update(status="failed", error=redact(exc))
    finally:
        try:
            for path in run_dir.glob(f"{vid}*.vtt"):
                text = clean_vtt(path)
                if text:
                    lang = path.name.removeprefix(f"{vid}.").removesuffix(".vtt")
                    results[lang] = text
            diagnostics["languages"] = list(results)
            diagnostics["characters"] = {lang: len(text) for lang, text in results.items()}
            if results and diagnostics["status"] != "completed":
                diagnostics["status"] = "completed_with_errors"
            elif not results and diagnostics["status"] == "completed":
                diagnostics["status"] = "empty"
        except Exception as exc:
            diagnostics.update(status="failed", error=redact(exc))
            results = {}
        save_json(work_dir / "subtitle_collection.json", diagnostics)
    return results


def transcribe_audio(vid: Optional[str], work_dir: Path, *, audio_file: Optional[Path] = None,
                     clip_seconds: Optional[float] = None, timeout: float = 14400) -> dict:
    """Delegate to the isolated FFmpeg/NumPy helper, accepting only verified new output.

    Older successful artifacts stay on disk for reference, but are never returned
    when this invocation fails. Every helper attempt gets a fresh output directory.
    """
    run_dir = work_dir / "audio_runs" / uuid.uuid4().hex
    run_dir.mkdir(parents=True, exist_ok=True)
    diagnostics = {"status": "running", "helper_run_dir": str(run_dir),
                   "scope": "sample" if clip_seconds else "full_audio", "full_audio_completed": False,
                   "accepted_current_run": False, "legacy_transcript_current": False}
    command = [sys.executable, str(SCRIPT_DIR / "extract_audio.py"), "--output-dir", str(run_dir),
               "--model", os.environ.get("YOUTUBE_WHISPER_MODEL", "base")]
    if vid:
        command.append(vid)
    if audio_file:
        command.extend(["--audio-file", str(audio_file)])
    if clip_seconds is not None:
        command.extend(["--clip-seconds", str(clip_seconds)])
    if os.environ.get("YOUTUBE_MODEL_DIR"):
        command.extend(["--model-dir", os.environ["YOUTUBE_MODEL_DIR"]])
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
        diagnostics.update(returncode=result.returncode, stdout_tail=redact(result.stdout),
                           stderr_tail=redact(result.stderr))
        helper_file = run_dir / "diagnostics.json"
        helper = json.loads(helper_file.read_text(encoding="utf-8")) if helper_file.is_file() else {}
        diagnostics["helper_diagnostics"] = helper
        expected_scope = "sample" if clip_seconds is not None else "full_audio"
        expected_full = clip_seconds is None
        if (result.returncode != 0 or helper.get("status") != "completed"
                or helper.get("scope") != expected_scope
                or helper.get("full_audio_completed") is not expected_full):
            raise RuntimeError("Audio helper did not report completed status with the requested audio scope.")
        transcript_files = [run_dir / f"transcript.{ext}" for ext in ("txt", "jsonl", "srt", "vtt")]
        if any(not p.is_file() or p.stat().st_size == 0 for p in transcript_files):
            raise RuntimeError("Audio helper did not produce all four nonempty transcript formats.")
        text = transcript_files[0].read_text(encoding="utf-8").strip()
        if not text:
            raise RuntimeError("Audio helper produced an empty transcript.")
        (work_dir / "transcript_audio.txt").write_text(text + "\n", encoding="utf-8")
        diagnostics.update(status="completed", scope=expected_scope, full_audio_completed=expected_full,
                           accepted_current_run=True, legacy_transcript_current=True, characters=len(text),
                           transcript_files=[str(p) for p in transcript_files])
        return {"audio": text}
    except subprocess.TimeoutExpired as exc:
        diagnostics.update(status="timeout", error=f"Audio helper exceeded the {timeout:g}s total timeout",
                           stderr_tail=redact(exc.stderr or ""))
    except Exception as exc:
        diagnostics.update(status="failed", error=redact(exc))
    finally:
        save_json(work_dir / "audio_transcription.json", diagnostics)
    return {}


def clean_vtt(path: Path) -> str:
    """Read actual cue text, ignoring headers, comments, styles and empty VTTs."""
    lines = []
    in_cue = False
    ignore_block = False
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line:
            in_cue = ignore_block = False
            continue
        if line.startswith(("WEBVTT", "Kind:", "Language:")):
            continue
        if line.startswith(("NOTE", "STYLE", "REGION")) and not in_cue:
            ignore_block = True
        if ignore_block:
            continue
        if "-->" in line:
            in_cue = True
            continue
        if not in_cue:
            continue
        line = html.unescape(re.sub(r"<[^>]+>", "", line)).strip()
        if line and line not in lines[-2:]:
            lines.append(line)
    return " ".join(lines)


def card_html(comments: list[dict]) -> str:
    if not comments:
        return '<div class="comment-card"><div class="comment-text">暂无可用评论数据。</div><div class="comment-footer"><span class="comment-badge badge-likes">👍 0</span><span class="comment-badge badge-neutral">😐 中立</span></div></div>'
    chunks = []
    for c in comments[:5]:
        replies = f'<span class="comment-badge badge-replies">💬 {c["replies"]}条回复</span>' if c["replies"] else ""
        chunks.append(f'''<div class="comment-card">
        <div class="comment-header"><div><div class="comment-author">{html.escape(c["author"])}</div><div class="comment-date">{c.get("publishedAt","")[:10]}</div></div></div>
        <div class="comment-text">"{html.escape(c["text"][:500])}"</div>
        <div class="comment-text" style="margin-top:8px;font-size:13px;color:#888;"><em>（待结合视频内容翻译和归类。）</em></div>
        <div class="comment-footer"><span class="comment-badge badge-likes">👍 {c["likes"]}</span>{replies}<span class="comment-badge badge-neutral">😐 中立</span></div>
    </div>''')
    return "\n".join(chunks)


def render_draft(vid: str, video_data: dict, comments: list[dict], transcripts: dict, out_dir: Path,
                 *, body_scope: str = "provider_subtitles") -> Path:
    item = video_data["items"][0]
    sn = item["snippet"]
    stats = item.get("statistics", {})
    details = item.get("contentDetails", {})
    views = int(stats["viewCount"]) if stats.get("viewCount") is not None else None
    likes = int(stats["likeCount"]) if stats.get("likeCount") is not None else None
    comment_count = int(stats["commentCount"]) if stats.get("commentCount") is not None else None
    like_rate = likes / views * 100 if views and likes is not None else None
    count_label = lambda value: f"{value:,}" if value is not None else "未取得"
    transcript_note = max(transcripts.values(), key=len)[:1600] if transcripts else "未获取到字幕，最终报告必须明确标注此限制。"
    if body_scope == "sample":
        transcript_note = "【仅音频样本，未覆盖完整视频】" + transcript_note
    features = [
        "已取得 YouTube Data API 元数据；缺失字段不以零补齐。",
        f"已分析 {len(comments)} 条评论线程。",
        f"字幕长度：{max([len(t) for t in transcripts.values()] or [0])} 字符。",
        "正文范围：仅音频样本，不能据此声称已分析全片。" if body_scope == "sample" else f"正文来源范围：{body_scope}。",
        "这是采集草稿，最终报告必须完成证据分层、反例检查和风险判断。",
    ]
    replacements = {
        "{{VIDEO_TITLE}}": sn.get("title", ""),
        "{{CHANNEL_NAME}}": sn.get("channelTitle", ""),
        "{{PUBLISH_DATE}}": sn.get("publishedAt", "")[:10],
        "{{DURATION}}": parse_duration(details.get("duration", "")),
        "{{CATEGORY}}": sn.get("categoryId", "未知"),
        "{{VIDEO_URL}}": f"https://www.youtube.com/watch?v={vid}",
        "{{VIEW_COUNT}}": count_label(views),
        "{{LIKE_COUNT}}": count_label(likes),
        "{{COMMENT_COUNT}}": count_label(comment_count),
        "{{ENGAGEMENT_RATE}}": f"{like_rate:.1f}" if like_rate is not None else "—",
        "{{ENGAGEMENT_PCT}}": f"{min(like_rate, 100):.1f}" if like_rate is not None else "0",
        "{{ANALYZED_COMMENTS}}": str(len(comments)),
        "{{ENGAGEMENT_EVALUATION}}": "待深度分析",
        "{{ENGAGEMENT_DESCRIPTION}}": f"播放 {count_label(views)}，点赞 {count_label(likes)}，评论 {count_label(comment_count)}。" + (f"点赞率约 {like_rate:.1f}%。" if like_rate is not None else "点赞率未取得或分母为零，不作计算。"),
        "{{CONTENT_INTRO}}": html.escape(transcript_note),
        "{{FEATURE_LIST}}": "".join(f"<li><strong>▸</strong> {html.escape(x)}</li>" for x in features),
        "{{POSITIVE_PCT}}": "0",
        "{{NEUTRAL_PCT}}": "100",
        "{{NEGATIVE_PCT}}": "0",
        "{{POSITIVE_COUNT}}": "0",
        "{{NEUTRAL_COUNT}}": str(len(comments)),
        "{{NEGATIVE_COUNT}}": "0",
        "{{TOPIC_CARDS}}": '<div class="topic-card"><div class="t-icon">📌</div><div class="t-name">待归类</div><div class="t-count">—</div><div class="t-desc">根据字幕和评论补齐。</div></div>',
        "{{COMMENT_CARDS}}": card_html(comments),
        "{{KEYWORDS}}": '<span class="keyword kw-1">待提取</span>',
        "{{INSIGHT_CARDS}}": '<div class="insight-card blue"><div class="insight-icon">💡</div><div class="insight-title">待深度分析</div><div class="insight-text">根据字幕、章节和评论补齐最终洞察。</div></div>',
        "{{GENERATED_DATE}}": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "{{VIDEO_ID}}": vid,
        "{{REPORT_URL}}": "",
    }
    text = TEMPLATE_PATH.read_text(encoding="utf-8")
    for key, value in sorted(replacements.items(), key=lambda kv: len(kv[0]), reverse=True):
        text = text.replace(key, str(value))
    if like_rate is None:
        text = text.replace("—%", "未取得/不适用")
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"youtube_analysis_{vid}_{datetime.now().strftime('%Y%m%d')}_draft.html"
    path.write_text(text, encoding="utf-8")
    return path


def read_diagnostic(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"status": "failed", "error": redact(exc)}


def main() -> int:
    # Parse before touching optional private configuration; --help and --no-api
    # must work without credentials and without reading private env files.
    parser = argparse.ArgumentParser()
    parser.add_argument("video", nargs="?", help="YouTube URL/ID; optional with --audio-file")
    parser.add_argument("--output-dir", default="outputs")
    parser.add_argument("--work-dir", default="work/youtube-analysis")
    parser.add_argument("--no-api", action="store_true", help="Skip API stages and all private API configuration")
    parser.add_argument("--audio-file", type=Path, help="Transcribe local audio; skip network subtitle collection")
    parser.add_argument("--clip-seconds", type=float, help="Transcribe only the first N seconds, explicitly marked as a sample")
    parser.add_argument("--audio-timeout", type=float, default=14400, help="Total audio helper timeout in seconds")
    args = parser.parse_args()
    if not args.video and not args.audio_file:
        parser.error("provide a YouTube URL/ID or --audio-file")
    for name in ("clip_seconds", "audio_timeout"):
        value = getattr(args, name)
        if value is not None and (not math.isfinite(value) or value <= 0):
            parser.error(f"--{name.replace('_', '-')} must be positive")
    vid = video_id(args.video) if args.video else None
    audio_file = args.audio_file.expanduser().resolve() if args.audio_file else None
    work_dir = (Path(args.work_dir).expanduser() / (vid or "local-audio")).resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    stages = {}
    key = ""
    if not args.no_api:
        try:
            load_local_secrets()
            key = api_key()
        except Exception as exc:
            stages["api_configuration"] = {"status": "failed", "error": redact(exc)}
    video_data = {"items": []}
    comments_data = {"items": []}
    for stage, fetcher, filename in (("metadata", fetch_video, "video.json"),
                                     ("comments", fetch_comments, "comments.json")):
        if args.no_api:
            data = {"items": [], "collection_status": "skipped", "reason": "--no-api"}
        elif not key:
            data = {"items": [], "collection_status": "unavailable", "reason": "API credentials unavailable"}
        elif not vid:
            data = {"items": [], "collection_status": "skipped", "reason": "No YouTube video ID supplied"}
        else:
            try:
                data = fetcher(vid, key)
                if not isinstance(data, dict) or not isinstance(data.get("items"), list) or data.get("error"):
                    raise RuntimeError("YouTube Data API did not return a successful items response.")
                if stage == "metadata" and not data["items"]:
                    raise RuntimeError("YouTube Data API returned no video items; availability was not established.")
                data = {**data, "collection_status": "completed"}
            except Exception as exc:
                data = {"items": [], "collection_status": "failed", "error": redact(exc)}
        stages[stage] = {"status": data["collection_status"],
                         "item_count": len(data["items"]),
                         **{k: data[k] for k in ("reason", "error") if k in data}}
        # Save successful data immediately: later network or ASR failures must
        # not discard already collected metadata or comments.
        save_json(work_dir / filename, data)
        if stage == "metadata":
            video_data = data
        else:
            comments_data = data
    comments = extract_comments(comments_data)
    save_json(work_dir / "comments_clean.json", comments)

    transcripts = {}
    if audio_file:
        stages["subtitles"] = {"status": "skipped", "reason": "Local --audio-file: no network subtitle request"}
        save_json(work_dir / "subtitle_collection.json", stages["subtitles"])
    else:
        try:
            transcripts = download_subtitles(vid, work_dir)
        except Exception as exc:
            save_json(work_dir / "subtitle_collection.json", {"status": "failed", "error": redact(exc)})
        stages["subtitles"] = read_diagnostic(work_dir / "subtitle_collection.json")
    transcripts = {lang: text for lang, text in transcripts.items() if isinstance(text, str) and text.strip()}
    body_source = "youtube_subtitles" if transcripts else None
    scope = "provider_subtitles" if transcripts else "unavailable"
    full_audio_completed = False
    if not transcripts:
        transcripts = transcribe_audio(vid, work_dir, audio_file=audio_file,
                                      clip_seconds=args.clip_seconds, timeout=args.audio_timeout)
        stages["audio"] = read_diagnostic(work_dir / "audio_transcription.json")
        if transcripts:
            body_source = "local_audio_asr" if audio_file else "youtube_audio_asr"
            scope = stages["audio"]["scope"]
            full_audio_completed = stages["audio"]["full_audio_completed"]
    else:
        stages["audio"] = {"status": "skipped", "reason": "Nonempty subtitles available"}
    for lang, text in transcripts.items():
        (work_dir / f"transcript_{lang}.txt").write_text(text + "\n", encoding="utf-8")

    report = None
    if video_data.get("items"):
        try:
            report = render_draft(vid, video_data, comments, transcripts, Path(args.output_dir).expanduser().resolve(),
                                  body_scope=scope)
            stages["draft"] = {"status": "completed", "path": str(report)}
        except Exception as exc:
            stages["draft"] = {"status": "failed", "error": redact(exc)}
    else:
        stages["draft"] = {"status": "skipped", "reason": "No verified video metadata; no title or statistics invented"}
    summary = {
        "video_id": vid, "work_dir": str(work_dir), "draft_report": str(report) if report else None,
        "comments": len(comments), "transcript_languages": list(transcripts), "stages": stages,
        "body": {"available": bool(transcripts), "source": body_source, "scope": scope,
                 "full_audio_completed": full_audio_completed,
                 "source_audio": str(audio_file) if audio_file else None,
                 "requested_clip_seconds": args.clip_seconds,
                 "platform_video_coverage": "not_verified" if audio_file else
                     ("downloaded_audio_completed" if full_audio_completed else "not_established")},
        "limitations": [
            "Missing metadata or comments means collection was skipped or failed; it does not establish absence on YouTube.",
            "A completed sample covers only the requested clip. Full local audio means the supplied file, not verified full video coverage.",
            "Old artifacts may remain for reference; only this collection_summary.json identifies the current attempt's accepted body.",
        ],
        "exit_status": 0 if transcripts else 2,
    }
    save_json(work_dir / "collection_summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return summary["exit_status"]


if __name__ == "__main__":
    raise SystemExit(main())
