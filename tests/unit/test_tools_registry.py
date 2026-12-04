import ast
from datetime import datetime, timezone
from pathlib import Path

import pytest
from pydantic import BaseModel, ConfigDict, RootModel

from src.tools import ToolContext, ToolError, ToolRegistry, ToolResult, ToolSpec


class StrictArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    count: int


class MissingForbid(BaseModel):
    model_config = ConfigDict(strict=True)
    count: int


class MissingStrict(BaseModel):
    model_config = ConfigDict(extra="forbid")
    count: int


class ScalarSchema(RootModel[str]):
    model_config = ConfigDict(strict=True)


class NonObjectSchema(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    @classmethod
    def __get_pydantic_json_schema__(cls, core_schema, handler):
        return {"type": "string"}


class AllowsAdditionalProperties(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    @classmethod
    def __get_pydantic_json_schema__(cls, core_schema, handler):
        return {"type": "object", "additionalProperties": True}


async def fake_handler(context: ToolContext, arguments: BaseModel) -> ToolResult:
    return ToolResult(str(arguments))


def spec(name="alpha", *, model=StrictArgs, description="A tool", owner_only=True, enabled=True, handler=fake_handler):
    return ToolSpec(name, description, model, handler, owner_only, enabled)


def register(registry, item):
    registry.register(item)
    return registry


def test_register_get_order_and_openai_schema_shape():
    registry = ToolRegistry()
    registry.register(spec("first"))
    registry.register(spec("second", owner_only=False))

    assert registry.get("first").name == "first"
    schemas = registry.schemas_for_model(is_owner=True)
    assert [entry["function"]["name"] for entry in schemas] == ["first", "second"]
    assert schemas[0] == {
        "type": "function",
        "function": {
            "name": "first",
            "description": "A tool",
            "parameters": StrictArgs.model_json_schema(),
        },
    }
    assert schemas[0]["function"]["parameters"]["type"] == "object"
    assert schemas[0]["function"]["parameters"]["additionalProperties"] is False


def test_non_tool_spec_is_rejected():
    with pytest.raises(ToolError) as error:
        ToolRegistry().register(object())
    assert error.value.code == "invalid_tool"


def test_duplicate_name_is_rejected_without_replacing_registered_tool():
    registry = register(ToolRegistry(), spec())
    with pytest.raises(ToolError) as error:
        registry.register(spec(description="replacement"))
    assert error.value.code == "invalid_tool"
    assert registry.get("alpha").description == "A tool"


@pytest.mark.parametrize("name", ["Alpha", "bad-name", "", "a" * 65])
def test_invalid_names_are_rejected(name):
    with pytest.raises(ToolError) as error:
        ToolRegistry().register(spec(name))
    assert error.value.code == "invalid_tool"


def test_valid_name_can_be_64_characters():
    name = "a" + "b" * 63
    assert register(ToolRegistry(), spec(name)).get(name).name == name


@pytest.mark.parametrize("description", ["", "  ", "x" * 501])
def test_invalid_descriptions_are_rejected(description):
    with pytest.raises(ToolError) as error:
        ToolRegistry().register(spec(description=description))
    assert error.value.code == "invalid_tool"


def test_description_is_trimmed_for_model_schema():
    registry = register(ToolRegistry(), spec(description="  description  "))
    assert registry.schemas_for_model(is_owner=True)[0]["function"]["description"] == "description"


@pytest.mark.parametrize("model", [dict, str, MissingForbid, MissingStrict, ScalarSchema, NonObjectSchema, AllowsAdditionalProperties])
def test_invalid_parameter_models_are_rejected(model):
    with pytest.raises(ToolError) as error:
        ToolRegistry().register(spec(model=model))
    assert error.value.code == "invalid_tool"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"handler": None},
        {"owner_only": 1},
        {"enabled": 0},
    ],
)
def test_invalid_handler_and_flags_are_rejected(kwargs):
    with pytest.raises(ToolError) as error:
        ToolRegistry().register(spec(**kwargs))
    assert error.value.code == "invalid_tool"


