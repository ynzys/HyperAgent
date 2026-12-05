# 播客生成设计

## 目标

新增一个内置播客生成能力，面向视频号及一般播客发布。用户给出主题、受众、时长和风格后，由 Agent 编写播客内容，再调用千问云生成多人对话音频。输出可选音频、竖屏视频或两者。

首期只接千问云的 `qwen-audio-3.1-tts-next`。该模型定位是完整音频生成，支持单人旁白、多人对话、播客和环境音，不只是传统的逐句 TTS。视频版由本地 FFmpeg 将生成音频与封面、标题、波形视觉组合成 MP4，不额外调用视频生成 API，也不做虚拟主持人或口型同步。

## 千问云 API

使用千问 AI 平台专用音频生成端点：

```text
POST https://cn-beijing.maas.qianwenaiapi.com/api/v1/services/audio/tts/SpeechSynthesizer
```

请求模型为 `qwen-audio-3.1-tts-next`，提示正文放在 `input.text_prompt`。多角色脚本可用 `@voice1`、`@voice2` 等标记引用按顺序提交的参考音频。输出格式支持 WAV、MP3、PCM，首期默认 MP3。响应返回临时 `output.audio.url`、`output.audio.duration` 和音频 ID。下载链接有效期为 24 小时，Runtime 应立即下载、校验并写入项目目录。携带 API Key 的请求端点必须使用 HTTPS，本机 localhost 可使用 HTTP 进行开发。千问云可能返回 HTTP 签名媒体链接，下载时不发送 API Key，但该媒体内容本身没有传输加密。

播客提示正文上限 3,000 字符，单次播客音频上限 240 秒。参考音频最多 3 条，每条最长 30 秒且不超过 10 MB，支持 WAV、MP3、OGG Opus。参考音频 URL 或 Base64 data URI 二选一。实现时优先使用受校验后生成的 Base64，不向供应商暴露用户附件 URL。

Qwen Cloud 端点和请求体属于此处记录的音频生成协议。虽然 API 文档示例使用 `DASHSCOPE_API_KEY` 环境变量名及 `Authorization: Bearer` 请求头，集成仍应使用 HydroAgent 自己的千问云凭证配置和专用端点，不应把请求改写为 Bailian/DashScope 的其他服务端点。

## 配置设计

设置页新增“播客生成”配置，结构参照生图和视频生成配置：

| 字段 | 设计 |
| --- | --- |
| 提供方 | 固定为千问云 |
| API 端点 | 默认 `https://cn-beijing.maas.qianwenaiapi.com`，允许按平台文档更改；远程端点必须使用 HTTPS，本机 localhost 可使用 HTTP |
| 模型列表 | 初始提供 `qwen-audio-3.1-tts-next`，列表和选中模型分开保存 |
| 网络连接 | 默认直连，沿用现有系统代理/直连/指定代理选项 |
| API Key | Runtime 安全存储；普通配置响应只返回是否已配置和长度，显隐/复制走受保护接口 |
| 默认 | 配置有 API Key 后可设为默认，Agent 未指定时使用默认配置 |

本地 Runtime 与 Web 管理端沿用现有服务配置模式。Web 模式只允许服务端配置 API Key，不让浏览器接触明文。设置区域提供“申请 API Key”入口，并说明使用千问云音频生成服务。

## Agent 与工具

新增独立内置能力 `builtin:podcast-generation` 和 `podcast-creator` Agent，沿用生图/视频的 Agent 装配方式。工具名为 `generate_podcast`，对话模型先根据用户主题、目标听众和时长准备可直接朗读的结构化脚本，再将脚本交给千问云音频生成模型。

建议工具参数：

```text
generate_podcast(prompt, output?, title?, target_duration_seconds?, aspect_ratio?, reference_audios?)
```

- `prompt` 包含节目内容、说话人台词、说话人特点、表达方式及可选环境音说明，最大 3,000 字符。
- `output` 为 `audio`、`video` 或 `both`，默认 `audio`。
- `title` 用于文件名和视频画面标题。
- `target_duration_seconds` 是目标时长，不超过 240 秒。Agent 据此控制脚本长度，供应商实际返回时长作为最终时长。
- `aspect_ratio` 仅在包含视频输出时生效，首期默认为视频号竖屏 `9:16`。
- `reference_audios` 可接收会话音频附件 ID 或项目内音频路径，用于角色音色参考。每条在发出 API 请求前校验格式、时长和大小。

