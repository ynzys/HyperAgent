---
schema_version: 2
name: my-agent
version: 0.1.0
description: 用一句话说明这个专家做什么、何时该交给它。
max_turns: 60
capabilities:
  inherit: parent
  native:
    allow:
      - read_file
      - glob
      - write_file
      - edit_file
    deny: []
  builtin:
    allow: []
  mcp:
    requires: []
    prefers: []
tools:
  external:
    requires: []
    prefers: []
  bundled: []
skills:
  external:
    requires: []
    prefers: []
  bundled: []
scripts:
  bundled: []
---

用自然语言写清它该交付什么，以及结果放到当前项目的哪里。
