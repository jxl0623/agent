# M0-3 Spike 报告：yyapi 结构化 JSON 输出

| 项 | 值 |
|---|---|
| 日期 | 2026-11-21 |
| 状态 | 通过（最终 prompt：news 10/10，memory 3/3） |
| 环境 | Python 3.14.7 / openai 3.52.0 / pydantic 2.14.3 |
| 模型 | `claude-sonnet-5` @ `https://www.yyapi.cloud/v1` |
| 脚本 | `spikes/m0_json_spike.py` |
| 结果文件 | `data/spike_m0_3_results.json`（已 gitignore） |
| 结论 | **`response_format=json_object` 可用，但不保证字段接地；必须 JSON 解析 + Pydantic schema + 输入接地校验 + 一次修复重试** |

---

## 1. 问题与验收

M1 的记忆抽取、M2 的新闻排序/摘要都要求模型输出可程序解析的 JSON。需要验证：

1. yyapi 是否支持 `response_format={"type":"json_object"}`；
2. 10 次调用中首次解析 + schema 校验通过率；
3. 模型是否严格使用输入候选（不编造标题/URL/来源）；
4. 失败重试一次后能否恢复；
5. 延迟与 token 成本。

验收：**10 次调用 ≥9 次可解析并通过 schema**。

---

## 2. 实验设计

### 2.1 任务 A：新闻排序 + 中文摘要（10 次）

- 每次给 6 条候选新闻（3 组 fixture 轮换），要求选出 3 条、写摘要与推荐理由；
- 严格 schema（Pydantic，`extra="forbid"`）：
  - `items` 恰好 3 条；
  - `title/source/url` 必须与候选**逐字一致**；
  - `summary` 20–200 字，`why` 5–200 字；
  - URL 不得重复。
- 接地校验：输出 URL 必须存在于候选集合，title/source 必须与候选完全匹配。

### 2.2 任务 B：记忆抽取（3 次）

- 给一段带消息 id 的中文对话，要求抽取 1–5 条用户事实；
- schema：`kind ∈ {fact, profile, relationship, self}`、`importance ∈ [0,1]`、`source_message_id` 必须是用户消息 id；
- 接地校验：`source_message_id` 必须属于用户消息；本任务禁止 `self`（self 只用于助手自身）。

### 2.3 调用策略

- `temperature=0.2`，news `max_tokens=1200`，memory `max_tokens=900`；
- 开启 `response_format={"type":"json_object"}`；
- 首次失败后做 **一次修复重试**：把错误、上次输出和 JSON 形状回传；
- 客户端 `max_retries=0`，避免 SDK 隐式重试影响统计。

---

## 3. 结果

### 3.1 第一轮（候选行格式有歧义）

候选以 `1. [Anthropic] 标题` 的形式给出。结果：

| 指标 | 结果 |
|---|---|
| news 首次通过 | **3/10** |
| news 重试后通过 | **5/10** |
| memory 首次/重试后 | 3/3 / 3/3（但有 `kind=self` 语义错误） |

主要失败模式：

| 失败 | 例子 |
|---|---|
| `source` 被写成 `[来源] 标题` | `"[Anthropic] Claude 推出跨会话记忆与项目空间"` |
| `source` 保留了方括号 | `"[量子位]"` |
| `title` 删掉了空格 | `"视觉语言模型的OCR评测"` ≠ `"视觉语言模型的 OCR 评测"` |

结论：**JSON 语法没问题，问题在“字段边界”歧义**。`[source] title` 这种自然语言排版会让模型把整行当成一个字段。

### 3.2 修复方式

1. 候选条目改为**每行一个 JSON 对象**：
   ```json
   {"source":"Anthropic","title":"...","snippet":"...","url":"..."}
   ```
2. 明确规则：
   - `source` 只填来源名称，不带方括号/标题/URL；
   - `title` 只填标题，保留空格与标点；
   - `url` 只填 URL。
3. 修复重试时同样强调字段边界。

### 3.3 第二轮（最终结果）

| 指标 | 结果 |
|---|---|
| news 首次通过 | **10/10** |
| news 重试后通过 | **10/10** |
| memory 首次/重试后 | **3/3 / 3/3** |
| 平均延迟 | **2.86s**（news 2.35–4.95s；memory 1.33–1.61s） |
| 总 token（13 次） | **74,513**（prompt 70,838 / completion 3,675） |

