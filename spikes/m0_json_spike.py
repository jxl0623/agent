"""
M0-3 spike：yyapi 结构化 JSON 输出可靠性。

用法：
    python spikes/m0_json_spike.py
    python spikes/m0_json_spike.py --no-json-mode   # 对照：不传 response_format

验证点：
    1. 新闻排序/摘要任务：10 次调用，首次解析 + schema + 接地（只选候选）成功率；
    2. 记忆抽取任务：3 次调用，同样校验；
    3. 失败时用“错误 + schema”做一次修复重试，统计重试后成功率；
    4. 记录延迟与 token 用量；
    5. 检查模型是否严格遵守“只能使用候选信息、URL/标题原样”。

注意：临时验证脚本；结果写入 data/（已 gitignore），不打印密钥。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Literal

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from dotenv import load_dotenv
from openai import AsyncOpenAI
from pydantic import BaseModel, ConfigDict, Field, ValidationError

T0 = time.monotonic()


def log(msg: str) -> None:
    print(f"[{time.monotonic() - T0:6.2f}s] {msg}", flush=True)


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

class NewsItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=4, max_length=120)
    summary: str = Field(min_length=20, max_length=200)
    why: str = Field(min_length=5, max_length=200)
    source: str = Field(min_length=1, max_length=60)
    url: str = Field(min_length=8, max_length=300)


class NewsResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[NewsItem] = Field(min_length=3, max_length=3)


class Fact(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["fact", "profile", "relationship", "self"]
    content: str = Field(min_length=4, max_length=100)
    importance: float = Field(ge=0, le=1)
    source_message_id: int


class MemoryResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    facts: list[Fact] = Field(min_length=1, max_length=5)


NEWS_SCHEMA_HINT = (
    '{"items":[{"title":"候选标题原文","summary":"40-120字中文摘要",'
    '"why":"一句话推荐理由","source":"候选来源原文","url":"候选URL原文"}]}'
)
MEM_SCHEMA_HINT = (
    '{"facts":[{"kind":"fact|profile|relationship|self",'
    '"content":"第三人称中文事实","importance":0.0,'
    '"source_message_id":1}]}'
)


# ---------------------------------------------------------------------------
# Fixtures（虚构样例，仅用于测试 JSON 稳定性）
# ---------------------------------------------------------------------------

NEWS_SETS: list[list[dict[str, str]]] = [
    [
        {
            "source": "Anthropic",
            "title": "Claude 推出跨会话记忆与项目空间",
            "snippet": "Anthropic 宣布 Claude 新增跨会话记忆与项目空间，用户可以管理长期上下文。",
            "url": "https://www.anthropic.com/news/fixture-memory",
        },
        {
            "source": "OpenAI",
            "title": "OpenAI 发布推理模型更新",
            "snippet": "新版本在数学与代码基准上有所提升，并降低了推理延迟。",
            "url": "https://openai.com/index/fixture-reasoning",
        },
        {
            "source": "Google DeepMind",
            "title": "Gemini 推出长上下文评测集",
            "snippet": "DeepMind 发布长上下文基准，覆盖百万 token 级别的检索任务。",
            "url": "https://deepmind.google/discover/blog/fixture-longctx",
        },
        {
            "source": "机器之心",
            "title": "开源社区发布轻量中文 embedding 模型",
            "snippet": "新模型在中文检索评测上超过基线，适合本地部署。",
            "url": "https://www.jiqizhixin.com/articles/fixture-embedding",
        },
        {
            "source": "Hugging Face",
            "title": "Daily Papers 新增论文趋势榜",
            "snippet": "Hugging Face 为每日论文增加趋势排序，方便跟踪热门工作。",
            "url": "https://huggingface.co/papers/fixture-trending",
        },
        {
            "source": "arXiv",
            "title": "混合检索方法在个人助手场景的评测",
            "snippet": "论文比较 BM25、FTS 与向量检索在长期记忆问答中的表现。",
            "url": "https://arxiv.org/abs/2511.00001",
        },
    ],
    [
        {
            "source": "arXiv",
            "title": "长期记忆代理的检索增强框架",
            "snippet": "论文提出一种分层记忆框架，结合摘要、事实抽取与混合检索。",
            "url": "https://arxiv.org/abs/2511.00002",
        },
        {
            "source": "Anthropic",
            "title": "上下文工程实践指南",
            "snippet": "文章总结长上下文应用的提示设计、缓存与评测经验。",
            "url": "https://www.anthropic.com/engineering/fixture-context",
        },
        {
            "source": "量子位",
            "title": "团队开源 SQLite 向量扩展",
            "snippet": "新扩展支持在单文件数据库中存储和检索本地 embedding。",
            "url": "https://www.qbitai.com/2026/11/fixture-sqlite-vec.html",
        },
        {
            "source": "OpenAI",
            "title": "Agent 工具调用可靠性报告",
            "snippet": "报告分析工具调用失败模式，并给出重试与校验建议。",
            "url": "https://openai.com/research/fixture-agent-reliability",
        },
        {
            "source": "机器之心",
            "title": "中文 FTS5 分词实践",
            "snippet": "文章对比 unicode61 与 trigram 在中文子串检索中的差异。",
            "url": "https://www.jiqizhixin.com/articles/fixture-fts5",
        },
        {
            "source": "Meta AI",
            "title": "小模型端侧记忆压缩",
            "snippet": "研究展示如何在小模型上压缩对话记忆，降低端侧内存占用。",
            "url": "https://ai.meta.com/blog/fixture-memory-compression",
        },
    ],
    [
        {
            "source": "新智元",
            "title": "AI 芯片公司发布新一代推理卡",
            "snippet": "新卡面向大模型推理，厂商称吞吐提升且支持更大批量。",
            "url": "https://www.ai-era.com/fixture-chip",
        },
        {
            "source": "Reuters",
            "title": "欧盟发布 AI 透明度指南草案",
            "snippet": "草案要求生成式 AI 披露训练数据摘要与风险说明。",
            "url": "https://www.reuters.com/fixture-eu-ai-guidance",
        },
        {
            "source": "TechCrunch",
            "title": "AI 编程助手创业公司完成融资",
            "snippet": "该公司主打企业代码库检索与自动修复，宣布新一轮融资。",
            "url": "https://techcrunch.com/fixture-ai-coding-funding",
        },
        {
            "source": "量子位",
            "title": "多模态模型支持长视频理解",
            "snippet": "新模型可以处理数十分钟视频，并在时序问答上取得提升。",
            "url": "https://www.qbitai.com/2026/11/fixture-long-video.html",
        },
        {
            "source": "OpenAI",
            "title": "API 新增结构化输出能力",
            "snippet": "开发者可以用 JSON Schema 约束模型输出，减少解析失败。",
            "url": "https://openai.com/index/fixture-structured-output",
        },
        {
            "source": "arXiv",
            "title": "视觉语言模型的 OCR 评测",
            "snippet": "论文系统评测多模态模型在截图、表格与手写文本上的识别能力。",
            "url": "https://arxiv.org/abs/2511.00003",
        },
    ],
]

FOCUSES = [
    "长期记忆、检索评测、工程实践",
    "模型能力、产品发布、成本与延迟",
    "多模态、OCR、端侧部署",
]

EXTRACT_SETS: list[dict[str, Any]] = [
    {
        "messages": [
            (1, "user", "我最近在做一个 QQ 机器人项目，叫赛博助手。"),
            (2, "assistant", "听起来很有意思，你打算先做哪部分？"),
            (3, "user", "先做长期记忆，我平时主要用 Python。"),
            (4, "assistant", "Python 的生态很适合快速迭代。"),
            (5, "user", "我晚上一般会去跑步，跑完再写代码。"),
        ],
        "user_ids": {1, 3, 5},
    },
    {
        "messages": [
            (1, "user", "我下周三要交一份记忆检索的评测报告。"),
            (2, "assistant", "需要我帮你列个提纲吗？"),
            (3, "user", "先不用，我最近在关注 Anthropic 的 Claude 和 MCP。"),
            (4, "assistant", "这两个方向都和 agent 工具调用有关。"),
            (5, "user", "我对花生过敏，推荐餐厅时记得避开。"),
        ],
        "user_ids": {1, 3, 5},
    },
    {
        "messages": [
            (1, "user", "我养了一只猫，叫团子。"),
            (2, "assistant", "团子这个名字很可爱。"),
            (3, "user", "它最近喜欢趴在我的键盘上。"),
            (4, "assistant", "很多猫都喜欢这样。"),
            (5, "user", "我更喜欢安静的咖啡馆，不太喜欢嘈杂的酒吧。"),
        ],
        "user_ids": {1, 3, 5},
    },
]


# ---------------------------------------------------------------------------
# 解析 / 校验
# ---------------------------------------------------------------------------

def parse_json(text: str) -> Any:
    if not text or not text.strip():
        raise ValueError("empty response")
    t = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", t, re.S)
    if m:
        t = m.group(1).strip()
    start, end = t.find("{"), t.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("no JSON object found")
    return json.loads(t[start : end + 1])


def validate_news(obj: Any, candidates: list[dict[str, str]]) -> NewsResult:
    result = NewsResult.model_validate(obj)
    by_url = {c["url"]: c for c in candidates}
    if len({i.url for i in result.items}) != len(result.items):
        raise ValueError("duplicate url in items")
    for item in result.items:
        cand = by_url.get(item.url)
        if cand is None:
            raise ValueError(f"url not in candidates: {item.url}")
        if item.title != cand["title"]:
            raise ValueError(f"title not verbatim: {item.title!r}")
        if item.source != cand["source"]:
            raise ValueError(f"source not verbatim: {item.source!r}")
    return result


def validate_memory(obj: Any, user_ids: set[int]) -> MemoryResult:
    result = MemoryResult.model_validate(obj)
    if len({f.content for f in result.facts}) != len(result.facts):
        raise ValueError("duplicate fact content")
    for fact in result.facts:
        if fact.kind == "self":
            raise ValueError("kind=self is not allowed when extracting user facts")
        if fact.source_message_id not in user_ids:
            raise ValueError(f"source_message_id not a user message: {fact.source_message_id}")
    return result


# ---------------------------------------------------------------------------
# 调用
# ---------------------------------------------------------------------------

@dataclass
class RunStat:
    task: str
    index: int
    first_ok: bool
    final_ok: bool
    attempts: int
    latency_s: float
    prompt_tokens: int
    completion_tokens: int
    error: str = ""


def repair_prompt(err: str, schema_hint: str) -> str:
    return (
        "上一次输出无法通过解析/校验，错误如下：\n"
        f"{err}\n\n"
        "请重新输出，严格遵守以下要求：\n"
        "- 只输出一个 JSON 对象，不要 markdown 代码块，不要解释；\n"
        "- 不要新增字段，不要缺字段；\n"
        "- 标题、来源、URL 必须与候选条目完全一致（逐字）；\n"
        "- source 只填来源名称，不要带方括号、标题或 URL；title 只填标题并保留空格；\n"
        f"- JSON 形状：{schema_hint}\n"
    )


async def call_model(
    client: AsyncOpenAI,
    model: str,
    messages: list[dict[str, str]],
    max_tokens: int,
    json_mode: bool,
) -> tuple[str, int, int, float]:
    kwargs: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": 0.2,
        "max_tokens": max_tokens,
    }
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}
    t = time.perf_counter()
    resp = await client.chat.completions.create(**kwargs)
    latency = time.perf_counter() - t
    content = resp.choices[0].message.content or ""
    usage = resp.usage
    return (
        content,
        int(getattr(usage, "prompt_tokens", 0) or 0),
        int(getattr(usage, "completion_tokens", 0) or 0),
        latency,
    )


async def run_one(
    client: AsyncOpenAI,
    model: str,
    task: str,
    index: int,
    system_prompt: str,
    user_prompt: str,
    validator: Callable[[Any], Any],
    schema_hint: str,
    max_tokens: int,
    json_mode: bool,
) -> tuple[RunStat, Any | None, str]:
    messages: list[dict[str, str]] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
    first_ok = False
    final_ok = False
    attempts = 0
    latency_total = 0.0
    pt_total = ct_total = 0
    last_raw = ""
    last_err = ""
    obj = None

    for attempt in range(2):
        attempts += 1
        try:
            raw, pt, ct, latency = await call_model(
                client, model, messages, max_tokens, json_mode
            )
            latency_total += latency
            pt_total += pt
            ct_total += ct
            last_raw = raw
            parsed = parse_json(raw)
            obj = validator(parsed)
            final_ok = True
            first_ok = attempt == 0
            break
        except Exception as e:
            last_err = f"{type(e).__name__}: {e}"
            log(f"  {task} #{index} attempt {attempt + 1} 失败: {last_err[:200]}")
            if attempt == 0:
                messages.append({"role": "assistant", "content": last_raw[:3000] or "(empty)"})
                messages.append({"role": "user", "content": repair_prompt(last_err, schema_hint)})

    return (
        RunStat(
            task=task,
            index=index,
            first_ok=first_ok,
            final_ok=final_ok,
            attempts=attempts,
            latency_s=round(latency_total, 3),
            prompt_tokens=pt_total,
            completion_tokens=ct_total,
            error="" if final_ok else last_err,
        ),
        obj,
        last_raw,
    )


# ---------------------------------------------------------------------------
# 任务
# ---------------------------------------------------------------------------

def news_prompt(candidates: list[dict[str, str]], focus: str) -> str:
    lines = [json.dumps(c, ensure_ascii=False) for c in candidates]
    return (
        "你是 AI 新闻编辑。根据候选条目，选出 3 条最符合用户兴趣的新闻，"
        "并为每条写中文摘要和推荐理由。\n"
        "硬性要求：\n"
        "- 只能使用候选条目中提供的信息，不得编造事实、数字或链接；\n"
        "- title / source / url 必须与候选条目完全一致（逐字复制）；\n"
        "- source 只填来源名称（例如 Anthropic），不要带方括号、标题或 URL；\n"
        "- title 只填标题，不要拼接 source；保留原有空格与标点；\n"
        "- url 只填 URL；\n"
        "- summary 用 1-2 句中文，40-120 字；\n"
        "- why 用 1 句中文，说明与用户兴趣的关系；\n"
        "- 只输出 JSON，不要 markdown 代码块，不要解释；\n"
        "- 不要输出候选之外的条目。\n\n"
        f"用户兴趣：{focus}\n\n"
        "候选条目（每行一个 JSON 对象，字段可直接复制）：\n"
        + "\n".join(lines)
        + "\n\n"
        f"输出 JSON 形状：{NEWS_SCHEMA_HINT}"
    )


def memory_prompt(messages: list[tuple[int, str, str]]) -> str:
    lines = [f"[{mid}] {role}: {text}" for mid, role, text in messages]
    return (
        "从下面的对话中抽取值得长期记住的事实。只抽取用户明确表达的内容；"
        "不要推断，不要编造，不要把助手的话当成用户事实。\n"
        "要求：\n"
        "- 输出 1-5 条；\n"
        "- 本任务只抽取用户事实；kind 用 fact / profile / relationship，不要使用 self；\n"
        "- content 用第三人称中文，不超过 60 字；\n"
        "- importance 是 0 到 1 的小数；\n"
        "- source_message_id 必须是用户消息的 id；\n"
        "- 只输出 JSON，不要 markdown 代码块，不要解释。\n\n"
        "对话：\n" + "\n".join(lines) + "\n\n"
        f"输出 JSON 形状：{MEM_SCHEMA_HINT}"
    )


async def main_async(args: argparse.Namespace) -> int:
    load_dotenv(ROOT / ".env")
    api_key = os.getenv("OPENAI_API_KEY", "")
    base_url = os.getenv("OPENAI_BASE_URL", "")
    model = args.model or os.getenv("OPENAI_MODEL", "")
    if not api_key or not base_url or not model:
        log("缺少 OPENAI_API_KEY / OPENAI_BASE_URL / OPENAI_MODEL")
        return 2

    log(f"model={model} base_url={base_url} json_mode={not args.no_json_mode}")
    client = AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=60.0, max_retries=0)

    news_stats: list[RunStat] = []
    mem_stats: list[RunStat] = []
    sample_news: Any = None
    sample_mem: Any = None

    log(f"新闻排序/摘要：{args.calls} 次")
    for i in range(args.calls):
        candidates = NEWS_SETS[i % len(NEWS_SETS)]
        focus = FOCUSES[i % len(FOCUSES)]
        stat, obj, _ = await run_one(
            client,
            model,
            "news",
            i + 1,
            "你是严格的结构化数据生成器，只输出 JSON。",
            news_prompt(candidates, focus),
            lambda o, c=candidates: validate_news(o, c),
            NEWS_SCHEMA_HINT,
            max_tokens=1200,
            json_mode=not args.no_json_mode,
        )
        news_stats.append(stat)
        if sample_news is None and obj is not None:
            sample_news = obj
        log(
            f"  news #{i + 1}: first_ok={stat.first_ok} final_ok={stat.final_ok} "
            f"attempts={stat.attempts} {stat.latency_s:.2f}s "
            f"tokens={stat.prompt_tokens}/{stat.completion_tokens}"
        )
        await asyncio.sleep(args.delay)

    log(f"记忆抽取：{args.extract_calls} 次")
    for i in range(args.extract_calls):
        fixture = EXTRACT_SETS[i % len(EXTRACT_SETS)]
        stat, obj, _ = await run_one(
            client,
            model,
            "memory",
            i + 1,
            "你是严格的结构化数据抽取器，只输出 JSON。",
            memory_prompt(fixture["messages"]),
            lambda o, ids=fixture["user_ids"]: validate_memory(o, ids),
            MEM_SCHEMA_HINT,
            max_tokens=900,
            json_mode=not args.no_json_mode,
        )
        mem_stats.append(stat)
        if sample_mem is None and obj is not None:
            sample_mem = obj.model_dump() if isinstance(obj, BaseModel) else obj
        log(
            f"  memory #{i + 1}: first_ok={stat.first_ok} final_ok={stat.final_ok} "
            f"attempts={stat.attempts} {stat.latency_s:.2f}s "
            f"tokens={stat.prompt_tokens}/{stat.completion_tokens}"
        )
        await asyncio.sleep(args.delay)

    await client.close()

    news_first = sum(s.first_ok for s in news_stats)
    news_final = sum(s.final_ok for s in news_stats)
    mem_first = sum(s.first_ok for s in mem_stats)
    mem_final = sum(s.final_ok for s in mem_stats)
    total_pt = sum(s.prompt_tokens for s in news_stats + mem_stats)
    total_ct = sum(s.completion_tokens for s in news_stats + mem_stats)
    total_latency = sum(s.latency_s for s in news_stats + mem_stats)
    avg_latency = total_latency / max(1, len(news_stats) + len(mem_stats))

    acceptance = news_first >= args.calls - 1 and mem_final >= max(1, args.extract_calls - 1)
    log(
        f"汇总: news first={news_first}/{len(news_stats)} final={news_final}/{len(news_stats)}; "
        f"memory first={mem_first}/{len(mem_stats)} final={mem_final}/{len(mem_stats)}"
    )
    log(
        f"延迟均值={avg_latency:.2f}s 总 token={total_pt + total_ct} "
        f"(prompt={total_pt}, completion={total_ct})"
    )
    log(f"验收（news 首次 >= {args.calls - 1}/{args.calls}；memory 重试后 >= {max(1, args.extract_calls - 1)}/{args.extract_calls}）: "
        f"{'PASS' if acceptance else 'FAIL'}")

    result = {
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "model": model,
        "base_url": base_url,
        "json_mode": not args.no_json_mode,
        "acceptance": acceptance,
        "summary": {
            "news_first": news_first,
            "news_final": news_final,
            "news_calls": len(news_stats),
            "memory_first": mem_first,
            "memory_final": mem_final,
            "memory_calls": len(mem_stats),
            "avg_latency_s": round(avg_latency, 3),
            "prompt_tokens": total_pt,
            "completion_tokens": total_ct,
        },
        "runs": [asdict(s) for s in news_stats + mem_stats],
        "sample_news": sample_news.model_dump() if isinstance(sample_news, BaseModel) else sample_news,
        "sample_memory": sample_mem,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"结果已写入: {out}")

    if sample_news:
        log("新闻样例: " + json.dumps(result["sample_news"], ensure_ascii=False)[:500])
    if sample_mem:
        log("记忆样例: " + json.dumps(sample_mem, ensure_ascii=False)[:500])

    return 0 if acceptance else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="M0-3 yyapi structured JSON spike")
    parser.add_argument("--calls", type=int, default=10)
    parser.add_argument("--extract-calls", type=int, default=3)
    parser.add_argument("--delay", type=float, default=0.8, help="调用间隔秒数")
    parser.add_argument("--model", default="")
    parser.add_argument("--no-json-mode", action="store_true")
    parser.add_argument("--out", default=str(ROOT / "data" / "spike_m0_3_results.json"))
    return asyncio.run(main_async(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
