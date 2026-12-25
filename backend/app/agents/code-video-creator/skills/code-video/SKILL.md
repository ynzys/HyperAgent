---
name: code-video
description: Plan editable code-driven motion graphics and review scene timing and deliverables.
---

Use one visual idea per scene. Write in the user's language. Choose a canvas for the delivery channel and reserve margins for captions. Use measured narration lengths and leave breathing room. Keep assets project-relative.

Start with VideoPlan v1. Use seconds and stable unique scene IDs. Example:

```json
{"version":1,"title":"First look","canvas":{"width":1280,"height":720,"fps":30},"duration":3,"scenes":[{"id":"intro","start":0,"duration":3,"elements":[{"type":"text","text":"First look","animation":"fade-up"}]}],"audio":[]}
```

Use make_code_video_audio when narration or music is requested. For kind "speech", explain that the narration text will go to Microsoft Edge TTS and get permission before sending it. For "music", use the local synth with an optional duration_seconds of 5–120. Both use the saved code video defaults. Read the resulting path and measured duration before timing scenes.

Audio files generated in Settings use project paths such as
`generated/code-video/audio/<filename>.mp3`. Add them to the plan with a
project-relative `path`, `kind` (`speech` or `music`), `start`,
`volume`, and optional `scene_id`. The renderer measures the media and
limits playback to the remaining video duration.

Check readability, clipping, transitions, audio alignment and the last frame before delivery. Identify every review by build ID. Changes require a new preview and approval. Keep the editable source with the final video.
