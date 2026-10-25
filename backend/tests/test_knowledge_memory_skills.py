from __future__ import annotations

import httpx
import pytest
from sqlalchemy import select

from app.agent.tools import ToolContext, ToolExecutor, build_tool_registry
from app.models import McpServer, McpTool
from app.services import mcp as mcp_service
from app.services.knowledge import chunk_text, create_document, search_knowledge
from app.services.mcp import McpError, call_tool
from app.services.memory import search_memories, write_memory
from app.services.skills import (
    enabled_skill_context,
    install_catalog_skill,
    recommend_catalog_skills,
    seed_builtin_skills,
    select_skills_for_request,
    skill_catalog,
)


def test_rag_chunks_and_returns_citations(db_session):
    text = "品牌发布会需要强调可信、简洁和蓝色视觉体系。" * 80
    document = create_document(
        db_session,
        title="发布会品牌规范",
        content=text,
        chunk_chars=240,
        chunk_overlap=40,
    )

    hits = search_knowledge(db_session, "发布会蓝色品牌", limit=3)

    assert len(chunk_text(text, size=240, overlap=40)) > 1
    assert hits
    assert hits[0]["title"] == document.title
    assert hits[0]["metadata"]["document_id"] == document.id
    assert hits[0]["score"] > 0


def test_memory_upsert_and_scope_search(db_session):
    first = write_memory(
        db_session,
        key="preferred-style",
        content="喜欢简洁的蓝色商务风格",
        project_id="project-a",
        memory_type="preference",
        importance=0.9,
    )
    second = write_memory(
        db_session,
        key="preferred-style",
        content="喜欢留白充足的蓝色商务风格",
        project_id="project-a",
        memory_type="preference",
        importance=0.9,
    )

    hits = search_memories(db_session, "蓝色商务风格", project_id="project-a")

    assert first.id == second.id
    assert hits[0]["content"] == "喜欢留白充足的蓝色商务风格"


def test_skill_registry_enforces_role_allowlist(db_session):
    seed_builtin_skills(db_session)
    skills = enabled_skill_context(db_session)
    context = ToolContext(
        run_id="run", request="测试", deck_summary="空", skills=tuple(skills)
    )
    executor = ToolExecutor(build_tool_registry(), context)

    planner_names = executor.execute("planner", "list_available_skills", {}).data[
        "skills"
    ]
    planner_names = {item["name"] for item in planner_names}

    assert "outline_storytelling" in planner_names
    assert "visual_hierarchy" not in planner_names
    assert (
        executor.execute("planner", "invoke_skill", {"name": "visual_hierarchy"}).text
        == ""
    )


def test_skill_catalog_can_recommend_and_install(db_session):
    catalog = skill_catalog(db_session)
    pitch = next(item for item in catalog if item["name"] == "pitch-deck")
    assert pitch["installed"] is False

    recommendations = recommend_catalog_skills(
        db_session, "给投资人制作融资路演和商业计划书"
    )
    assert "pitch-deck" in {item["name"] for item in recommendations}

    installed = install_catalog_skill(db_session, "pitch-deck")
    assert installed is not None
    assert installed.enabled is True
    assert installed.source == "catalog"


def test_runtime_selects_only_relevant_full_skill_bodies(db_session):
    seed_builtin_skills(db_session)
    install_catalog_skill(db_session, "layout-variety")
    skills = enabled_skill_context(db_session)

    selected = select_skills_for_request(
        skills, "现在的模板太死板，请增加创意构图和版式变化"
    )
    names = {item["name"] for item in selected}

    assert "layout-variety" in names
    assert "visual_hierarchy" in names
    assert "data_narrative" not in names


def test_runtime_honors_user_selected_skill_before_automatic_routing(db_session):
    seed_builtin_skills(db_session)
    skills = enabled_skill_context(db_session)

    selected = select_skills_for_request(
        skills,
        "把这一页的标题改短一点",
        preferred_names=("data_narrative",),
    )

    assert selected[0]["name"] == "data_narrative"


def test_mcp_tool_requires_enable_and_role(db_session, test_settings):
    server = McpServer(
        name="test-mcp", endpoint="http://127.0.0.1:9999/mcp", enabled=True
    )
    db_session.add(server)
    db_session.flush()
    tool = McpTool(
        server_id=server.id,
        name="search_assets",
        enabled=True,
        allowed_roles_json=["planner"],
        input_schema_json={"type": "object", "required": ["query"]},
    )
    db_session.add(tool)
    db_session.commit()

    with pytest.raises(McpError, match="无权调用"):
        call_tool(db_session, tool, {"query": "logo"}, "reviewer", test_settings)
    with pytest.raises(McpError, match="缺少必填"):
        call_tool(db_session, tool, {}, "planner", test_settings)

    assert (
        db_session.scalar(select(McpTool).where(McpTool.name == "search_assets"))
        is tool
    )


def test_mcp_parses_sse_json_rpc_response():
    response = httpx.Response(
        200,
        headers={"content-type": "text/event-stream"},
        text='event: message\ndata: {"jsonrpc":"2.0","id":1,"result":{"tools":[]}}\n\n',
    )

    assert mcp_service._parse_response(response)["result"] == {"tools": []}


def test_mcp_auto_falls_back_to_legacy(monkeypatch, test_settings):
    server = McpServer(
        name="compat", endpoint="http://127.0.0.1:9999/mcp", config_json={}
    )
    request = httpx.Request("POST", server.endpoint)
    response = httpx.Response(400, request=request)

    def reject_modern(*_args, **_kwargs):
        raise httpx.HTTPStatusError("unsupported", request=request, response=response)

    monkeypatch.setattr(mcp_service, "_rpc_modern", reject_modern)
    monkeypatch.setattr(
        mcp_service, "_rpc_legacy", lambda *_args, **_kwargs: {"tools": []}
    )

    assert mcp_service._rpc(server, "tools/list", {}, test_settings) == {"tools": []}


def test_agent_registry_can_call_authorized_mcp_tool():
    context = ToolContext(
        run_id="run",
        request="找一个品牌案例",
        deck_summary="空",
        mcp_tools=(
            {
                "id": "tool-1",
                "name": "search_assets",
                "allowed_roles": ["planner"],
            },
        ),
        mcp_caller=lambda tool_id, arguments, role: {
            "tool_id": tool_id,
            "query": arguments["query"],
            "role": role,
        },
    )
    executor = ToolExecutor(build_tool_registry(), context)

    result = executor.execute(
        "planner",
        "call_mcp_tool",
        {"tool_id": "tool-1", "arguments": {"query": "蓝色品牌"}},
    )

    assert result.data == {
        "tool_id": "tool-1",
        "query": "蓝色品牌",
        "role": "planner",
    }
