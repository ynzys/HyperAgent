# HyperAgent 推理输出开关设计

Status: 推理读取与推理等级配置已实现；内置推理等级模板已持久化并支持编辑及从当前模板文件还原；Anthropic 公共思考参数已验证，限定 Claude 5.5 及更新型号；桌面/Web 与移动端均在前端运行期间按会话 ID 保持选择，尚未写入持久化会话字段。供应商模板参数仍须按第 7 节核验。2026-11-27。

本文件记录推理输出（reasoning / thinking）的读取链路、推理等级配置与各协议验证状态。当前代码事实优先于早期方案设想。

## 1. 结论摘要

- **读取侧已实现**：OpenAI 兼容（`chat_completions` 与 `responses`）走 SSE 旁路，Anthropic 与 Gemini 走内容块通道。收到的推理内容以 `assistant_reasoning` 事件进入 Run 时间线，并显示为 Chat 的「已思考」行。
- **推理等级配置已实现**：Profile 配置各协议可用的等级 ID、显示文案和请求参数；模型能力记录该模型的默认等级及排除项；Composer 提供会话内选择。
- **模板目录已实现**：12 个内置模板由 `backend/app/data/reasoning_templates.json` 提供，并同步到数据库；内置模板可修改，也可从当前模板文件还原。
- **没有内置的跨供应商等级映射**：等级参数由配置者按端点填写，运行时按当前协议验证等级，再将配置的参数传给模型客户端。`low`、`high` 等 ID 本身不自动转换成供应商参数。
- **选择状态的持久化边界**：新会话使用当前模型能力配置的默认等级；用户在会话中选择的等级在当前应用运行期间按会话保留。该选择尚未写入服务端会话数据，刷新或重启后会回到模型默认等级。

## 2. 现状：读取侧（已完成）

| 协议 | 线上推理形态 | 我们的通道 | 验证 |
| --- | --- | --- | --- |
| openai `chat_completions` | `choices[].delta.reasoning_content` | SSE 旁路（`backend/app/reasoning_tap.py`） | 实测抓到 934 字符 |
| openai `responses` | `{"type":"response.reasoning_text.delta","delta":"..."}` | SSE 旁路 | 实测抓到 618 字符 |
| anthropic | `content_block_delta` + `thinking_delta` | SSE 旁路捕获可读摘要，LangChain 内容块作为补充 | Claude Sonnet 5.5 配置 `display: summarized` 后已实测显示摘要；默认 omitted 时思考字段为空 |
| gemini | 内容块 `{"type":"reasoning","reasoning":"..."}` | langchain 内容块 | 形状已实测确认可读 |

旁路只读字节、不改写请求，解析失败只丢推理行，不影响正文与工具调用。同一推理若两条通道都能解析，旁路已捕获时抑制 langchain 侧，避免重复。

## 3. 当前数据模型与选择语义

Profile 中的 `ModelParameterConfig` 保存可选等级定义。每个定义包含 `id`、`label` 和 `parameters` 字典。`parameters` 的值可以是字符串、数字、布尔值、数组或对象，运行时将其作为模型客户端参数传入。

```json
{
  "id": "high",
  "label": "High",
  "parameters": { "reasoning_effort": "high" }
}
```

- OpenAI 兼容 Profile 分别按 `chat_completions` 和 `responses` 保存等级集合；其他协议使用 `reasoning_levels`。等级 ID 在各自协议集合内唯一。
- `ModelCapability`（`model_catalog` 中每个 Profile + model 一条）保存模型默认等级 `reasoning_level`、协议级默认值 `reasoning_levels_by_protocol`，以及相应排除项。模型默认必须引用该 Profile 协议中已配置、且未被排除的等级。
- 新会话未作选择时，Composer 显示并发送当前模型能力配置的默认等级。模型未配置等级时，显示「接口默认」。
- 用户在会话内选择某个等级后，当前 Run 用 `reasoning_level` 覆盖模型默认。选择「接口默认」时，客户端发送 `use_model_default: true`，服务端在该 Run 的能力快照中移除应用配置的模型默认值，让供应商接口采用默认行为。
- 桌面/Web 会话选择暂存在前端以会话 ID 为键的 `composerSessionStates` 中，移动端暂存在以会话 ID 为键的 `reasoningLevelOverrides` 中。切换到其他会话再切回时均保留；刷新页面或重启应用后不保留。数据库 `conversations` 当前没有推理等级字段。
- Run 创建时将本次生效的等级写入已有的 capability snapshot。运行中的配置编辑不会改写已入队 Run 的等级；Run 快照用于解释该次调用实际采用的配置。
- Run 摘要记录 `reasoning_event_count`，历史记录据此保留有思考事件的时间线，即使该 Run 没有工具调用。

## 4. 推理等级的参数传递

当前实现不在运行时按供应商名称把统一档位翻译成特定字段。配置的 `parameters` 会在 `_apply_reasoning_level` 中合并到模型请求选项，并由相应 LangChain 模型客户端处理。连接参数和模型选择等保留字段不能由推理等级覆盖。