工具只生成一份播客音频。选择 `both` 时，音频和视频由同一次音频生成结果派生，避免重复调用音频模型和重复收取音频生成费用。工具请求现有审批流程，失败时返回结构化错误，不自动用相同参数重试或切换模型。

## 输出文件

- 音频保存到 `generated/podcasts/audio/`，首期默认 MP3。
- 视频保存到 `generated/podcasts/video/`，使用 MP4、竖屏画布、封面/静态视觉、节目标题和音频波形。海报文字使用随 Runtime 打包的 Noto Sans SC 字体，避免 Linux 主机缺少中文字体时合成失败。
- 用户可指定项目图片作为封面。未指定时由本地模板创建简单封面，不额外调用生图 API。
- 文件写入前校验音频/视频媒体流和实际时长，下载链接不持久保存。音频和视频都通过项目文件 API 预览或下载。

首期视频版定位为“音频播客的视频化”，包含标题、封面和波形，暂不承诺逐句字幕精准同步。供应商生成接口返回整段音频和总时长，不返回逐句时间戳。若视频号字幕是首期必需项，应在实施前决定使用千问云 ASR 生成时间轴（增加一次语音识别调用并单独计量），还是采用未经 ASR 校准的脚本估算字幕时间。默认建议先不烧录逐句字幕，避免错位字幕影响发布质量。

## 计费

播客生成新增独立原生计量类别，不混入主模型 Token 统计、现有语音识别单价或视频生成单价。Web 模式在联系供应商前预留，成功后按供应商返回的实际音频时长结算。`both` 只对音频时长计一次，视频本地封装不另收视频生成费用。音频生成没有可结算结果时释放预留。桌面本地模式不扣托管服务额度。

后台增加独立的“播客生成价格”项，建议显示为每生成分钟价格，内部以毫秒为整数用量。管理员维护 HydroAgent 自身的服务价格，费率不按模型 ID 配置。

千问 AI 平台公开页面的计费口径目前不一致：模型详情页列出输入/输出 Token 单价，音频生成开发指南则说明按生成音频原始时长计费。API 响应文档只列音频时长，没有列输入/输出 Token 数。HydroAgent 侧先采用可核验的实际音频时长计量；正式接入前应再通过千问云控制台或真实调用确认平台对目标账号及该模型的实际扣费规则。HydroAgent 管理员价格是本平台面向用户的价格，不应宣称等于千问云原价。

## 实施范围与顺序

1. 增加播客配置存储、迁移、API Key 保护接口及 Web/本地设置 UI。
2. 实现千问云音频生成适配器，包括响应解析、安全下载、音频校验和取消处理。
3. 增加 `generate_podcast` 工具和 `podcast-creator` Agent，支持文本脚本、音频输出、附件/路径参考音频及模型错误回报。
4. 增加 Web 原生计量类别、预留/结算、管理员每分钟价格设置和账单记录。
5. 加入本地 MP4 合成器，提供封面、标题、波形视觉和 9:16 视频输出。
6. 单测覆盖配置迁移、API 请求/响应、附件校验、文件写入、计量、取消和视频封装；用已配置的千问云账号完成真实小样验证后再宣布端到端可用。

视频字幕对齐、长于 4 分钟的分段生成、声音复刻管理和虚拟主持人视频不属于首期范围。

## 官方资料

- [千问云音频生成 API 参考](https://platform.qianwenai.com/docs/api-reference/audio-generation.md)
- [qwen-audio-3.1-tts-next 模型详情与上下文限制](https://platform.qianwenai.com/docs/models/qwen-audio-3-1-tts-next.md)
- [音频生成场景与费用说明](https://platform.qianwenai.com/docs/developer-guides/speech/audio-generation.md)
- [播客生成模型列表](https://platform.qianwenai.com/docs/models/model-list-audio-generation.md)
