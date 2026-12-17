---
name: youtube-video-analyzer
description: Analyze YouTube videos into evidence-based Chinese summaries and nine-module HTML reports. Use for a YouTube URL or video ID with analyze, summarize, review, compare, 解读, 分析, 评测, or 芝麻开门. Collect real metadata, comments and captions; when captions are absent, extract audio and create time-coded local machine transcripts. Distinguish creator claims, verification and unavailable evidence.
---

# YouTube 视频分析 · 芝麻开门

“芝麻开门”加 YouTube 链接是用户的视频分析触发语，不是视频标题或频道名。先给清楚的观点总结，再交付带来源和时间定位的本地报告。

## 采集入口

在当前项目工作目录运行。此 Mac 优先使用已配置的独立 Python：

```bash
~/Documents/Codex/.private/youtube-analyzer-venv/bin/python \
  <skill_dir>/scripts/analyze_youtube.py <VIDEO_URL_OR_ID> \
  --work-dir <workspace>/work/youtube-analysis \
  --output-dir <workspace>/outputs
```

其他环境使用含 yt-dlp、faster-whisper、numpy 的 Python，并确认 ffmpeg、ffprobe 可用。首次识别会下载模型；缓存默认在当前项目 `.cache/youtube-models`，`YOUTUBE_MODEL_DIR` 可指定已有缓存。

API 元数据和评论是独立阶段；缺少 key 或请求失败不能阻断字幕、音轨与识别。没有 API 时可用 `--no-api`；已有本地音频可用 `--audio-file`，会跳过网络字幕步骤。

本地音频不自动等于全程离线。要求禁止联网时，须已有模型缓存，并在启动Python前设置`HF_HUB_OFFLINE=1`；集成入口同时用`--no-api`，完整命令见工作流说明。

## 正文取得顺序

1. 先检查原生字幕、自动字幕，保留来源、语言与时间信息。清洗后为空不能算取得正文。
2. 无可用字幕时，调用同包 `scripts/extract_audio.py`：yt-dlp 音轨 → ffprobe 校验 → FFmpeg 统一解码 → NumPy memmap → faster-whisper → TXT、JSONL、SRT、VTT。
3. 首次环境或修改解码代码后，用 `--clip-seconds 60` 和独立目录做真实样本验证，再运行全文。已有验证且环境未变时不必每次重复样本。
4. 读取 `collection_summary.json`、字幕诊断和 `audio_transcription.json` 引用的本次运行目录。检查非空文本、时间码、实际时长与完成范围；退出码或依赖 import 成功不能代替这些检查。
5. 全文须确认 `status=completed`、`scope=full_audio`、`full_audio_completed=true`。样本、局部成功、中断和失败按真实范围报告。机器稿有同音字和数字误识，关键观点、专名与引语要回查。

单独转录、复用本地音轨或排障时读 [audio-workflow.md](references/audio-workflow.md)，其中保存了2026-12-03的原理、命令、兼容修复及真实验收。

## 分析与交付

读 [analysis-standard.md](references/analysis-standard.md)，再完成：

- 真实标题、上传频道、日期、时长和统计。未取得的字段标缺失，不填零冒充真实统计。
- 从正文提炼观点，保留前后限定和相反说法。标题、简介、评论及相关整理稿不能冒充目标视频全文；替代材料单列来源与覆盖范围。
- 评论按已读样本分析，保留具体质疑与支持，精选外语评论译成中文。样本、作者数、回复数、平台总评论数分清口径；人物评价与个案不自动升级为事实反证。
- 重要时效事实另行核对；预测写成观点。产品视频区分演示、口头主张及缺失测试；访谈不硬套购买建议。

使用原 `template.html`，保留九模块：Hero与证据披露、统计卡片、互动分析、内容摘要、评论立场、评论主题、精选评论、关键词、核心洞察。外部核对可放后面。没有词频统计时写人工归纳关键词；评论分类注明主观性及样本限制。

最终文件为 `outputs/youtube_analysis_<VIDEO_ID>_<YYYYMMDD>.html`。替换全部草稿占位，运行：

```bash
python3 <skill_dir>/scripts/validate_report_v6.py <HTML_PATH>
```

再检查来源、翻译、计数、时间链接和版式；校验器通过不等于全文已取得或视觉验收通过。浏览器检查可用时查看电脑与手机宽度，未完成的检查如实记录。聊天先用中文概括重点，再附报告及实际提取状态。

## 配置与限制

API、缓存和本地音频参数见 [configuration.md](references/configuration.md)。默认匿名下载，音频识别不需要 API key。只使用明确配置的字幕 Cookie 文件，不提取浏览器凭据；密钥和 Cookie 不进入普通档案或报告。

遇到持续登录或 bot-check，保存失败阶段并停止重复尝试；可用创作者公开音源或用户提供的音频，标明来源，不能声称原视频已转录。

## 旧入口

保留 `ai_youtube_report_v6.py` 供原 OpenClaw 工作流使用；本次验证覆盖上述 scripts 入口，不代表所有旧入口都重新验证过。
