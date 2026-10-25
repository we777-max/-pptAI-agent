from __future__ import annotations

import ipaddress
import json
import socket
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..clock import utcnow
from ..config import Settings
from ..models import McpServer, McpTool


class McpError(RuntimeError):
    pass


def _validate_endpoint(endpoint: str, settings: Settings) -> None:
    parsed = urlparse(endpoint)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise McpError("MCP endpoint 必须是 http/https URL")
    if settings.mcp_allow_private_networks:
        return
    try:
        addresses = {
            item[4][0]
            for item in socket.getaddrinfo(parsed.hostname, parsed.port or 80)
        }
    except OSError as exc:
        raise McpError(f"无法解析 MCP 主机：{exc}") from exc
    if any(
        ipaddress.ip_address(value).is_private
        or ipaddress.ip_address(value).is_loopback
        for value in addresses
    ):
        raise McpError("生产安全策略禁止访问私网或本机 MCP 地址")


def _parse_response(response: httpx.Response) -> dict:
    content_type = response.headers.get("content-type", "").lower()
    try:
        if "text/event-stream" in content_type:
            messages = []
            for line in response.text.splitlines():
                if line.startswith("data:"):
                    messages.append(json.loads(line[5:].strip()))
            if not messages:
                raise ValueError("SSE 响应中没有 data 事件")
            return messages[-1]
        return response.json()
    except (ValueError, json.JSONDecodeError) as exc:
        raise McpError(f"MCP 返回了无法识别的响应：{exc}") from exc


def _post_rpc(
    client: httpx.Client,
    endpoint: str,
    headers: dict[str, str],
    *,
    request_id: int,
    method: str,
    params: dict[str, Any],
) -> tuple[dict, httpx.Response]:
    payload = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
    response = client.post(endpoint, headers=headers, json=payload)
    response.raise_for_status()
    data = _parse_response(response)
    if data.get("error"):
        raise McpError(f"MCP 返回错误：{data['error']}")
    return data.get("result") or {}, response


def _base_headers(server: McpServer) -> dict[str, str]:
    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    token = (server.config_json or {}).get("bearer_token")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    custom_headers = (server.config_json or {}).get("headers") or {}
    if isinstance(custom_headers, dict):
        for key, value in custom_headers.items():
            if str(key).lower() not in {"host", "content-length", "authorization"}:
                headers[str(key)] = str(value)
    return headers


def _rpc_modern(
    server: McpServer, method: str, params: dict[str, Any], settings: Settings
) -> dict:
    headers = _base_headers(server)
    headers["MCP-Protocol-Version"] = "2026-07-28"
    headers["Mcp-Method"] = method
    if method == "tools/call" and params.get("name"):
        headers["Mcp-Name"] = str(params["name"])
    request_params = {
        **params,
        "_meta": {
            "io.modelcontextprotocol/clientInfo": {
                "name": "deckly-ppt-agent",
                "version": "0.1.0",
            },
            "io.modelcontextprotocol/clientCapabilities": {},
        },
    }
    with httpx.Client(timeout=settings.mcp_timeout_seconds) as client:
        result, _ = _post_rpc(
            client,
            server.endpoint,
            headers,
            request_id=1,
            method=method,
            params=request_params,
        )
        return result


def _rpc_legacy(
    server: McpServer, method: str, params: dict[str, Any], settings: Settings
) -> dict:
    headers = _base_headers(server)
    try:
        with httpx.Client(timeout=settings.mcp_timeout_seconds) as client:
            _, initialize_response = _post_rpc(
                client,
                server.endpoint,
                headers,
                request_id=1,
                method="initialize",
                params={
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "deckly-ppt-agent", "version": "0.1.0"},
                },
            )
            session_id = initialize_response.headers.get("mcp-session-id")
            if session_id:
                headers["Mcp-Session-Id"] = session_id
            client.post(
                server.endpoint,
                headers=headers,
                json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            ).raise_for_status()
            result, _ = _post_rpc(
                client,
                server.endpoint,
                headers,
                request_id=2,
                method=method,
                params=params,
            )
            return result
    except httpx.HTTPError as exc:
        raise McpError(f"MCP 请求失败：{exc}") from exc


def _rpc(
    server: McpServer, method: str, params: dict[str, Any], settings: Settings
) -> dict:
    _validate_endpoint(server.endpoint, settings)
    mode = str((server.config_json or {}).get("protocol") or "auto")
    if mode == "legacy":
        return _rpc_legacy(server, method, params, settings)
    try:
        return _rpc_modern(server, method, params, settings)
    except httpx.HTTPStatusError as exc:
        # 旧服务会拒绝 2026 无状态请求；自动回退到 2025 握手协议。
        if mode == "modern" or exc.response.status_code not in {400, 404, 409, 422}:
            raise McpError(f"MCP 请求失败：{exc}") from exc
        return _rpc_legacy(server, method, params, settings)
    except McpError as exc:
        detail = str(exc).lower()
        if mode == "auto" and any(
            token in detail for token in ("unsupportedprotocolversion", "-32022")
        ):
            return _rpc_legacy(server, method, params, settings)
        raise
    except httpx.HTTPError as exc:
        raise McpError(f"MCP 请求失败：{exc}") from exc


def discover_tools(
    session: Session, server: McpServer, settings: Settings
) -> list[McpTool]:
    try:
        result = _rpc(server, "tools/list", {}, settings)
        definitions = result.get("tools") or []
        if not isinstance(definitions, list):
            raise McpError("MCP tools/list 返回格式无效")
        existing = {
            tool.name: tool
            for tool in session.scalars(
                select(McpTool).where(McpTool.server_id == server.id)
            ).all()
        }
        discovered: list[McpTool] = []
        names: set[str] = set()
        for raw in definitions[:100]:
            name = str(raw.get("name") or "").strip()
            if not name:
                continue
            names.add(name)
            tool = existing.get(name) or McpTool(server_id=server.id, name=name)
            tool.description = str(raw.get("description") or "")[:8000]
            tool.input_schema_json = raw.get("inputSchema") or {"type": "object"}
            if tool not in session:
                session.add(tool)
            discovered.append(tool)
        stale = delete(McpTool).where(McpTool.server_id == server.id)
        if names:
            stale = stale.where(McpTool.name.not_in(names))
        session.execute(stale)
        server.status = "connected"
        server.last_error = None
        server.last_checked_at = utcnow()
        session.commit()
        return discovered
    except Exception as exc:
        server.status = "error"
        server.last_error = str(exc)[:1000]
        server.last_checked_at = utcnow()
        session.commit()
        raise


def call_tool(
    session: Session, tool: McpTool, arguments: dict, role: str, settings: Settings
) -> dict:
    server = session.get(McpServer, tool.server_id)
    if not server or not server.enabled or not tool.enabled:
        raise McpError("MCP 服务或工具尚未启用")
    if role not in set(tool.allowed_roles_json or []):
        raise McpError(f"角色 {role} 无权调用工具 {tool.name}")
    schema = tool.input_schema_json or {"type": "object"}
    required = schema.get("required") or []
    missing = [name for name in required if name not in arguments]
    if missing:
        raise McpError(f"工具参数缺少必填字段：{', '.join(missing)}")
    if schema.get("additionalProperties") is False:
        allowed = set((schema.get("properties") or {}).keys())
        unknown = sorted(set(arguments) - allowed)
        if unknown:
            raise McpError(f"工具参数包含未知字段：{', '.join(unknown)}")
    return _rpc(
        server, "tools/call", {"name": tool.name, "arguments": arguments}, settings
    )