def test_owner_gate_filters_schemas_and_resolves_public_tools():
    registry = ToolRegistry()
    registry.register(spec("private"))
    registry.register(spec("public", owner_only=False))

    assert [s["function"]["name"] for s in registry.schemas_for_model(is_owner=True)] == ["private", "public"]
    assert [s["function"]["name"] for s in registry.schemas_for_model(is_owner=False)] == ["public"]
    assert registry.resolve("public", is_owner=False).name == "public"
    with pytest.raises(ToolError) as error:
        registry.resolve("private", is_owner=False)
    assert error.value.code == "permission_denied"


def test_disabled_tool_is_registered_but_hidden_and_can_be_enabled_again():
    registry = register(ToolRegistry(), spec(enabled=False))
    assert registry.get("alpha").enabled is False
    assert registry.schemas_for_model(is_owner=True) == []
    with pytest.raises(ToolError) as error:
        registry.resolve("alpha", is_owner=True)
    assert error.value.code == "tool_disabled"

    registry.set_enabled("alpha", True)
    assert registry.resolve("alpha", is_owner=True).enabled is True
    assert len(registry.schemas_for_model(is_owner=True)) == 1
    registry.set_enabled("alpha", False)
    assert registry.get("alpha").enabled is False


def test_unknown_tool_and_invalid_enable_flag_have_stable_codes():
    registry = ToolRegistry()
    with pytest.raises(ToolError) as unknown:
        registry.get("missing")
    assert unknown.value.code == "unknown_tool"
    with pytest.raises(ToolError) as enable_unknown:
        registry.set_enabled("missing", True)
    assert enable_unknown.value.code == "unknown_tool"
    registry.register(spec())
    with pytest.raises(ToolError) as invalid_flag:
        registry.set_enabled("alpha", 1)
    assert invalid_flag.value.code == "invalid_tool"


def test_argument_parsing_accepts_json_and_dict():
    registry = register(ToolRegistry(), spec())
    assert registry.parse_arguments("alpha", '{"count": 123}', is_owner=True) == StrictArgs(count=123)
    assert registry.parse_arguments("alpha", {"count": 123}, is_owner=True) == StrictArgs(count=123)


@pytest.mark.parametrize(
    "arguments",
    [
        '{"count":',
        '[123]',
        "123",
        '{}',
        '{"count": 1, "secret": "DO_NOT_LEAK_7c84"}',
        '{"count": "123"}',
        {"count": "123"},
    ],
)
def test_invalid_arguments_have_safe_stable_error(arguments):
    registry = register(ToolRegistry(), spec())
    with pytest.raises(ToolError) as error:
        registry.parse_arguments("alpha", arguments, is_owner=True)
    assert error.value.code == "invalid_arguments"
    assert "alpha" in str(error.value)
    assert "DO_NOT_LEAK_7c84" not in str(error.value)
    assert '"count": "123"' not in str(error.value)


def test_argument_parsing_resolves_permission_before_validation():
    registry = register(ToolRegistry(), spec())
    with pytest.raises(ToolError) as error:
        registry.parse_arguments("alpha", "not-json", is_owner=False)
    assert error.value.code == "permission_denied"


def test_context_and_result_contract_defaults():
    context = ToolContext("owner", True, datetime.now(timezone.utc))
    assert (context.channel, context.channel_message_id, context.dry_run) == ("qq", None, False)
    assert ToolResult("ok").content == "ok"


def test_tool_package_has_no_config_database_or_network_import_dependency():
    root = Path(__file__).parents[2] / "src" / "tools"
    imported = set()
    for path in root.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.add(node.module or "")
    forbidden = {"src.config", "sqlite3", "socket", "requests", "httpx", "aiohttp", "urllib"}
    assert imported.isdisjoint(forbidden)
