"""The planned interfaces are importable without starting the bot."""

from datetime import datetime, timezone

from src.channels.qq import InboundMessage, QQChannel
from src.core.agent import Agent
from src.jobs.contracts import Job
from src.providers.llm import LLMProvider
from src.storage.db import Database


def test_skeleton_contracts_are_importable():
    message = InboundMessage("1", "2", "hello", [], datetime.now(timezone.utc), False)

    assert message.user_id == "1"
    assert all((QQChannel, Agent, Job, LLMProvider, Database))
