"""MCP-level tests: the tools as Claude Code sees them."""

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from dreamscope import server
from dreamscope.store import Store

EXPECTED_TOOLS = {
    "plan_upsert_node", "plan_delete_node", "plan_get_tree",
    "ctx_list", "ctx_create", "ctx_get", "ctx_delete", "ctx_pin", "ctx_summarize",
    "set_pools", "plan_lint", "dream_get", "dream_save",
    "dispatch", "worker_status", "worker_result", "run_cancel",
    "ctx_file", "ctx_merge", "set_advisor", "advisor_consult", "cost_report",
}


@pytest.fixture(autouse=True)
def fresh_store(tmp_path):
    server.use_store(Store(tmp_path / ".dreamscope"))


def call(name, **args) -> str:
    res = asyncio.run(server.mcp.call_tool(name, args))
    assert not res.is_error
    return res.content[0].text


def test_tool_list():
    tools = asyncio.run(server.mcp.list_tools())
    assert {t.name for t in tools} == EXPECTED_TOOLS
    assert all(t.description for t in tools)


def test_create_and_read_tree_via_tools():
    assert call("plan_upsert_node", label="Proxmox cluster").startswith("ok P1")
    call("plan_upsert_node", parent_id="P1", label="Storage (Ceph)")
    call("plan_upsert_node", parent_id="I1", label="Disk inventory", risk="low",
         acceptance="lsblk output parsed", allow_paths=["infra/disk/**"])
    assert call("plan_get_tree") == "P1: Proxmox cluster\n└─ I1: Storage (Ceph)\n   └─ I1a: Disk inventory"
    tree = json.loads(call("plan_get_tree", format="json"))
    assert tree[0]["children"][0]["children"][0]["allowPaths"] == ["infra/disk/**"]


def test_errors_reach_the_model_as_tool_errors():
    with pytest.raises(ToolError, match="unknown parent"):
        asyncio.run(server.mcp.call_tool("plan_upsert_node", {"label": "x", "parent_id": "P9"}))


def test_ctx_tools_keep_bodies_out_of_answers():
    body = "secret material " * 500
    out = call("ctx_create", label="Slurm scheduling", content=body)
    assert "B1" in out and body not in out
    assert "Slurm scheduling" in call("ctx_list")
    assert body not in call("ctx_get", id="B1")
    assert call("ctx_get", id="B1", full=True) == body
    call("ctx_summarize", id="B1", digest="Partitions: gpu, cpu.")
    assert "Partitions: gpu, cpu." in call("ctx_get", id="B1")
    assert "📌" in call("ctx_pin", id="B1")
    assert call("ctx_delete", id="B1") == "deleted B1"
    assert call("ctx_list") == "(no context blocks)"


def test_stdio_server_starts_and_lists_tools(tmp_path):
    """Spawn the real stdio server, as Claude Code does, and speak MCP to it."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    daemon_dir = Path(__file__).resolve().parents[1]

    async def go():
        params = StdioServerParameters(
            command=sys.executable, args=["-m", "dreamscope.server"], cwd=str(daemon_dir),
            env={**os.environ, "DREAMSCOPE_DIR": str(tmp_path / "ds")},
        )
        async with stdio_client(params) as (r, w), ClientSession(r, w) as sess:
            await sess.initialize()
            names = {t.name for t in (await sess.list_tools()).tools}
            res = await sess.call_tool("plan_upsert_node", {"label": "Stdio phase"})
            return names, res.content[0].text

    names, text = asyncio.run(go())
    assert names == EXPECTED_TOOLS
    assert text.startswith("ok P1")
    assert (tmp_path / "ds" / "state.json").exists()
