"""QQ channel contracts; the current implementation remains in bot_main.py."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol


@dataclass
class InboundMessage:
    user_id: str
    message_id: str
    text: str
    images: list[Any]
    ts: datetime
    is_group: bool


class QQChannel(Protocol):
    def to_inbound(self, event: Any) -> InboundMessage: ...

    async def send_text(self, user_id: str, text: str) -> None: ...
