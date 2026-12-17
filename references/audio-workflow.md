# 音频转字幕：工作流程与原理

记录日期：2026-12-03。适用于 youtube-video-analyzer（“芝麻开门”）的 scripts 入口。

## 先说原理

有现成字幕，就下载并清洗；没有可用字幕，就先取得声音，再让本机语音模型把声音识别成文字。视频信息、评论和字幕是不同来源，API不能用时，仍可单独完成音频转录。

```mermaid
flowchart TD
    A[视频链接或ID] --> B[尝试原生字幕与自动字幕]
    B --> C{清洗后有正文吗}
    C -->|有| D[保留字幕语言和时间信息]
    C -->|无| E[yt-dlp提取音轨]
    E --> F[ffprobe核对音轨与时长]
    G[已有本地音频] --> F
    F --> H[FFmpeg统一为16kHz单声道浮点音频]
    H --> I[NumPy memmap交给本地Whisper]
    I --> J[带原音轨时间码的分段文字]
    J --> K[TXT / JSONL / SRT / VTT]
    D --> L[核对观点与上下文]
    K --> L
    A --> M[可选API元数据与评论]
    M --> N[标记真实统计及来源范围]
    L --> O[观点摘要与九模块报告]
    N --> O
```

## 每一步做什么

|环节|作用|为什么需要|
|---|---|---|
|yt-dlp与Node|解析公开视频、获取字幕或音轨；显式启用已有Node|部分YouTube解析需要JavaScript运行时，装了Node也未必默认启用|
|ffprobe|检查是否存在音频流、能否取得实际时长|文件存在不等于音频有效，也不能只相信文件名|
|FFmpeg|把不同编码统一成16kHz、单声道、float32音频|识别器需要统一的波形输入；这里也避开PyAV解码版本冲突|
|NumPy memmap|把磁盘上的浮点音频映射给识别器|避免额外构造整条长音频的Python bytes副本；识别器本身仍需要内存|
|faster-whisper|本机识别语音，使用VAD处理非语音段并保留原时间定位|字幕可以回到原音轨核查，不能只得到一大段无时间信息的文字|
|产物与诊断|边识别边保存正文、时间码和阶段状态|中断时知道处理到哪里；不能把安装成功、退出码0或残留旧稿当成全文完成|

默认使用cpu/int8的base模型。模型较小、处理较快，但中文同音字、专有名词、数字仍会出错。模型置信字段不是经过校准的字幕准确率。

## 这次真正修好的问题

1. 下载调用没有启用本机已有Node。增加显式运行时设置后，本条音轨可正常取得；缺少可选EJS组件的警告仍保留为诊断，不把警告当作实际失败。
2. faster-whisper 1.2.1与PyAV 19.0.2可以导入，但实际解码报`metadata_errors`参数错误。改为FFmpeg解码、NumPy数组输入，不需要改动私有Python依赖。
3. 原采集入口把API成功当作后续步骤的前提。现在API缺失或失败不会阻断字幕与音轨步骤，缺少的元数据明确标记。
4. 空字幕、超时和旧输出容易产生误判。现在清洗后为空会进入音频后备，每次后备运行使用独立目录，失败不会把旧正文算作本次成功。

## 正式入口

集成采集：

```bash
~/Documents/Codex/.private/youtube-analyzer-venv/bin/python \
  ~/.codex/skills/youtube-video-analyzer/scripts/analyze_youtube.py \
  '<YouTube链接或ID>' \
  --work-dir '<当前项目>/work/youtube-analysis' \
  --output-dir '<当前项目>/outputs'
```

只做音频转录、不依赖API：

```bash
~/Documents/Codex/.private/youtube-analyzer-venv/bin/python \
  ~/.codex/skills/youtube-video-analyzer/scripts/extract_audio.py \
  '<YouTube链接或ID>' --output-dir '<输出目录>' \
  --model base --language zh --cpu-threads 4
```

