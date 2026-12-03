from __future__ import annotations

import asyncio
import json
import threading
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from ..config import Settings, get_settings
from ..db import SessionLocal
from ..services.external_ppt import (
    ExternalPptRequest,
    build_job_payload,
    create_external_ppt_run,
    execute_external_ppt_run,
    get_external_ppt_status,
    list_recent_external_ppts,
    list_style_templates,
)
from .external import resolve_base_url, verify_external_api_key

mcp_router = APIRouter(tags=["MCP Server"])

MCP_SERVER_INFO = {
    "name": "deckly-ppt-agent",
    "version": "1.0.0",
}
MCP_SUPPORTED_PROTOCOLS = ("2025-03-26", "2024-11-05")

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "generate_ppt_from_report",
        "description": (
            "将外部项目的数据报告、分析文本或结构化 JSON 数据转换为完整的 PPTX 演示文稿。"
            "支持同步直接返回下载链接与每页大纲，也支持 async_mode=true 异步生成后通过 get_ppt_job_status 查询。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {
                    "type": "string",
                    "description": "PPT 标题（可选，不填则由 AI 从报告自动提炼）",
                },
                "report": {
                    "type": "string",
                    "description": "数据报告正文（Markdown、纯文本、分析结论等）",
                },
                "data": {
                    "description": "可选结构化 JSON 数据（对象或数组，例如指标表、营收明细、调研结果）",
                },
                "slide_count": {
                    "type": "integer",
                    "minimum": 3,
                    "maximum": 25,
                    "description": "目标页数（3~25 页，可选）",
                },
                "style_template": {
                    "type": "string",
                    "description": "视觉风格模板 ID（可先调用 list_ppt_templates 查询）",
                },
                "audience": {
                    "type": "string",
                    "description": "目标受众，如管理层、技术团队、客户、评审老师",
                },
                "language": {
                    "type": "string",
                    "description": "输出语言，默认 zh-CN",
                },
                "extra_instructions": {
                    "type": "string",
                    "description": "额外内容或排版要求",
                },
                "async_mode": {
                    "type": "boolean",
                    "default": False,
                    "description": "为 true 时立即返回 run_id 在后台生成；为 false 时同步等待生成完毕并返回下载链接",
                },
            },
        },
    },
    {
        "name": "get_ppt_job_status",
        "description": "根据 run_id 查询 PPT 生成任务进度、状态、每页摘要及 .pptx 下载地址。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_id": {
                    "type": "string",
                    "description": "generate_ppt_from_report 返回的 run_id",
                },
            },
            "required": ["run_id"],
        },
    },
    {
        "name": "list_ppt_templates",
        "description": "列出当前 PPT 助手支持的全部视觉风格模板（id、名称、适用场景）。",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "list_recent_ppts",
        "description": "列出最近生成完成的 PPT 列表及其下载链接。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 50,
                    "default": 10,
                    "description": "返回条数，默认 10",
                },
            },
        },
    },
]