> token 统计带有服务商侧固定开销（同一简短 prompt 也约 4.8k prompt tokens），不能按输入字数直接估算成本。

验收：**PASS（10/10 ≥ 9/10）**。

---

## 4. 关键发现

1. **`response_format=json_object` 可用**：yyapi 接受该参数，没有报错。
2. **JSON 模式不阻止代码块**：模型仍返回 ```` ```json ... ``` ````。解析器必须：
   - 先剥离 markdown 代码块；
   - 再取第一个 `{` 到最后一个 `}`；
   - 最后 `json.loads`。
3. **JSON 模式不保证接地**：语法合法 ≠ 字段来自输入。必须做 URL/标题/来源与候选集合的逐字校验；否则会把 `[来源] 标题` 当成 `source`。
4. **输入格式比“请输出 JSON”更重要**：候选用 JSON 对象逐行给出后，首次通过率从 3/10 提升到 10/10；不需要改模型或加更多重试。
5. **严格 schema 有价值**：`extra="forbid"`、精确条数、字段长度、URL 唯一性、来源 id 校验，能提前拦住脏数据。
6. **一次修复重试有效**：第一轮 7 次失败中，2 次经重试通过（5/10）；但修复 prompt 不如从源头消除歧义。
7. **语义校验不能只靠 schema**：第一轮 memory 把用户事实标成 `kind=self`，schema 合法但语义错误。最终在 prompt 和校验器里禁止用户事实使用 `self`。
8. **摘要仍可能有软性推断**：字段接地已校验，但摘要里的评价性语句（如“显著增强持续学习能力”）未被自动检测；M2 需要人工/LLM judge 抽检。

---

## 5. 对 M1-4 / M2-2 的建议

1. **统一调用模板**：
   - `temperature=0.2`；
   - `response_format={"type":"json_object"}`；
   - 明确“只输出 JSON、不要代码块、不要解释”。
2. **解析层**：剥离代码块 → 取 JSON 对象 → `json.loads` → Pydantic 校验；不要用正则逐字段抓取。
3. **接地层**：新闻校验 URL/标题/来源必须在候选集合；记忆校验 `source_message_id` 必须属于用户消息。
4. **修复重试**：只重试 1 次，回传错误 + 上次输出 + schema；仍失败则降级（跳过该条/发简短兜底），不无限重试。
5. **候选格式**：一律用 JSON 对象或明确的 `key: value` 行；不要用 `[source] title` 这类歧义排版。
6. **记忆 kind**：本任务只抽用户事实，禁止 `self`；`self` 留给助手的自我状态/项目。
7. **记录指标**：每次调用记录延迟、prompt/completion tokens、是否首次通过、是否重试；便于成本与稳定性复盘。
8. **schema 版本化**：提示词模板与 Pydantic 模型同版本；改字段时同步更新修复提示。

---

## 6. 已知限制

- 全部为虚构 fixture，未接真实新闻源；标题/URL 真实感有限。
- 只测了 `claude-sonnet-5` 一个模型/供应商；换模型需重跑。
- 10 次样本较小；95% 置信区间很宽，不能外推为长期成功率。
- 未测试 `response_format={"type":"json_schema"}`（若 yyapi 支持，可进一步约束）。
- 摘要的事实一致性只做了人工 spot check，没有自动 judge。
- 未测试并发/限流下的稳定性。

---

## 7. 复现方式

```bash
python spikes/m0_json_spike.py
# 对照：不传 response_format
python spikes/m0_json_spike.py --no-json-mode
```

预期最后一行：`验收 ...: PASS`。

---

## 8. 对后续任务的影响

- **M1-4** 的记忆抽取可直接复用本 spike 的 schema 与重试逻辑。
- **M2-2** 的新闻排序/摘要采用“JSON 候选对象 + 接地校验”，并在 M0-5 定稿时写成模板。
- **M4** 的可靠性需要把“首次通过率/重试率/延迟/token”纳入指标。
- **M0-5** 可以把本报告的解析/校验/重试三段式写进 `providers/llm.py` 的统一接口。

---

## 9. 变更记录

| 日期 | 变更 |
|---|---|
| 2026-11-21 | 初版：第一轮 3/10 暴露字段边界歧义；候选改 JSON 后 10/10 + memory 3/3，验收通过 |
