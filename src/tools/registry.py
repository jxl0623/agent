"""In-memory tool registry, schema exposure, and strict argument parsing."""

import json
import re
from typing import Any

from pydantic import BaseModel, ValidationError

from src.tools.contracts import ToolError, ToolSpec


_TOOL_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        if not isinstance(spec, ToolSpec):
            raise ToolError("invalid_tool")
        name = spec.name if isinstance(spec.name, str) else None
        if name is None or _TOOL_NAME.fullmatch(name) is None:
            raise ToolError("invalid_tool", name)
        if name in self._tools:
            raise ToolError("invalid_tool", name)
        if not isinstance(spec.description, str):
            raise ToolError("invalid_tool", name)
        description = spec.description.strip()
        if not description or len(description) > 500:
            raise ToolError("invalid_tool", name)
        if not isinstance(spec.parameters, type) or not issubclass(spec.parameters, BaseModel):
            raise ToolError("invalid_tool", name)

        model_config = spec.parameters.model_config
        if model_config.get("extra") != "forbid" or model_config.get("strict") is not True:
            raise ToolError("invalid_tool", name)
        try:
            schema = spec.parameters.model_json_schema()
        except (TypeError, ValueError):
            raise ToolError("invalid_tool", name) from None
        if schema.get("type") != "object" or schema.get("additionalProperties") is not False:
            raise ToolError("invalid_tool", name)
        if not callable(spec.handler) or type(spec.owner_only) is not bool or type(spec.enabled) is not bool:
            raise ToolError("invalid_tool", name)

        self._tools[name] = ToolSpec(
            name=spec.name,
            description=description,
            parameters=spec.parameters,
            handler=spec.handler,
            owner_only=spec.owner_only,
            enabled=spec.enabled,
        )

    def get(self, name: str) -> ToolSpec:
        try:
            return self._tools[name]
        except (KeyError, TypeError):
            raise ToolError("unknown_tool", name if isinstance(name, str) else None) from None

    def set_enabled(self, name: str, enabled: bool) -> None:
        spec = self.get(name)
        if type(enabled) is not bool:
            raise ToolError("invalid_tool", name)
        self._tools[name] = ToolSpec(
            name=spec.name,
            description=spec.description,
            parameters=spec.parameters,
            handler=spec.handler,
            owner_only=spec.owner_only,
            enabled=enabled,
        )

    def resolve(self, name: str, *, is_owner: bool) -> ToolSpec:
        spec = self.get(name)
        if not spec.enabled:
            raise ToolError("tool_disabled", name)
        if spec.owner_only and not is_owner:
            raise ToolError("permission_denied", name)
        return spec

    def schemas_for_model(self, *, is_owner: bool) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": spec.name,
                    "description": spec.description,
                    "parameters": spec.parameters.model_json_schema(),
                },
            }
            for spec in self._tools.values()
            if spec.enabled and (is_owner or not spec.owner_only)
        ]

    def parse_arguments(
        self, name: str, arguments: str | dict[str, Any], *, is_owner: bool,
    ) -> BaseModel:
        spec = self.resolve(name, is_owner=is_owner)
        try:
            if isinstance(arguments, str):
                arguments = json.loads(arguments)
            if not isinstance(arguments, dict):
                raise ValueError
            return spec.parameters.model_validate(arguments, strict=True)
        except (json.JSONDecodeError, TypeError, ValueError, ValidationError):
            raise ToolError("invalid_arguments", name) from None