| 配置场景 | 当前行为 |
| --- | --- |
| OpenAI 兼容 `chat_completions` / `responses` | 按所选协议读取对应等级定义；等级 ID 与请求参数分别配置。 |
| 其他协议 | 从 `reasoning_levels` 读取等级定义，并透传其 `parameters`。 |
| Gemini 公共参数 | Profile 的 `shared_parameters` 与各等级独立，所有等级及「接口默认」请求都会合并这些参数。同名项以公共参数为准；例如 `include_thoughts: true` 可统一请求返回思考摘要，而 `thinking_level` 仍由所选等级分别提供。 |
| Gemini「接口默认」 | 不发送已配置的 `thinking_level` 等等级参数，仍发送配置的 `shared_parameters`，由 Gemini 模型选择默认思考策略。 |
| Anthropic 公共思考参数 | Profile 的 `anthropic_shared_parameters` 独立保存 `thinking` JSON，对各推理等级及「接口默认」请求生效；等级仍分别设置 `output_config.effort`。公共参数在等级参数之后合并。 |
| Gemini / Claude 公共参数默认值 | 打开现有 Profile 时，如果缺少 Gemini 的 `include_thoughts` 或 Claude 的 `thinking`，设置页会预填当前默认值；已有值保留。保存供应商参数后写入 Profile。 |
| Anthropic 模型世代 | `thinking: {"type":"adaptive","display":"summarized"}` 仅发送给模型 ID 中版本为 5.5 及更新的 Claude 型号；更早型号不接收该公共 `thinking` 对象。等级中其他 `parameters` 仍按配置透传；旧世代的模型参数兼容性不在当前范围内。 |
| 内置模板 | 等级导入菜单提供 12 个程序内置模板，涵盖 DeepSeek、GPT、Qwen、Kimi、GLM、Gemini 和 Claude。Gemini 和 Claude 模板分别初始化 `include_thoughts: true` 与 `thinking: {"type":"adaptive","display":"summarized"}` 公共参数。完整定义位于 `backend/app/data/reasoning_templates.json`。 |
| DeepSeek 等 OpenAI 兼容端点 | 如端点支持 `reasoning_effort`，就在等级参数中配置该字段和值；`thinking`、`extra_body` 等特殊参数也须按端点文档自行配置，不会由等级名称自动补齐。 |
| 没有配置等级的模型 | 不显示推理等级选择器，运行时不添加推理等级参数。 |

例如 DeepSeek 某个档位可配置为 `{"reasoning_effort":"high"}`。这只是用户配置的参数示例，不代表应用会将所有供应商的 `high` 自动映射为该字段。

## 5. 当前 UI 行为

- **设置中的模型参数**：模型 Profile 编辑页的推理等级编辑器可从 12 个内置模板快速导入供应商等级和参数；Gemini / Claude 模板同时初始化对应公共参数。仍可保存自定义模板，或导入、导出等级 JSON。
- **Anthropic 思考显示**：Anthropic 公共参数默认预填 `thinking` JSON `{"type":"adaptive","display":"summarized"}`。这会请求可读思考摘要，不返回原始完整思维链。公共参数不随 `low`、`medium`、`high` 等等级重复配置。
- **模型能力中的默认等级**：在模型目录中选择默认等级，并可按模型排除不适用的等级。Composer 的初始值取所选模型、当前协议对应的默认等级。
- **聊天输入框**：仅在当前协议配置了推理等级时显示选择器。菜单含已配置等级和「接口默认」；桌面/Web 与移动端的选择状态在应用运行期间均按 conversation ID 保存，不因发送消息或切换会话而清空。
- **「接口默认」含义**：本次请求不使用 HyperAgent 在模型能力中设置的推理等级，交由供应商接口决定。它不是“模型默认等级”。
- **运行状态与推理事件**：Run 标题中的「思考中」表示 Run 正在运行且当前没有更具体的工具或审批状态，不证明模型已返回推理内容。只有收到 `assistant_reasoning` 事件，过程区域才有推理内容可显示。
- **能力边界**：当前等级选择器不提供通用的“关闭 / 自动 / token 预算”语义。这些行为只能通过配置适用于当前端点的具体请求参数实现。

## 5.1 内置模板与模型配置模板

推理等级模板库与模型配置模板库是两份独立目录。推理等级模板由 `backend/app/data/reasoning_templates.json` 定义；模型连接预设由 `backend/app/data/model_configuration_templates.json` 定义。模型配置模板可通过 `reasoning_template_id` 绑定推理等级模板，绑定在新连接应用时按供应商和请求协议检查。绑定不存在或协议不兼容时，设置页拒绝应用；模板参数没有按供应商名称自动翻译。

Store 初始化时将缺少的内置定义写入数据库，并用当前文件刷新未修改的内置定义。用户修改的内置推理模板会保留数据库覆盖，模板管理器的“还原为当前预设”会从当前模板文件覆盖该项并清除修改标记。模型配置模板目前采用相同的文件与数据库同步策略，但没有单独的还原按钮。应用模板只生成新的连接草稿，之后更新模板目录不会回写已有 Profile。

