# M0-4 Spike 报告：新闻源抓取 / 规范化 / 去重 / 失败隔离

| 项 | 值 |
|---|---|
| 日期 | 2026-11-21 |
| 状态 | 通过（4 个真实源全部成功；坏源隔离；去重注入测试通过） |
| 环境 | Windows 11 / Python 3.14.7 / aiohttp 3.14.5 / feedparser 6.0.14 |
| 脚本 | `spikes/m0_news_spike.py` |
| 结果文件 | `data/spike_m0_4_news.json`（已 gitignore） |
| 结论 | **量子位 + arXiv + Google AI 为主源；HF 官方不可达、镜像可用但偏旧，作为可选源** |

---

## 1. 问题与验收

M2 早报需要并发抓取多个源、统一结构、去重，并保证单源失败不影响整体。M0-4 验证：

1. 中文媒体 / 论文 / 公司博客至少 3 个源可抓取；
2. 统一规范化（标题、URL、摘要、发布时间、来源、类型）；
3. URL 与标题去重；
4. 单源失败隔离；
5. 时间窗内每源至少 1 条。

验收：**每源 ≥1 条；能去重；失败隔离**。

---

## 2. 源与可达性

| 源 | 类型 | 端点 | 结果 |
|---|---|---|---|
| 量子位 | 中文媒体 | `https://www.qbitai.com/feed` | ✅ 200 RSS（**必须带浏览器 UA**，否则 403） |
| arXiv cs.AI | 论文 | `https://export.arxiv.org/api/query?...` | ✅ 200 Atom，约 6.6s |
| Hugging Face Daily Papers | 论文 | 官方 API + `hf-mirror.com` fallback | ⚠️ 官方 8s 超时；镜像可用但数据偏旧 |
| Google AI Blog | 公司博客 | `https://blog.google/technology/ai/rss/` | ✅ 200 RSS |
| 坏源（测试用） | — | `https://invalid.example.invalid/rss` | ✅ 按预期 DNS 失败 |

被排除/不可达的候选：

- `https://huggingface.co/api/daily_papers`：当前网络连接超时（000）；
- Anthropic `rss.xml`：404；
- Google News RSS、雷锋网、虎嗅：连接失败；
- 量子位无浏览器 UA：403。

---

## 3. 实验结果

### 3.1 源状态（抓取/规范化）

| 源 | 状态 | fetched | normalized | fallback | 耗时 |
|---|---|---|---|---|---|
| 量子位 | ok | 10 | 10 | 否 | 0.13s |
| arXiv | ok | 10 | 10 | 否 | 6.60s |
| Hugging Face | ok | 10 | 10 | **是**（官方超时 → 镜像） | 9.06s |
| Google AI Blog | ok | 20 | 10 | 否 | 1.05s |
| 坏源 | error | 0 | 0 | 否 | 0.06s |

并发抓取总耗时约 **9.1s**（被 HF 官方超时拖慢；其余源并行完成）。

### 3.2 时间窗诊断（重要）

用保存的结果回算每个源在窗口内的条数：

| 源 | 48h 内 | 72h 内 |
|---|---|---|
| 量子位 | 10 | 10 |
| arXiv | 10 | 10 |
| Hugging Face | **0** | 5 |
| Google AI Blog | 2 | 3 |

结论：**HF 镜像的最新论文约在 3 天前**。若早报严格用 48h 窗口，HF 不能作为“每源至少 1 条”的必需源；应以 arXiv 为论文主源，HF 作为可选项/增强源。本次 spike 用 72h 窗口验证全链路。

### 3.3 去重

- 72h 窗口内 28 条，自然重复 **0**（4 个源内容互补）；
- 注入 3 条人为重复后，去重移除 **3 条**：
  - 1 条同 URL + `utm_source=spike`（URL 规范化后命中）；
  - 2 条同标题、不同 URL（标题指纹命中，含加空格/书名号/感叹号变体）。

去重规则：

1. **URL 规范化**：小写 scheme/host；去掉 `www.`；去 fragment；移除 `utm_*`/`spm`/`ref`/`fbclid` 等追踪参数；查询参数排序；arXiv `/abs/xxxx.xxxxxvN` 去版本号。
2. **标题指纹**：HTML 反转义、去标签、小写、去空白/标点/下划线；中文按字符保留。
3. 先按发布时间降序，再依次按 canonical URL、标题指纹去重（保留较新的一条）。