已有本地音频时增加`--audio-file '/绝对路径/音频'`；验证前60秒时增加`--clip-seconds 60`，并换一个独立输出目录。模型缓存默认是当前项目`.cache/youtube-models`，也可用`--model-dir`或`YOUTUBE_MODEL_DIR`复用已有模型。

本地音频不自动等于严格离线：模型阶段默认仍可能检查远端。已有模型且本轮禁止联网时，在启动进程前设置离线环境变量，例如：

```bash
HF_HUB_OFFLINE=1 HF_HUB_DISABLE_IMPLICIT_TOKEN=1 \
YOUTUBE_MODEL_DIR='/已有模型缓存目录' \
~/Documents/Codex/.private/youtube-analyzer-venv/bin/python \
  ~/.codex/skills/youtube-video-analyzer/scripts/analyze_youtube.py \
  '<视频ID>' --no-api --audio-file '/本地音频路径' \
  --clip-seconds 60 --work-dir '/独立验证目录/work' \
  --output-dir '/独立验证目录/outputs'
```

这表示本轮未采集API信息，不等于API本身不可用。缓存不全时应失败并记录模型阶段，不能偷偷恢复联网。

## 产物与验收

|产物|用途|
|---|---|
|transcript.txt|机器识别的连续文本|
|transcript.jsonl|逐段起止时间、文本和模型诊断字段|
|transcript.srt / transcript.vtt|可被播放器识别的时间码格式|
|diagnostics.json|来源、音轨实际时长、模型、阶段、完成范围|
|collection_summary.json|集成采集各来源的状态；缺失不等于平台没有|
|audio_transcription.json|集成入口指向本次音频后备运行及产物|

处理未完成时使用`transcript.partial.*`。完整处理要求正文非空、分段时间范围有效、时间定位可回查，并且诊断为`status=completed`、`scope=full_audio`、`full_audio_completed=true`。`--clip-seconds`样本永远单独标记，不能靠文本非空宣称全文成功。

## 实际验收样本

2026-12-03，公开视频ID为`RB2f32-5Ins`。公开原生字幕未取得，音轨实际时长7673.242993秒，文件124,095,933字节。先完成60秒真实识别，再处理整段：

- 完整机器字幕3595段，最后结束于7672.90秒。
- TXT共38529字符（含换行），SRT与VTT分段数一致。
- 所有分段起止时间在音轨范围内，起点顺序检查通过。
- 完整入口处理耗时374.2秒，不含首次模型准备和首次音轨下载，不能把它当作所有视频的速度承诺。
- 已完成机器转录，不等于逐字人工校对；本次仍观察到同音字和专名误识。

验收原件位于本项目`交付/2026-12-03-YouTube-RB2f32-5Ins/链路验收.json`。技能更新另做了入口集成与异常场景回归，详见本次技能更新的验证记录。

## 后续遇到失败

按阶段判断是下载、解码、模型准备还是识别失败。登录/bot-check持续出现时停止重复请求，改用创作者公开音源或用户提供的文件，并标明来源。相关文字整理稿可以辅助分析，但不能冒充原视频完整字幕。

报告仍复用V6模板。校验通过只说明有限结构条件满足，正文来源、评论翻译、数字、时间链接和版式需要各自检查。

## 复用的上游方案

- [yt-dlp](https://github.com/yt-dlp/yt-dlp)：成熟的媒体解析、下载及字幕功能。
- [JavaScript运行时说明](https://github.com/yt-dlp/yt-dlp/wiki/EJS)：启用已有Node的依据。
- [faster-whisper](https://github.com/SYSTRAN/faster-whisper)：本地语音识别及带时间的分段输出。
- [PyAV 19兼容问题](https://github.com/SYSTRAN/faster-whisper/discussions/1494)：本次解码错误的上游记录。

本技能只补上阶段调度、输入兼容和验收，不自行重写下载器或语音识别模型。
