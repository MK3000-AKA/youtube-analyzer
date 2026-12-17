# Configuration

## Python 与依赖

本机优先解释器：`~/Documents/Codex/.private/youtube-analyzer-venv/bin/python`。已验证快照：Python 3.12.12、yt-dlp 2026.10.26、faster-whisper 1.2.1、CTranslate2 4.9.0、PyAV 19.0.2、FFmpeg/ffprobe 8.1.2。这不是要求升级或降级其他环境。新入口以 FFmpeg 解码后传 NumPy 数组，避开此版本组合的 PyAV 解码签名冲突。

## 可选 API

`YOUTUBE_API_KEY` 或 `GOOGLE_YOUTUBE_API_KEY` 用于真实元数据与评论，不是音频提取的前置条件。`--no-api` 跳过私密 API 配置；缺少统计时标缺失。

需要既有私密配置时可用 `CODEX_TOOL_APIS_FILE`；仍支持以下配置文件候选：

- `~/Documents/Codex/.private/tool-apis.env`
- `~/.config/youtube-analyzer/env`
- `~/.youtube-analyzer.env`

不复制这些文件，错误中的密钥与请求URL脱敏。

## 下载与字幕

显式启用找到的 Node；音轨优先 `bestaudio[ext=m4a]/bestaudio`，不为音频任务回退下载整段视频。可选 yt-dlp-ejs 缺失写入诊断；警告本身不等于实际失败，也不能据一次成功保证所有视频可下载。

默认匿名、`--ignore-config`。字幕只在明确设置 `YOUTUBE_COOKIE_FILE` 时使用指定的 Netscape 导出文件；不自动读取浏览器profile或旧Cookie候选路径。独立音频入口不读Cookie。登录限制应停止并更换明确可用的音源。

## 模型与输出

- 集成采集器模型：`YOUTUBE_WHISPER_MODEL`，默认base；独立入口用 `--model`。更大模型另行评估资源和质量。
- 缓存：`YOUTUBE_MODEL_DIR` 或独立入口 `--model-dir`；默认 `<当前工作目录>/.cache/youtube-models`。
- `--language auto` 自动检测，已知中文可设zh；`--cpu-threads 4` 是本机验证设置。
- `--audio-file /绝对路径/音频` 跳过下载；集成采集器也跳过网络字幕。
- `--clip-seconds 60` 只取前60秒，用独立输出目录，不能当全文完成。

严格离线还需要已有模型缓存和进程启动前的`HF_HUB_OFFLINE=1`；`--audio-file`本身只跳过媒体获取，模型阶段默认仍可能检查远端。`HF_HUB_DISABLE_IMPLICIT_TOKEN=1`可显式禁止隐式使用Hugging Face令牌。离线命令见工作流说明。

集成采集器保留 `transcript_audio.txt`、`audio_transcription.json` 兼容入口；完整产物以本次运行诊断引用的目录为准。旧文件还在不代表本次成功。详见 [audio-workflow.md](audio-workflow.md)。