def _jsonrpc_result(msg_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _jsonrpc_error(msg_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": msg_id, "error": err}


def _tool_response(payload: Any, *, is_error: bool = False) -> dict[str, Any]:
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    result: dict[str, Any] = {
        "content": [{"type": "text", "text": text}],
        "structuredContent": payload if isinstance(payload, dict) else {"result": payload},
    }
    if is_error:
        result["isError"] = True
    return result


def _run_tool(
    name: str,
    arguments: dict[str, Any],
    *,
    settings: Settings,
    base_url: str,
) -> dict[str, Any]:
    if name == "list_ppt_templates":
        templates = list_style_templates()
        return _tool_response({"templates": templates, "count": len(templates)})

    if name == "list_recent_ppts":
        limit = int(arguments.get("limit") or 10)
        with SessionLocal() as session:
            items = list_recent_external_ppts(session, limit=limit, base_url=base_url)
        return _tool_response({"items": items, "count": len(items)})

    if name == "get_ppt_job_status":
        run_id = str(arguments.get("run_id") or "").strip()
        if not run_id:
            return _tool_response({"error": "run_id is required"}, is_error=True)
        with SessionLocal() as session:
            payload = get_external_ppt_status(session, run_id, base_url=base_url)
        if not payload:
            return _tool_response({"error": f"job not found: {run_id}"}, is_error=True)
        return _tool_response(payload)

    if name == "generate_ppt_from_report":
        slide_count_raw = arguments.get("slide_count")
        slide_count = int(slide_count_raw) if slide_count_raw is not None else None
        req = ExternalPptRequest(
            report=str(arguments.get("report") or ""),
            title=str(arguments["title"]) if arguments.get("title") is not None else None,
            data=arguments.get("data"),
            slide_count=slide_count,
            style_template=(
                str(arguments["style_template"])
                if arguments.get("style_template") is not None
                else None
            ),
            audience=(
                str(arguments["audience"])
                if arguments.get("audience") is not None
                else None
            ),
            language=str(arguments.get("language") or "zh-CN"),
            extra_instructions=(
                str(arguments["extra_instructions"])
                if arguments.get("extra_instructions") is not None
                else None
            ),
            source="mcp",
        )
        async_mode = bool(arguments.get("async_mode", False))
        try:
            with SessionLocal() as session:
                run, deck = create_external_ppt_run(session, settings, req)
                initial_payload = build_job_payload(run, deck, base_url=base_url)
                run_id = run.id
        except ValueError as exc:
            return _tool_response({"error": str(exc)}, is_error=True)

        if async_mode:
            worker = threading.Thread(
                target=execute_external_ppt_run,
                args=(run_id, settings),
                kwargs={"base_url": base_url},
                daemon=True,
            )
            worker.start()
            return _tool_response(initial_payload)

        result = execute_external_ppt_run(run_id, settings, base_url=base_url)
        return _tool_response(result, is_error=(result.get("status") != "completed"))

    raise KeyError(f"Unknown tool: {name}")


def handle_mcp_message(
    message: dict[str, Any],
    *,
    settings: Settings,
    base_url: str = "",
) -> dict[str, Any] | None:
    """Handle one MCP JSON-RPC 2.0 message. Returns None for notifications."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _jsonrpc_error(None, -32600, "Invalid Request: expected JSON-RPC 2.0 object")

    method = message.get("method")
    msg_id = message.get("id")
    params = message.get("params") or {}

    if not isinstance(method, str):
        return _jsonrpc_error(msg_id, -32600, "Invalid Request: missing method")

    # JSON-RPC notification (no id): acknowledge with no response payload.
    if msg_id is None and method.startswith("notifications/"):
        return None

    if method == "initialize":
        requested_version = str(params.get("protocolVersion") or "")
        protocol = (
            requested_version
            if requested_version in MCP_SUPPORTED_PROTOCOLS
            else MCP_SUPPORTED_PROTOCOLS[0]
        )
        return _jsonrpc_result(
            msg_id,
            {
                "protocolVersion": protocol,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": MCP_SERVER_INFO,
                "instructions": (
                    "Deckly PPT Agent MCP Server: 调用 generate_ppt_from_report 将数据报告或结构化 JSON 生成为 PPTX，"
                    "可用 list_ppt_templates 查看风格模板，用 get_ppt_job_status 查询异步任务状态与下载链接。"
                ),
            },
        )

    if method == "ping":
        return _jsonrpc_result(msg_id, {})

    if method == "tools/list":
        return _jsonrpc_result(msg_id, {"tools": MCP_TOOLS})

    if method == "tools/call":
        if not isinstance(params, dict) or not params.get("name"):
            return _jsonrpc_error(msg_id, -32602, "Invalid params: tool name is required")
        tool_name = str(params["name"])
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return _jsonrpc_error(msg_id, -32602, "Invalid params: arguments must be an object")
        try:
            result = _run_tool(
                tool_name,
                arguments,
                settings=settings,
                base_url=base_url,
            )
        except KeyError as exc:
            return _jsonrpc_error(msg_id, -32602, str(exc))
        except Exception as exc:
            return _jsonrpc_error(msg_id, -32603, f"Tool execution error: {exc}")
        return _jsonrpc_result(msg_id, result)

    return _jsonrpc_error(msg_id, -32601, f"Method not found: {method}")


@mcp_router.get(
    "/mcp",
    dependencies=[Depends(verify_external_api_key)],
)
def mcp_server_info(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    base_url = resolve_base_url(request, settings)
    return {
        "name": MCP_SERVER_INFO["name"],
        "version": MCP_SERVER_INFO["version"],
        "transport": "streamable-http",
        "protocol_versions": list(MCP_SUPPORTED_PROTOCOLS),
        "endpoint": f"{base_url}/mcp",
        "tools": [tool["name"] for tool in MCP_TOOLS],
        "open_api_docs": f"{base_url}/docs",
    }


@mcp_router.post(
    "/mcp",
    dependencies=[Depends(verify_external_api_key)],
)
async def mcp_http_endpoint(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> Response:
    try:
        payload = await request.json()
    except Exception:
        return JSONResponse(
            status_code=400,
            content=_jsonrpc_error(None, -32700, "Parse error: invalid JSON"),
        )

    base_url = resolve_base_url(request, settings)
    session_id = request.headers.get("Mcp-Session-Id") or str(uuid4())
    headers = {"Mcp-Session-Id": session_id}

    if isinstance(payload, list):
        responses = []
        for item in payload:
            res = await asyncio.to_thread(
                handle_mcp_message, item, settings=settings, base_url=base_url
            )
            if res is not None:
                responses.append(res)
        if not responses:
            return Response(status_code=202, headers=headers)
        return JSONResponse(status_code=200, content=responses, headers=headers)

    result = await asyncio.to_thread(
        handle_mcp_message, payload, settings=settings, base_url=base_url
    )
    if result is None:
        return Response(status_code=202, headers=headers)
    return JSONResponse(status_code=200, content=result, headers=headers)
