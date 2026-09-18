# HydroAgent 推理输出开关设计

Status: 计划（读取侧已完成并验证，写入侧待实施）。2026-09-18。

本文件是「推理输出」（reasoning / thinking）专项研究的起点：它记录已完成的读取链路、待实施的开关与强度模型、各协议实测清单，以及已知风险与降级策略。

## 1. 结论摘要

- **读取侧已完成**：三种协议的推理都能落成 Chat 的「已思考」行。openai 兼容（`chat_completions` 与 `responses`）走 SSE 旁路，anthropic 与 gemini 走内容块通道。
- **写入侧待实施**：不同端点需要不同参数才肯输出推理。需要一套归一化能力字段 + 按协议的参数翻译，并在「模型能力」与会话内提供开关。
- **不是所有模型都需要强度档位**：有的只有开关，有的有离散档位，有的是 token 预算，有的没有可控参数。UI 必须按端点能力派生，只显示真正生效的控件。

## 2. 现状：读取侧（已完成）

| 协议 | 线上推理形态 | 我们的通道 | 验证 |
| --- | --- | --- | --- |
| openai `chat_completions` | `choices[].delta.reasoning_content` | SSE 旁路（`backend/app/reasoning_tap.py`） | 实测抓到 934 字符 |
| openai `responses` | `{"type":"response.reasoning_text.delta","delta":"..."}` | SSE 旁路 | 实测抓到 618 字符 |
| anthropic | `content_block_delta` + `thinking_delta` | langchain 内容块 + 旁路兜底 | 形状已覆盖，待能开启推理的模型实测 |
| gemini | 内容块 `{"type":"reasoning","reasoning":"..."}` | langchain 内容块 | 形状已实测确认可读 |

旁路只读字节、不改写请求，解析失败只丢推理行，不影响正文与工具调用。同一推理若两条通道都能解析，旁路已捕获时抑制 langchain 侧，避免重复。

## 3. 数据模型（待实施）

沿用现有 `ModelCapability`（每 profile + model 一条，存 `model_catalog`）与运行快照机制，新增三个字段：

```text
reasoning_mode:           "off" | "auto" | "custom"
reasoning_level:          "low" | "medium" | "high" | null
reasoning_budget_tokens:  int | null
```

- **模型默认值**存在 `ModelCapability`，与 `context_window` / `vision_input` 并列，在设置页编辑。
- **会话级覆盖**存在会话上（`conversations` 新增一列或等价结构），支持「跟随模型默认」。只放前端内存会在刷新后丢失，不可接受。
- **运行快照**：运行开始时把最终生效值写入已有的 capability snapshot，因此运行中改设置不影响该 Run，历史 Run 也能解释当时用的强度。

## 4. 协议映射矩阵（翻译层只放一处）

翻译建议落在 `_provider_chat_model_options`（已按 provider 分支），读取侧无需改动。

| 协议 / 世代 | 参数 | 可用控件 | 状态 |
| --- | --- | --- | --- |
| DeepSeek 官方 | 无需参数，默认就发 | 只读「始终开启」 | 已验证 |
| Cerebras qwen-3.8-27b | 无可用参数 | 不显示控件 | 已验证（不发推理） |
| DashScope 兼容模式（qwen3.x） | `enable_thinking: true/false` | 开 / 关 | 待实测（配额恢复后） |
| Gemini | `thinking_budget`（`-1` 自动、`0` 关、`N` 预算）、`include_thoughts` | 自动 / 关闭 / 自定义预算 | 部分已验证（`1024` 时返回 reasoning 块） |
| Anthropic 旧世代 | `thinking={"type":"enabled","budget_tokens":N}` | 关闭 / 低 / 中 / 高（映射预算） | 待实测 |
| Anthropic 新世代（如 `claude-opus-5`） | `output_config.effort` 档位 | 低 / 中 / 高 | 已确认 `thinking` 会被拒绝（`ValueError: not supported for claude-opus-5`），档位取值待实测 |
| OpenAI o 系 / GPT-5 | `reasoning_effort: minimal/low/medium/high` | 最低 / 低 / 中 / 高 | 待实测；推理内容加密，通常拿不到文本 |

