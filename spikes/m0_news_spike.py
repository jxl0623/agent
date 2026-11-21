"""
M0-4 spike：新闻源抓取 / 规范化 / 去重 / 失败隔离。

用法：
    python spikes/m0_news_spike.py
    python spikes/m0_news_spike.py --max-age-hours 48
    python spikes/m0_news_spike.py --out data/spike_m0_4_news.json

源（4 个真实源 + 1 个故意坏源）：
    qbitai     量子位 RSS（中文媒体，需要浏览器 UA）
    arxiv      arXiv cs.AI Atom API（论文）
    hf         Hugging Face Daily Papers（官方不可达时走 hf-mirror.com）
    google_ai  Google AI Blog RSS（公司博客）
    broken     故意不可达，用于验证单源失败隔离

验收：
    每个真实源 >=1 条；去重注入测试通过；坏源失败不影响其他源。
"""
from __future__ import annotations

import argparse
import asyncio
import html
import json
import re
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

import aiohttp
import feedparser

T0 = time.monotonic()
FAILS: list[str] = []
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0 Safari/537.36"
)
TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")
NON_WORD_RE = re.compile(r"[\W_]+", re.UNICODE)
TRACKING = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "spm", "from", "source", "ref", "fbclid", "gclid", "yclid", "share",
    "share_source", "mc_cid", "mc_eid",
}


def log(msg: str) -> None:
    print(f"[{time.monotonic() - T0:6.2f}s] {msg}", flush=True)


def check(name: str, ok: bool, detail: str = "") -> None:
    log(f"{'✅' if ok else '❌'} {name}" + (f" — {detail}" if detail else ""))
    if not ok:
        FAILS.append(name)


def clean_text(value: str | None) -> str:
    text = html.unescape(value or "")
    text = TAG_RE.sub(" ", text)
    return WS_RE.sub(" ", text).strip()


def canonical_url(url: str) -> str:
    parts = urlsplit(url.strip())
    host = parts.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    path = parts.path.rstrip("/") or "/"
    m = re.match(r"^(/abs/\d{4}\.\d{4,5})v\d+$", path)
    if m:
        path = m.group(1)
    query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if k.lower() not in TRACKING and not k.lower().startswith("utm_")
    ]
    query.sort()
    return urlunsplit((parts.scheme.lower(), host, path, urlencode(query), ""))


def title_key(title: str) -> str:
    return NON_WORD_RE.sub("", title.lower())


def parse_dt_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        return None


def parse_entry_time(entry: Any) -> datetime | None:
    for key in ("published_parsed", "updated_parsed"):
        t = entry.get(key)
        if t:
            return datetime(*t[:6], tzinfo=timezone.utc)
    return parse_dt_iso(entry.get("published") or entry.get("updated"))


# ---------------------------------------------------------------------------
# 数据模型与源定义
# ---------------------------------------------------------------------------

@dataclass
class Source:
    key: str
    name: str
    kind: str                 # chinese_media / paper / company_blog / broken
    url: str
    parser: str               # rss / hf_json
    fallback_url: str | None = None
    timeout: float = 20.0


SOURCES = [
    Source("qbitai", "量子位", "chinese_media", "https://www.qbitai.com/feed", "rss"),
    Source(
        "arxiv",
        "arXiv cs.AI",
        "paper",
        "https://export.arxiv.org/api/query?search_query=cat:cs.AI"
        "&sortBy=submittedDate&sortOrder=descending&max_results=10",
        "rss",
    ),
    Source(
        "hf",
        "Hugging Face Daily Papers",
        "paper",
        "https://huggingface.co/api/daily_papers?limit=10",
        "hf_json",
        fallback_url="https://hf-mirror.com/api/daily_papers?limit=10",
        timeout=8.0,
    ),
    Source("google_ai", "Google AI Blog", "company_blog", "https://blog.google/technology/ai/rss/", "rss"),
    Source("broken", "故意坏源", "broken", "https://invalid.example.invalid/rss", "rss", timeout=5.0),
]


@dataclass
class SourceStat:
    key: str
    name: str
    kind: str
    status: str
    fetched: int = 0
    normalized: int = 0
    in_window: int = 0
    fallback: bool = False
    latency_s: float = 0.0
    error: str = ""


# ---------------------------------------------------------------------------
# 抓取 / 解析
# ---------------------------------------------------------------------------

async def fetch_bytes(session: aiohttp.ClientSession, url: str, timeout: float) -> bytes:
    async with session.get(url, timeout=aiohttp.ClientTimeout(total=timeout)) as resp:
        resp.raise_for_status()
        return await resp.read()