### 3.4 失败隔离

`asyncio.gather(..., return_exceptions=True)` + 每个源独立 try/except + 超时：

- 坏源 DNS 失败（0.06s），其余 4 源正常返回；
- HF 官方超时后自动切镜像，不影响其他源；
- 验收：**PASS**。

---

## 4. 关键发现

1. **中文 RSS 可能要求浏览器 UA**：量子位无 UA 返回 403；M2-1 的 source adapter 必须统一带 UA。
2. **HF 官方在本网络不可达，镜像可用但偏旧**：HF 不能作为唯一论文源；arXiv 必须保留。
3. **arXiv API 较慢（~6.6s）**：必须并发抓取 + 单源超时；不能串行。
4. **稀疏源与 48h 窗口冲突**：Google AI 20 条里只有 2 条在 48h 内；HF 为 0。早报需要“新闻 48h + 论文/博客 72h”或按源配置窗口。
5. **自然重复不一定出现**：跨源去重算法必须用注入测试验证；本次 28 条无自然重复，但注入 3 条全部被移除。
6. **规范化必须在入库前完成**：URL 追踪参数、HTML 标签、实体、空白、arXiv 版本号都会影响去重。
7. **失败隔离要覆盖双端点**：HF 的“官方 → 镜像”fallback 本身也是一层隔离；最终报告应记录 `fallback_used`。

---

## 5. 对 M2-1 / M2-2 的建议

1. **主源清单**：量子位（中文媒体）+ arXiv（论文）+ Google AI Blog（公司博客）；HF 作为可选增强源（镜像 + 72h 窗口）。
2. **并发抓取**：`asyncio.gather(return_exceptions=True)`；每源超时 10–20s；一个源失败只记录，不影响整体。
3. **UA**：统一浏览器 UA；中文 RSS 尤其需要。
4. **重试**：网络错误重试 1 次；解析错误不重试，记录并跳过。
5. **窗口**：新闻 48h；论文/博客可用 72h（按源配置），并在输出中标记 `window_hours`。
6. **去重**：canonical URL + 标题指纹；入库时保留 `canonical_url` 与 `title_key` 字段，方便后续唯一索引/幂等。
7. **入库字段**：`source, source_key, kind, title, url, canonical_url, title_key, summary, published_at, fetched_at, raw_id`。
8. **依赖**：`aiohttp` 已有；`feedparser` 需加入 `requirements.txt`（M2-1 实现时）。
9. **礼貌抓取**：arXiv 单次请求；如需多查询，遵守其 3 秒间隔建议。
10. **降级**：所有源都失败时，早报发简短兜底或跳过；不要编造新闻。

---

## 6. 已知限制

- 只测了 4 个真实源；X、更多中文媒体未测。
- 网络环境相关：HF 官方不可达、Google News 不可达；换网络/部署环境需重测。
- 未做内容级去重（同一事件不同标题）；当前只做 URL/标题。
- 未做正文抓取与摘要；summary 来自 feed 的 description。
- 未做持久化/缓存；重复运行会重新抓取。
- 72h 窗口是为了兼容 HF 镜像延迟；48h 才是早报目标窗口。

---

## 7. 复现方式

```bash
python spikes/m0_news_spike.py
# 严格 48h 窗口（HF 可能为 0，属预期）
python spikes/m0_news_spike.py --max-age-hours 48
```

预期最后一行：`结果: PASS`（72h 默认）。

---

## 8. 对后续任务的影响

- **M2-1** 直接复用本 spike 的 source adapter、规范化、canonical URL、标题指纹与失败隔离。
- **M2-2** 的新闻排序/摘要使用 M0-3 的 JSON 模式；输入就是本 spike 产出的规范化条目。
- **M0-5** 需要定稿源优先级与窗口策略（新闻 48h / 论文 72h；HF 可选）。
- **11 节依赖表**应把 HF 从“主源”降为“可选/镜像”，arXiv 为主论文源。

---

## 9. 变更记录

| 日期 | 变更 |
|---|---|
| 2026-11-21 | 初版：4 源抓取 + 规范化 + 去重 + 失败隔离通过；发现 HF 镜像偏旧、48h 窗口需按源配置 |