## 5. UI 方案（待实施）

**设置 → 模型能力**：在「上下文窗口」「视觉输入」旁新增「推理输出」行，作为该模型的默认值。

**输入框（会话内快捷）**：在 `ComposerCapabilities` 已有的能力菜单区加一个紧凑控件，默认显示「推理：跟随默认」，展开可选关 / 自动 / 低 / 中 / 高。

硬约束：

1. **只显示该端点认的控件**。DeepSeek 显示只读状态；Cerebras 不显示。
2. **强度影响延迟与费用**，控件旁给提示，不做「默默调高」。
3. **加密推理**（OpenAI o 系一类）开关有意义，但永远没有可读文本，文案不得承诺能看到内容。

## 6. 实施步骤与验收

1. 数据模型 + 设置页（含只读能力展示）。验收：字段可保存、随模型持久、快照包含该值。
2. 协议映射层 + 降级策略。验收：每个协议一组请求参数断言；未知世代不发参数。
3. 输入框快捷控件 + 会话级持久化。验收：会话覆盖生效且刷新不丢；无有效控件时不显示。
4. 各协议实测清单逐项打勾（见第 7 节）。

## 7. 各协议实测清单

- [ ] Gemini：`thinking_budget` 取 `-1` / `0` / 具体值的行为；`include_thoughts` 是否必需；与工具调用组合。
- [ ] DashScope `qwen3.8-max`：`enable_thinking` 开/关；思考模式与 function calling 是否可共存；配额恢复后执行。
- [ ] Anthropic 旧世代：`thinking` 预算档位与最小/最大限制。
- [ ] Anthropic `claude-opus-5`：`output_config.effort` 的合法取值与默认值。
- [ ] OpenAI 兼容 o 系（`OpenAI-Cat` / `gpt-5.6-terra`）：`reasoning_effort` 取值、加密推理下的事件形态。
- [ ] DeepSeek：作为对照基线，确认无需参数且默认输出推理。
- [ ] 通用：每档强度对首字延迟与用量的影响，记录到本文档。

## 8. 风险与降级

1. **Anthropic 世代分裂**：同一家不同世代的参数互斥。映射需按模型探测；探测失败时不发送该参数，并在 UI 标注「该模型不支持可控推理」。
2. **DashScope 思考模式与工具调用冲突**：不排除「开推理后工具不可用」。需要降级路径与明确提示，而不是让 Run 失败。
3. **参数不被支持导致 400**：首次对某模型使用某强度时，建议缓存探测结果；失败自动回退到「不发该参数」并提示一次。
4. **加密推理**：客户端永远拿不到文本，UI 需避免误导。

## 9. 开放问题

- 会话级强度是每会话独立，还是仅提供「跟随默认 / 关闭」两态？
- 全局默认策略：跟随模型默认，还是保守地把推理置于关闭状态？倾向跟随模型默认（保持与厂商行为一致）。
- 是否把推理写入会话历史：不建议。推理是过程材料，进上下文会污染后续请求，目前实现也只用于展示。

## 10. 附：本次定位过程的实测记录

- DeepSeek `deepseek-flash` / `deepseek-v4-pro`：原始 SSE 含 `reasoning_content`（542 / 225 字符），而经 `langchain-openai 1.4.1` 解析后 `additional_kwargs`、`response_metadata`、`content_blocks`、`model_dump()` 四处均无该字段 —— 这是建立 SSE 旁路的直接依据。
- 应用实际调用 DeepSeek 走 `responses` 协议，事件类型统计中出现 `response.reasoning_text.delta` 161 次、`reasoning_content` 0 次 —— 这是旁路必须同时支持两种线上格式的依据。
- Gemini `gemini-3.6-flash`：`thinking_budget=1024` + `include_thoughts=True` 时返回 `content_blocks: ['reasoning']`，字段为 `{"type":"reasoning","reasoning":"..."}`。
- `claude-opus-5`：传 `thinking={"type":"enabled","budget_tokens":1024}` 直接报错，要求改用自适应思考与 `output_config.effort`。