async def fetch_with_fallback(
    session: aiohttp.ClientSession, source: Source
) -> tuple[bytes, bool]:
    try:
        return await fetch_bytes(session, source.url, source.timeout), False
    except Exception as primary_err:
        if not source.fallback_url:
            raise
        log(f"  {source.key}: 主地址失败（{type(primary_err).__name__}），尝试 fallback")
        return await fetch_bytes(session, source.fallback_url, source.timeout), True


def normalize_rss(body: bytes, source: Source, max_items: int) -> tuple[list[dict], int]:
    feed = feedparser.parse(body)
    if feed.bozo and not feed.entries:
        raise ValueError(f"feed parse error: {feed.bozo_exception}")
    out: list[dict] = []
    entries = feed.entries[:max_items]
    for entry in entries:
        title = clean_text(entry.get("title"))
        url = (entry.get("link") or "").strip()
        if not title or not url:
            continue
        summary = entry.get("summary") or entry.get("description") or ""
        if not summary and entry.get("content"):
            summary = entry.get("content", [{}])[0].get("value", "")
        dt = parse_entry_time(entry)
        out.append(
            {
                "source": source.name,
                "source_key": source.key,
                "kind": source.kind,
                "title": title[:200],
                "url": url,
                "canonical_url": canonical_url(url),
                "title_key": title_key(title),
                "summary": clean_text(summary)[:500],
                "published_at": dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None,
                "raw_id": entry.get("id") or url,
            }
        )
    return out, len(feed.entries)


def normalize_hf(body: bytes, source: Source, max_items: int) -> tuple[list[dict], int]:
    data = json.loads(body.decode("utf-8"))
    if not isinstance(data, list):
        raise ValueError("HF API did not return a list")
    out: list[dict] = []
    for entry in data[:max_items]:
        paper = entry.get("paper") or {}
        title = clean_text(entry.get("title") or paper.get("title"))
        paper_id = str(paper.get("id") or "").strip()
        if not title or not paper_id:
            continue
        url = f"https://huggingface.co/papers/{paper_id}"
        dt = parse_dt_iso(entry.get("publishedAt") or paper.get("publishedAt"))
        out.append(
            {
                "source": source.name,
                "source_key": source.key,
                "kind": source.kind,
                "title": title[:200],
                "url": url,
                "canonical_url": canonical_url(url),
                "title_key": title_key(title),
                "summary": clean_text(entry.get("summary") or paper.get("summary"))[:500],
                "published_at": dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None,
                "raw_id": paper_id,
            }
        )
    return out, len(data)


async def fetch_source(
    session: aiohttp.ClientSession, source: Source, max_items: int
) -> tuple[SourceStat, list[dict]]:
    stat = SourceStat(source.key, source.name, source.kind, status="running")
    start = time.perf_counter()
    try:
        body, fallback = await fetch_with_fallback(session, source)
        stat.fallback = fallback
        if source.parser == "hf_json":
            items, fetched = normalize_hf(body, source, max_items)
        else:
            items, fetched = normalize_rss(body, source, max_items)
        stat.fetched = fetched
        stat.normalized = len(items)
        stat.status = "ok"
        return stat, items
    except Exception as e:
        stat.status = "error"
        stat.error = f"{type(e).__name__}: {e}"
        return stat, []
    finally:
        stat.latency_s = round(time.perf_counter() - start, 3)


# ---------------------------------------------------------------------------
# 去重
# ---------------------------------------------------------------------------

def dedup(items: list[dict]) -> tuple[list[dict], dict]:
    seen_url: set[str] = set()
    seen_title: set[str] = set()
    out: list[dict] = []
    url_dups = title_dups = 0
    examples: list[dict] = []
    for item in sorted(items, key=lambda x: x.get("published_at") or "", reverse=True):
        cu = item.get("canonical_url") or ""
        tk = item.get("title_key") or ""
        if cu and cu in seen_url:
            url_dups += 1
            if len(examples) < 5:
                examples.append({"by": "url", "title": item["title"], "url": item["url"]})
            continue
        if tk and tk in seen_title:
            title_dups += 1
            if len(examples) < 5:
                examples.append({"by": "title", "title": item["title"], "url": item["url"]})
            continue
        if cu:
            seen_url.add(cu)
        if tk:
            seen_title.add(tk)
        out.append(item)
    return out, {
        "before": len(items),
        "after": len(out),
        "url_dups": url_dups,
        "title_dups": title_dups,
        "examples": examples,
    }


