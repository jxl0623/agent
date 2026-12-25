from pathlib import Path

from src.core.memos import MemoStore
from src.core.news_query import NewsQueryService
from src.core.outbox import OutboxService
from src.core.reminders import ReminderService, ReminderStore
from src.core.retrieval import SearchService
from src.core.tool_audit import ToolAuditStore
from src.core.tool_events import ToolEventRecorder
from src.core.tool_loop import ToolLoop
from src.core.web_summary import WebSummarizer
from src.providers.llm import JsonLLMProvider, ToolCallingProvider
from src.providers.web import WebFetcher
from src.tools import ToolRegistry
from src.tools import get_news, memo_create, read_diary, reminder_create
from src.tools import search_knowledge, search_memory, summarize_url


def build_tool_registry(
    db_path: Path | str, *, outbox: OutboxService, json_llm: JsonLLMProvider,
    fetcher: WebFetcher | None = None, memory_retriever=None,
) -> ToolRegistry:
    search = SearchService(db_path, retriever=memory_retriever)
    registry = ToolRegistry()
    for spec in (
        memo_create.build_spec(MemoStore(db_path)),
        reminder_create.build_spec(ReminderService(ReminderStore(db_path), outbox)),
        search_memory.build_spec(search),
        search_knowledge.build_spec(search),
        summarize_url.build_spec(WebSummarizer(
            fetcher if fetcher is not None else WebFetcher(), json_llm,
        )),
        get_news.build_spec(NewsQueryService(db_path)),
        read_diary.build_spec(db_path),
    ):
        registry.register(spec)
    return registry


def build_tool_loop(
    db_path: Path | str, *, outbox, json_llm, provider: ToolCallingProvider,
    clock=None, fetcher=None, memory_retriever=None,
) -> ToolLoop:
    return ToolLoop(
        build_tool_registry(db_path, outbox=outbox, json_llm=json_llm, fetcher=fetcher,
                            memory_retriever=memory_retriever),
        provider, ToolAuditStore(db_path), max_rounds=5, clock=clock,
        event_recorder=ToolEventRecorder(db_path).record,
    )
