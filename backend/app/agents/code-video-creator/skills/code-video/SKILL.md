---
name: code-video
description: 用内置代码视频工具策划分镜、生成配音配乐、校准时间轴、预览和交付可编辑的 HyperFrames 视频。也可列出历史工程、停止预览和删除工程。适用于代码动画与讲解片，不适用于模型文生视频或图生视频。
---

## 查询与管理工程

- 用户要看列表或按名称、日期管理历史工程时，用 list_code_video_projects()。只查正在运行的预览时传 running_only=true。按更新时间展示标题、目录、制作状态和预览是否运行，标出 active_plan_id 对应的当前工程。updated_at 为 UTC 更新时间，按用户时区解释，不等同于创建时间。只查询就返回结果。history 仅查单个计划的版本。
- 只在用户明确要求时停服或删除。当前工程可用 manage_code_video_plan(action="status") 核对。其他工程可沿用同一会话最近一次列表中的 plan_id 和 revision，不切换制作对象。用户说“删除”或“停止”时须能唯一确定所指工程。重名或匹配不唯一时列出目录和时间请用户选择，再查列表核对原编号。找不到时不要猜测或操作当前工程。
- 停止预览服务用 stop_code_video_preview(plan_id)，保留整个工程。需要重新打开时再用 preview_code_video 发布。
- 删除整个工程用 delete_code_video_project(plan_id, revision)，一次调用会先停服，再永久删除该工程内的计划、音频、构建和成片。无需另外停服。仅关闭预览、重做或改稿时都不得删除工程。
- 管理历史工程遇到 project_mismatch 时重新列出工程，核对原编号和版本。版本已变或目标不明就请用户确认。禁止自动换目标、重复删除、用原生文件工具或命令绕过。完成管理请求后结束，不进入制作流程。

## 设计分镜

提取交付阶段、时长、分镜、声音和必须出现的动作。逐镜写清观众看到什么、什么时间发生变化、结束时如何验收。每镜一个重点，按自然停顿拆旁白，留出阅读和转场时间。严格卡点用 strict，可随语音延长用 flexible。不要把计划另抄成多轮任务清单。

- style 和 purpose 说明意图。elements 按顺序纵向排列，文字用 text，跟随语音用 caption，图片用 image，几何图形用 shape。带底色的文字卡用 card，进度推进用 progress。矩形 fade 只会淡入。
- 进度条从旁白起点（无旁白则镜头起点）开始，按 duration_ratio 占剩余镜头时长的比例从左向右填满。比例越大越慢。场景之间淡入时，第一镜用 cut，后续镜头用 fade。
- 需要多列布局、路径运动或复杂联动时，先读本 Skill 目录下的 [动画技术参考](references/motion.md)。把坐标、相对秒数、动作实现、起止状态和验收标准写进对应镜头的 custom_motion。保留必要的基础元素，准备后由你实现该效果。普通镜头直接用 elements。

用 manage_code_video_plan 保存完整方案。示例中的旁白在策划阶段只写稿。

```json
{
  "action": "create",
  "plan": {
    "title": "出门前检查两件事",
    "audience": "第一次骑车通勤的人",
    "style": "深底白字，短句逐镜淡入",
    "canvas": {"width": 1280, "height": 720, "fps": 30},
    "target_seconds": 10, "timing": "strict", "music": "local", "music_volume": 0.15,
    "narration_voice": "default",
    "scenes": [
      {"id": "brakes", "purpose": "先确认能停下", "estimate": 5,
       "narration": "捏住两边刹车，轻推车身。",
       "elements": [{"type": "text", "text": "检查刹车", "animation": "fade-up"},
                    {"type": "caption", "text": "捏住刹车，轻推车身"}]},
      {"id": "lights", "purpose": "确认能被看见", "estimate": 5,
       "narration": "再打开前灯和尾灯，确认都亮了。",
       "transition": "fade",
       "elements": [{"type": "card", "text": "检查前后灯", "animation": "fade"},
                    {"type": "progress", "color": "#42D7B1", "duration_ratio": 0.65}]}
    ]
  }
}
```

## 制作与审片