Qwen Chat Completions 与 Responses 内置推理模板分别含七个等级。Chat Completions 参数为 `reasoning_effort`，Responses 参数为 `reasoning.effort`。这些参数在应用中按模板透传。DashScope 对 `qwen3.8-max` 的 `enable_thinking`、思考预算及工具调用组合仍需按第 7 节实测，不能据七档名称推定供应商已支持这些参数。

## 6. 实施状态与验收

1. **等级定义与模型默认配置：已实现。** 配置保存在 Profile 和 `model_catalog`，按协议选择等级集合与默认值。
2. **请求参数应用与 Run 快照：已实现。** 已选等级需存在于当前 Profile 协议配置且未被模型排除；参数在运行时透传并进入 Run 能力快照。
3. **会话选择：已实现。** 桌面/Web 与移动端的新会话从模型能力默认值开始；会话内选择跨会话导航保留。刷新或重启后恢复模型默认值，尚无服务端持久化。
4. **供应商实测：部分完成。** 自动化测试覆盖配置校验、协议隔离、默认值/覆盖值和请求参数应用；真实供应商对每种模型、协议及工具调用组合的兼容性仍按第 7 节验证。

## 7. 各协议实测清单

- [ ] Gemini：`thinking_budget` 取 `-1` / `0` / 具体值的行为；`include_thoughts` 是否必需；与工具调用组合。
- [ ] DashScope `qwen3.8-max`：核对推理模板中 `reasoning_effort` 七档与该端点实际支持的参数；另核对 `enable_thinking` 开/关、思考模式与 function calling 是否可共存；配额恢复后执行。
- [x] Anthropic Claude 5.5：公共 `thinking.display=summarized` 返回可读思考摘要；各推理等级继续通过 `output_config.effort` 设置强度。
- [ ] Anthropic 5.5 以前的模型：当前不发送公共 adaptive `thinking` 参数；等级中其他 `parameters` 仍按配置透传，需由调用者确认与旧型号兼容。手动思考预算不在当前范围内。
- [ ] Anthropic 其他 5.5+ 型号：逐一核对 `output_config.effort` 的支持等级与默认值。
- [ ] OpenAI 兼容 o 系（`OpenAI-Cat` / `gpt-5.6-terra`）：按具体模型核对 `reasoning_effort` 合法值、与工具调用的兼容性及加密推理下的事件形态。
- [ ] DeepSeek：核对接口默认行为及配置 `reasoning_effort` 等级参数后的行为，覆盖所用请求协议和工具调用。
- [ ] 通用：每档强度对首字延迟与用量的影响，记录到本文档。

## 8. 风险与降级

1. **供应商参数差异**：应用按配置透传参数，不探测参数支持情况，也不自动转换供应商字段。参数不支持时由供应商或客户端报错，Run 可能失败；需要在 Profile 中按模型和协议配置并验证。
2. **模型世代差异**：同一供应商不同模型可能接受不同参数。模板按供应商和请求协议筛选，但不能保证供应商内所有模型通用。
3. **模型默认与接口默认不同**：用户选择「接口默认」会绕过 HyperAgent 配置的模型默认等级；名称和说明须保持区分。
4. **会话选择仅驻留内存**：关闭或刷新应用会丢失用户在会话中选择的覆盖值，并回到模型默认等级。若产品要求跨重启保留，需要增加会话级持久化合同。
5. **加密推理**：部分模型即使执行推理也不提供可读文本，UI 不应承诺一定显示推理内容。

## 9. 后续决策

- 如需刷新或重启后仍保留会话选择，需决定把强度写入 Conversation 数据/API，还是采用其他持久化方式。当前实现只保证应用运行期间的会话切换记忆。
- 是否按各供应商增加真实 API 集成测试，继续按第 7 节清单评估。
- 不把推理正文写入后续模型上下文。推理是过程材料，目前只用于 UI 展示，并按既有策略回收。

## 10. 附：本次定位过程的实测记录

- DeepSeek `deepseek-flash` / `deepseek-v4-pro`：原始 SSE 含 `reasoning_content`（542 / 225 字符），而经 `langchain-openai 1.4.1` 解析后 `additional_kwargs`、`response_metadata`、`content_blocks`、`model_dump()` 四处均无该字段 —— 这是建立 SSE 旁路的直接依据。
- 应用实际调用 DeepSeek 走 `responses` 协议，事件类型统计中出现 `response.reasoning_text.delta` 161 次、`reasoning_content` 0 次 —— 这是旁路必须同时支持两种线上格式的依据。
- Gemini `gemini-3.6-flash`：`thinking_budget=1024` + `include_thoughts=True` 时返回 `content_blocks: ['reasoning']`，字段为 `{"type":"reasoning","reasoning":"..."}`。
- `claude-opus-5`：传 `thinking={"type":"enabled","budget_tokens":1024}` 直接报错，要求改用自适应思考与 `output_config.effort`。
- Claude Sonnet 5.5：最近一次 Run 有 reasoning token 用量，但默认 `thinking.display` 为 `omitted`，SSE 中 `thinking_delta` 的文本为空。改为公共参数 `{"type":"adaptive","display":"summarized"}` 后，思考摘要流式显示成功。
