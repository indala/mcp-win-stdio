"""Regression tests for MWS gateway MCP tool contracts, schemas, annotations, and guide."""

import asyncio
import io
from contextlib import redirect_stdout

from mcp_win_stdio.server.guide import print_server_guide
from mcp_win_stdio.server.server import build_gateway_instructions, mcp

EXPECTED_ANNOTATION_KEYS = (
    "readOnlyHint",
    "destructiveHint",
    "idempotentHint",
    "openWorldHint",
)


def _list_tools_dicts():
    tools = asyncio.run(mcp.list_tools())
    return [t.model_dump(by_alias=True, exclude_none=True) for t in tools]


def test_all_gateway_tools_have_complete_annotations_and_descriptions():
    tools = _list_tools_dicts()
    assert len(tools) == 18

    for tool in tools:
        name = tool["name"]
        assert tool.get("description"), f"{name} is missing a tool description"

        ann = tool.get("annotations")
        assert isinstance(ann, dict), f"{name} is missing MCP annotations"
        for key in EXPECTED_ANNOTATION_KEYS:
            assert key in ann, f"{name} is missing annotation '{key}'"

        props = tool.get("inputSchema", {}).get("properties", {})
        for param_name, param_schema in props.items():
            assert param_schema.get("description"), (
                f"{name}.{param_name} is missing a JSON schema parameter description"
            )


def test_search_tools_limit_default_consistent_across_schema_description_and_docs():
    tools = {t["name"]: t for t in _list_tools_dicts()}
    st = tools["search_tools"]
    limit_schema = st["inputSchema"]["properties"]["limit"]

    assert limit_schema["default"] == 25
    assert "25" in limit_schema["description"]
    assert "25" in st["description"]
    assert "default: 10" not in st["description"].lower()

    instructions = build_gateway_instructions()
    assert "limit=25" in instructions
    assert "limit=10" not in instructions
    assert "read_artifact(handle=" in instructions
    assert "artifact_id=" not in instructions

    buf = io.StringIO()
    with redirect_stdout(buf):
        print_server_guide()
    guide_out = buf.getvalue()
    assert "limit (int, default: 25)" in guide_out
    assert "default: 10" not in guide_out


def test_delete_workflow_contract_discloses_irreversibility_and_scope_rules():
    tools = {t["name"]: t for t in _list_tools_dicts()}
    dw = tools["delete_workflow"]

    assert dw["annotations"]["readOnlyHint"] is False
    assert dw["annotations"]["destructiveHint"] is True

    desc = dw["description"].lower()
    assert "irreversible" in desc or "permanently" in desc
    assert "read_write" in desc
    assert "both" in desc

    scope_desc = dw["inputSchema"]["properties"]["scope"]["description"].lower()
    assert "both" in scope_desc
    assert "project" in scope_desc and "global" in scope_desc


def test_save_workflow_and_parallel_execute_contracts():
    tools = {t["name"]: t for t in _list_tools_dicts()}

    sw = tools["save_workflow"]
    assert sw["annotations"]["destructiveHint"] is True
    assert "overwrite" in sw["description"].lower() or "replaces" in sw["description"].lower()

    pe = tools["parallel_execute"]
    pe_desc = pe["description"].lower()
    assert "skipped" in pe_desc
    assert "continue" in pe_desc
    assert "partial" in pe_desc
