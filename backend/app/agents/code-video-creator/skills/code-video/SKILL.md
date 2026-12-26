---
name: code-video
description: 用内置代码视频工具策划分镜、生成配音配乐、校准时间轴、预览和交付可编辑的 HyperFrames 视频。适用于代码动画与讲解片，不适用于模型文生视频或图生视频。
---

## 设计分镜

先想清楚观众看完要理解什么、做什么。每镜一个重点，按自然停顿拆旁白，屏显文字只留关键词。给阅读和转场留出时间，让各镜估时合计接近目标。严格卡点选 strict，可随语音延长选 flexible。style 记录创意方向，真正上屏的是 elements。短句配淡入，图片留足边距，避免长字幕挤压主体。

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
    "scenes": [
      {"id": "brakes", "purpose": "先确认能停下", "estimate": 5,
       "narration": "捏住两边刹车，轻推车身。",
       "elements": [{"type": "text", "text": "检查刹车", "animation": "fade-up"},
                    {"type": "caption", "text": "捏住刹车，轻推车身"}]},
      {"id": "lights", "purpose": "确认能被看见", "estimate": 5,
       "narration": "再打开前灯和尾灯，确认都亮了。",
       "elements": [{"type": "text", "text": "检查前后灯", "animation": "fade"}]}
    ]
  }
}
```

## 制作与审片

- 记下 plan_id 和最新 revision，同一计划串行操作。每步检查 ok 和 next_actions。confirm_speech 与 confirm_preview 提醒核对用户许可，不能自动批准。
- 已有录音填 speech_path。获准联网后，仅对缺录音的旁白逐镜调用 make_code_video_audio，使用 speech 和对应 scene_id。无旁白时可用纯画面和字幕。
- 用 sync_audio 实测排时。字幕随该镜语音起止，动画从语音起点开始。严格时长不足时，根据报错精简长句并重配该镜，保留必要停顿。不要截断语音或擅自放宽目标。
- local 配乐在校准后调用 make_code_video_audio 的 music。音频返回的 duration_seconds 是文件长度，plan_duration_seconds 是计划时长。文件配乐须覆盖全片。
- validate_code_video_plan 通过后用 prepare_code_video 创建工程。对同一 build_id 调用 preview_code_video，向用户提供返回的 preview_url。用户在 HyperFrames Studio 播放画面、试听音频并检查时间轴。明确确认该 build_id 后才调用 render_code_video 交付。

## 续做与改稿

用 status 查进度，read 取完整 plan。update 提交改后的完整方案，保留未改镜头的录音。history 查版本，restore 恢复为新草稿。改稿后重新校准、配乐和审片。失败时读 error 和 hint，修正后再继续。invalid_output 时先核实落盘状态，避免重复执行。
