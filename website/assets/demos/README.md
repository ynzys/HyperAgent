# HyperAgent OS 演示素材

本目录仅保存在线官网实际使用或保留为原生源文件的演示成果。生成过程、废弃版本、临时脚本与检查图均已清理，不随网站发布。

## 四类创作成果

| 文件 | 用途 |
| --- | --- |
| `hyperagent-image.jpg` | 生图样例：湖畔未来科研站，Google Gemini Image 生成，1376×768 |
| `hyperagent-video.mp4` | 生视频样例：团队协作工作场景，千问云 Wan 3.0 生成，10 秒、720p |
| `hyperagent-video-poster.jpg` | 视频封面，从成片抽取 |
| `hyperagent-speech.mp3` | 生语音样例：Seed-Audio 单人旁白，约 19 秒 |
| `hyperagent-podcast.mp3` | 播客样例：Seed-Audio 双人概念对谈，约 29 秒 |

## 工作区原生成果

| 文件 | 用途 |
| --- | --- |
| `workspace/research-report.md` | HyperAgent 生成的原生 Markdown 研究报告，是页面内嵌报告的源稿 |
| `workspace/product-canvas.svg` | HyperAgent 生成的原生矢量全景画布，1600×900 |
| `workspace/product-canvas.excalidraw` | 与 SVG 对应的标准 Excalidraw 可编辑源文件 |
| `workspace/visualization-cockpit.html` | 单文件、离线可运行的可交互可视化驾驶舱，全部为演示数据 |
| `workspace/terminal-session.html` | 按 HyperAgent 终端实际输出还原的原生 HTML 终端会话 |

## 发布说明

`website/Dockerfile` 通过 `assets/` 整体复制本目录。发布内容由 `index.html`、`download.html`、`privacy.html`、`hyperagent-os.html` 及各自的 CSS、JS 和本目录素材组成。
