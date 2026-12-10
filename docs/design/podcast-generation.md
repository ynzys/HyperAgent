# 音频生成

## 范围

音频生成工具支持火山方舟 Seed-Audio 1.5 Content Generation API，以及面向口播的 Qwen3-TTS MLX Audio 服务。Seed-Audio 覆盖文生音频、多模态参考生音频、音频分轨和视频翻配。Qwen3-TTS 通过 OpenAI 风格的 `/v1/audio/speech` 端点生成口播，仅支持文字转语音。播客创作工具可通过 `engine` 选择 Qwen3-TTS 口播，其他音频制作任务继续使用 Seed-Audio。

配置分别保存 Seed-Audio 和 Qwen3-TTS 服务基址、模型列表、网络路由和凭证。Qwen3-TTS 的 API Key 可选，默认服务基址为 `https://llm.strata.remindlog.com/v1`。升级时旧千问播客配置会取消默认状态并保留在数据库中，运行时不再读取它。

Seed-Audio API：

```text
POST https://ark.cn-beijing.volces.com/api/v3/contents/generations
```

默认模型接入点 ID 为 `doubao-seed-audio-1-5-261128`。API Key 使用 Bearer 鉴权。服务端在请求后立即下载并校验返回的媒体文件，URL 不写入项目。

音频默认输出 MP3，也可在 `generate_podcast` 中选择 WAV、PCM 或 OGG Opus。MP3、WAV、PCM 支持 8/16/24/32/44.1/48 kHz，OGG Opus 固定使用 48 kHz。PCM 按原始数据保存为 `.pcm`，播放时需使用相同采样率的音频软件。

## 四种任务模式

### 文生音频 (`text_to_audio`)

输入完整提示词，提示词必须包含要说出的具体台词。支持配置输出字幕和语速、音量、音调。最多生成 6 分钟。可选择额外生成本地封面波形 MP4。

### 多模态参考生音频 (`reference_to_audio`)

输入完整提示词并可选参考素材。支持一张图片、一段视频、最多六段音频，或一段视频加最多六段音频。图片不能和音频/视频组合。参考音频每段为 2–30 秒，合计最多 180 秒。含视频参考的任务可以请求 Seed-Audio 返回原生配音视频。此模式也可选择额外生成本地封面波形 MP4。

音频参考可通过会话附件 ID、项目相对路径、HTTP(S) URL、`speaker://<ID>` 或 `file://<FILE_ID>` 指定。图片可通过会话附件 ID 或项目相对路径指定。桌面 Runtime 也接受音频和图片的绝对本地路径，Web Runtime 仅允许项目内路径。本地文件会先校验，再以内嵌数据传给 API，因此不需要 TOS。远程音频 URL 和注册音色由 Seed-Audio 校验格式、时长及文件限制。视频输入支持附件 ID、本地路径、HTTP(S) URL 或 TOS URI。应用会通过方舟 Files API 将本地视频上传到已授权的 TOS Bucket，再从响应中的 `tos.bucket` 和 `tos.object_key` 组装 TOS URI。项目路径和正常附件从存储文件流式上传，避免将大视频完整载入内存。上传文件在同步生成请求结束后清理；清理失败会记录服务端警告。

### 音频分轨 (`audio_separation`)

输入一段 2–360 秒、最大 90 MiB 的 WAV 或 MP3 音频，以及分轨提示词。源音频可用会话附件 ID、项目相对路径或 HTTP(S) URL 指定，桌面 Runtime 也接受绝对本地路径。远程 URL 的媒体限制由 Seed-Audio 校验。API 最多返回六条音轨，每条最长六分钟，所有音轨累计最长 36 分钟。Web 额度按源时长的六倍预留，远程源音频按 36 分钟的上限预留，最终按 API 返回的用量结算。返回结果按 `speaker`、`sfx`、`bgm`、`composite` 分类并保留描述字段。此模式不支持字幕和语速、音量、音调控制。

### 视频翻配 (`video_dubbing`)

输入一段 4–360 秒的视频附件 ID、本地路径、HTTP(S) URL 或 TOS URI，并提供目标语言。桌面 Runtime 支持绝对路径，Web Runtime 仅限当前项目内路径。提示词、图片、音频参考和音频调节参数不适用。可提供目标语言 SRT URL，由 `dubbing_config.custom_subtitle` 使用；未提供时由 API 自动翻译配音。可请求原视频画面加配音的成品视频以及源语言/目标语言字幕。本地视频大小上限为 500 MiB。