- 新视频直接 create，在 generated/code-video 下建立“标题-短编号”目录。不要先 ls、glob 或读取同名工程。续做用 {"action":"status"}，用户指定其他计划编号时带上 plan_id。遇到 project_mismatch 时新建用 create，续做核对当前绑定或请用户提供计划编号。
- 工程目录按 `plan/`、`audio/`、`builds/<build_id>/`、`renders/` 分开。工具返回的 `document`、`data`、音频 `path`、`project_path` 和 `mp4_path` 都是当前 HyperAgent 项目的相对路径，直接使用工具返回值。
- 记下 plan_id 和最新 revision，同一计划串行操作。每步检查 ok 和 next_actions。confirm_speech 与 confirm_preview 提醒核对用户许可，不能自动批准。
- 已有录音填 speech_path。生成旁白用全片 narration_voice。普通话男声选 male_steady（沉稳）或 male_bright（明亮），女声选 female_gentle（柔和）或 female_bright（明亮）。美式英语在对应预设后加 _en，如 male_steady_en。未指定用 default，沿用设置页选择的音色。计划固定音色和后台语速，改音色用 update，保留用户提供的录音。
- 用户已许可将旁白发送给 Microsoft Edge TTS 时直接执行 generate_missing_speech。调用 make_code_video_audio，传 kind="speech"、scope="all"、plan_id 和最新 revision，自动跳过已有录音。仅重录单镜时用 scene_id 代替 scope。pending_speech 为空就 sync_audio。
- 部分失败使用返回的新 revision。仅 retryable=true 时补缺一次，仍失败即说明原因。voice_unavailable 只从 available_presets 中选择满足要求的预设，没有合适音色就请用户选择。禁止搜索配置文件、查询网页或自行安装语音工具。
- 用 sync_audio 实测排时。字幕随该镜语音起止，动画从语音起点开始。严格时长不足时，根据报错精简长句并重配该镜，保留必要停顿。不要截断语音或擅自放宽目标。
- 本地配乐选 music="local"。按需在计划中指定 music_style（calm、warm、bright）、music_tempo（48–100 BPM）及 music_volume，省略风格和速度则用设置页默认值。sync_audio 后用 make_code_video_audio(kind="music") 一次生成全曲，按实测时长淡入淡出、随分镜变化、旁白期间自动降低音量。禁止自行写配乐脚本或运行命令。超出能力时说明限制，可使用用户提供且覆盖全片的 music="file" 音频。
- validate_code_video_plan 传 plan_id 和 revision。通过后 prepare_code_video 将校准的分镜和音轨编译为 index.html、compositions/<id>.html、本地素材和 GSAP 时间轴。直接传给验证工具的 v1 JSON 只做诊断。勿手改计划文件。
- 提交前对照用户要求核对内容、关键动作、转场和声音。edit_scenes 时只完成 pending_scenes。技术检查通过且镜头齐全即可送审，无需另开一轮全面检查。
- review_warnings 时一次看完 diagnostics.issues，按 scene_ids 汇总。关键文字太小、停留太短、被线穿过或动画确实冲突时，将全部必要修改合并成一次 scene_updates 并 refresh。刻意裁切的背景、装饰小字和文件行数不触发返工。没有实质问题就直接预览。
- next_actions 为 preview_code_video 时立即用最新 build_id 发布，即使复查仍有警告也停止修改。展示可点击的 preview_url、时长和 build_id，等用户在 Studio 审片。明确确认当前 build_id 后才调用 render_code_video。

## 续做与改稿

- 只读最新 project_path 下目标 compositions/<id>.html 和必要的关联文件。整批替换占位镜头时直接用 prepare_code_video，传 action="refresh"、plan_id、revision、最新 build_id 作为 source_build_id 和 scene_updates。数组每项为 {"scene_id":"lights","html":"完整 HTML 文档"}，合并样式、结构和时间轴。保留根节点的 id、data-composition-id、尺寸、起点、时长、本地 GSAP 和暂停时间轴注册。
- 短片一次提交全部目标镜头。长片按镜头分批，每次成功都换用返回的新 build_id 和 project_path，继续完成 pending_scenes。清空后才可预览。检查通过仅说明技术条件满足，未看过画面时不要声称已逐帧验收。
- 仅改颜色等局部属性时可用 edit_file 一次精准替换。已有磁盘修改时省略 scene_updates，直接 refresh，避免覆盖同镜改动。替换未命中先回读，禁止逐行盲试。不要修改 build.json 和 plan.json。每个新版均需重新审片。
- 跨轮用 status 获得当前编号和 project_path。needs_refresh 为真时先核实编辑并 refresh，不能沿用历史审片。仅服务已关闭时可对同一未变更版本重开预览。变更旁白、画布或时间轴时 read 取计划，update 提交完整方案并保留未改录音，再校准、按需配乐、校验和制作。history 查版本，restore 生成新草稿。

## 失败恢复

- 用户反馈预览拒绝连接或打不开时，先查 status。当前构建未变更且可预览时，用同一 build_id 再调用 preview_code_video，发送本次返回的链接。闲置两小时或后端重启后链接可能失效，无需重建工程或重新配乐。

- 先读 code、hint 和 next_actions。invalid_output 或结果不明先查 status，禁止重复外发或渲染。check_failed 优先读 diagnostics.issues 中的 error、file、scene_id 和 fix，必要时只读 diagnostics.report_path。警告单独评估，不追求清零。
- fix_source 按组修复。occurrences 是出现次数，scene_ids 列出受影响镜头，file、scene_id 和 selector 仅代表首例。omitted_groups 大于零时读完整报告。整镜提交失败会丢弃整批，保留源工程，用 diagnostics.source_build_id 重提本批全部镜头。磁盘改稿失败时直接修源文件再 refresh。
- fix_plan 表示首版未发布，修正计划后重走受影响步骤。inspect_check 先看报告和错误，证据不足时说明阻塞。禁止查找已清理的候选构建或自行运行 npx。
- 同一阻断错误最多修复并复查两轮。没有新证据时提前停止，给出具体阻塞、未完成项、plan_id、revision、源构建编号和可用报告路径。为复查、预览和回复保留轮次。