def injection_test(items: list[dict]) -> dict:
    """构造 3 条人为重复：同 URL（带 tracking）、同标题（不同 URL）、同标题（加空格/标点）。"""
    if len(items) < 3:
        return {"ok": False, "reason": "not enough items"}
    base = items[:3]
    d1 = dict(base[0])
    d1["url"] = d1["url"] + ("&" if "?" in d1["url"] else "?") + "utm_source=spike"
    d1["canonical_url"] = canonical_url(d1["url"])

    d2 = dict(base[1])
    d2["url"] = "https://example.com/spike-dup-title"
    d2["canonical_url"] = canonical_url(d2["url"])
    d2["title"] = "《 " + d2["title"] + " 》"
    d2["title_key"] = title_key(d2["title"])

    d3 = dict(base[2])
    d3["url"] = "https://example.com/spike-dup-title-2"
    d3["canonical_url"] = canonical_url(d3["url"])
    d3["title"] = d3["title"].replace(" ", "  ") + "！"
    d3["title_key"] = title_key(d3["title"])

    injected = items + [d1, d2, d3]
    result, stats = dedup(injected)
    removed = len(injected) - len(result)
    ok = removed >= 3 and stats["url_dups"] >= 1 and stats["title_dups"] >= 2
    return {"ok": ok, "removed": removed, "stats": stats}


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

async def run(args: argparse.Namespace) -> int:
    max_items = args.max_items
    async with aiohttp.ClientSession(
        headers={"User-Agent": UA, "Accept": "application/rss+xml, application/atom+xml, application/json, */*"},
        trust_env=True,
    ) as session:
        results = await asyncio.gather(
            *(fetch_source(session, s, max_items) for s in SOURCES),
            return_exceptions=True,
        )

    stats: list[SourceStat] = []
    all_items: list[dict] = []
    for source, result in zip(SOURCES, results):
        if isinstance(result, Exception):
            stats.append(SourceStat(source.key, source.name, source.kind, "error", error=str(result)))
            continue
        stat, items = result
        stats.append(stat)
        all_items.extend(items)

    cutoff = datetime.now(timezone.utc) - timedelta(hours=args.max_age_hours)
    for stat in stats:
        real = [i for i in all_items if i["source_key"] == stat.key]
        in_window = [
            i for i in real
            if i["published_at"] and parse_dt_iso(i["published_at"]) >= cutoff
        ]
        stat.in_window = len(in_window)

    log("源状态：")
    for s in stats:
        log(
            f"  {s.key:10} {s.status:5} fetched={s.fetched:3} normalized={s.normalized:3} "
            f"in_window={s.in_window:3} fallback={s.fallback} {s.latency_s:.2f}s"
            + (f"  error={s.error[:120]}" if s.error else "")
        )

    real_stats = [s for s in stats if s.kind != "broken"]
    broken = next((s for s in stats if s.key == "broken"), None)
    ok_sources = [s for s in real_stats if s.status == "ok" and s.normalized >= 1]
    in_window_sources = [s for s in real_stats if s.in_window >= 1]

    check("真实源至少 3 个成功返回", len(ok_sources) >= 3, f"{len(ok_sources)}/{len(real_stats)}")
    check("每个真实源在窗口内 >=1 条", len(in_window_sources) == len(real_stats),
          f"{len(in_window_sources)}/{len(real_stats)}（窗口 {args.max_age_hours}h）")
    check("坏源失败但不影响其他源", broken is not None and broken.status == "error" and len(ok_sources) >= 3,
          f"broken={broken.status if broken else 'missing'}")

    window_items = [
        i for i in all_items
        if i["published_at"] and parse_dt_iso(i["published_at"]) >= cutoff
    ]
    unique, dedup_stats = dedup(window_items)
    log(
        f"窗口内条目={len(window_items)}，去重后={len(unique)}；"
        f"url_dups={dedup_stats['url_dups']} title_dups={dedup_stats['title_dups']}"
    )
    check("去重后条目 >= 10", len(unique) >= 10, f"{len(unique)} 条")

    inj = injection_test(unique)
    check("去重注入测试（URL + 标题）", bool(inj.get("ok")), json.dumps(inj, ensure_ascii=False)[:300])

    log("样例：")
    for item in unique[:8]:
        log(f"  [{item['kind']}] {item['source']} | {item['published_at']} | {item['title'][:60]}")
        log(f"    {item['url']}")

    payload = {
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "max_age_hours": args.max_age_hours,
        "sources": [asdict(s) for s in stats],
        "dedup": dedup_stats,
        "injection_test": inj,
        "items": unique,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"结果已写入: {out}")

    ok = not FAILS
    log(f"结果: {'PASS' if ok else 'FAIL: ' + ', '.join(FAILS)}")
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="M0-4 news source spike")
    parser.add_argument("--max-items", type=int, default=10)
    parser.add_argument("--max-age-hours", type=float, default=72)
    parser.add_argument("--out", default=str(ROOT / "data" / "spike_m0_4_news.json"))
    return asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
