"""Types shared by tool registration and execution."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime

from pydantic import BaseModel


@dataclass(frozen=True)
class ToolContext:
    user_id: str
    is_owner: bool
    now: datetime
    channel: str = "qq"
    channel_message_id: str | None = None
    dry_run: bool = False


@dataclass(frozen=True)
class ToolResult:
    content: str


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: type[BaseModel]
    handler: Callable[[ToolContext, BaseModel], Awaitable[ToolResult]]
    owner_only: bool = True
    enabled: bool = True


class ToolError(Exception):
    """A safe, machine-readable tool registry or argument error."""

    def __init__(self, code: str, tool_name: str | None = None):
        self.code = code
        message = f"{tool_name}: {code}" if tool_name else code
        super().__init__(message)