## 输出与本地视频

API 音频、视频和字幕分别保存到 `generated/podcasts/audio/`、`generated/podcasts/video/` 和 `generated/podcasts/subtitles/`。默认音频扩展名为 `.mp3`。其他格式按供应商返回格式保存，PCM 原始数据使用 `.pcm`。

Seed-Audio 可为含视频的参考生成及视频翻配直接返回原生配音视频。文生音频和纯音频参考没有原生视频输出。用户需要将生成音频用于视频号时，可选择独立的本地封面波形 MP4。该文件使用音频、标题、波形和可选封面合成，不伪装成 Seed-Audio 生成的视频，也不计视频生成费用。

工具响应区分 API 返回的视频与 `cover_waveform_video`。成功消息依据真实存在的 artifact 路径生成。用户提供封面时，报告实际解析和应用结果。

## 配置与迁移

设置页提供 Seed-Audio 与 Qwen3-TTS 两个服务配置：

- API 基址默认 `https://ark.cn-beijing.volces.com/api/v3`，请求时追加 `/contents/generations`。
- Qwen3-TTS 服务基址默认 `https://llm.strata.remindlog.com/v1`，服务请求路径为 `/v1/audio/speech`。初始化时只把仍为旧默认值 `https://strata.remindlog.com/v1` 的已保存配置更新为新地址，用户自定义基址不变。
- 模型列表手动维护，默认 `doubao-seed-audio-1-5-261128`。
- API Key 由 Runtime 的环境凭证存储保存，普通配置响应只返回状态和长度。Qwen3-TTS 服务默认按本地无鉴权部署，可选填写 API Key。
- 本地视频上传配置 TOS Bucket 和对象前缀。通过相同 Ark API Key 调用 Files API 写入 Bucket，不需要单独的 TOS Access Key/Secret。Bucket 必须位于北京区域并已授权给 API Key 所属的方舟项目。
- 默认对象前缀为 `hyperagent/podcasts/`，在 TOS 控制台中表现为虚拟目录。升级时只把旧默认 `hydroagent/podcasts/` 迁移为新前缀，用户自定义的前缀不变。
- 两个服务配置保存在同一服务列表中，可设置默认服务。Qwen3-TTS 的 `engine` 为 `qwen3_tts`，只服务于文字口播。Seed-Audio 的 `engine` 为 `volcengine_seed_audio`，支持完整的多模态音频制作流程；不指定引擎时使用默认服务。配置缺失时工具返回结构化错误。
- 旧千问播客行保留为非默认历史数据，播客设置和运行时 API 不再暴露或使用它。

桌面 Runtime 与 Web 管理端共用安全配置接口。Web 浏览器不会收到明文 API Key。TOS Bucket 名和前缀是普通配置，不属于密钥。

## 工具与计费

内置能力为 `builtin:podcast-generation`，工具名为 `generate_podcast`。工具根据 `mode` 要求相应参数并在请求前验证媒体来源。文生音频和多模态参考生音频默认目标时长为一分钟，未指定时会把目标追加到提示词，原提示词已达到上限时不截断内容。提示词最多 10,000 字符。

Web 按估算时长预留，再按 API 返回的 `usage.duration_ms` 结算；缺少用量字段时依据下载后的音频时长计算。文生音频和多模态参考模式默认按 60 秒预留。分轨根据已知源时长按六条音轨预留，远程源音频无法预先测量时按 36 分钟上限预留，结算按所有输出音轨的总时长。视频翻配按 6 分钟上限预留并按返回音频时长结算。桌面 Runtime 不扣 Web 托管额度。

本地封面波形视频只复用已经生成的音频，不产生第二次 API 调用。取消或落盘失败时删除本次已写入的文件，并释放尚未结算的预留。

## 验证范围

自动测试覆盖 Seed-Audio 四种模式请求体、Qwen3-TTS 语音合成请求体、响应 artifact、音频/视频/字幕校验、双服务配置、旧千问默认迁移、实际时长结算、取消处理和本地封面波形视频。

## 官方资料

- [Seed-Audio 1.5 教程](https://console.volcengine.com/ark/region:cn-beijing/docs/seed-audio-1-5)
- [方舟 Content Generation API](https://console.volcengine.com/ark/region:cn-beijing/docs/generate-audio-api)
