"""Agent interface for the future conversation flow."""

from typing import Protocol

from src.channels.qq import InboundMessage


class Agent(Protocol):
    async def handle(self, inbound: InboundMessage) -> None: ...
