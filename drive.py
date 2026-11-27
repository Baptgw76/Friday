from __future__ import annotations

import base64
import binascii
import json
import re
import urllib.request
from typing import Any

from mistralai.workflows.client import get_mistral_client
from mistralai.workflows.core.auth import RunAs

CONNECTOR_NAME = "google_drive_mcp"

_SEARCH_HINTS = ("search", "find", "list", "query")
_READ_HINTS = ("export", "download", "read", "content", "get")
_EXCLUDE_HINTS = ("create", "write", "upload", "delete", "update", "move", "rename", "share", "permission")
_ID_ARG_HINTS = ("file_id", "fileid", "document_id", "id")
_QUERY_ARG_HINTS = ("query", "name", "filename", "file_name", "search", "text", "q")

_URL_RE = re.compile(r"https?://\S+")


def _connector_client() -> Any:
    return get_mistral_client(run_as=RunAs.EXECUTOR)


def _tool_name(tool: Any) -> str:
    if isinstance(tool, dict):
        return str(tool.get("name", ""))
    return str(getattr(tool, "name", ""))


def _tool_properties(tool: Any) -> dict[str, Any]:
    schema: Any = None
    if isinstance(tool, dict):
        schema = tool.get("input_schema") or tool.get("inputSchema") or tool.get("parameters")
    else:
        schema = (
            getattr(tool, "input_schema", None)
            or getattr(tool, "inputSchema", None)
            or getattr(tool, "parameters", None)
        )
    if isinstance(schema, dict):
        properties = schema.get("properties")
        if isinstance(properties, dict):
            return properties
    return {}


def _score(name: str, hints: tuple[str, ...]) -> int:
    lowered = name.casefold()
    if any(h in lowered for h in _EXCLUDE_HINTS):
        return -1
    return sum(1 for h in hints if h in lowered)


def _pick_tool(tools: list[Any], hints: tuple[str, ...], minimum: int = 1) -> Any | None:
    best = None
    best_score = minimum - 1
    for tool in tools:
        score = _score(_tool_name(tool), hints)
        if score > best_score:
            best = tool
            best_score = score
    return best


def _first_arg(properties: dict[str, Any], hints: tuple[str, ...]) -> str | None:
    for hint in hints:
        for prop in properties:
            if hint in prop.casefold().replace("-", "_"):
                return prop
    return None


async def _call(tool_name: str, arguments: dict[str, Any]) -> Any:
    return await _connector_client().beta.connectors.call_tool_async(
        connector_id_or_name=CONNECTOR_NAME,
        tool_name=tool_name,
        arguments=arguments,
    )


def _texts_from_block(block: Any) -> list[str]:
    if isinstance(block, str):
        return [block]
    if isinstance(block, dict):
        text = block.get("text")
        return [text] if isinstance(text, str) and text else []
    text = getattr(block, "text", None)
    return [text] if isinstance(text, str) and text else []


def _extract_text(result: Any) -> str:
    content = getattr(result, "content", None)
    if content is None and isinstance(result, dict):
        content = result.get("content")
    parts: list[str] = []
    for block in content or []:
        parts.extend(_texts_from_block(block))
    return "\n".join(parts).strip()


def _looks_like_url(text: str) -> bool:
    return bool(_URL_RE.match(text)) and "\n" not in text and "," not in text


def _fetch_url(url: str) -> str:
    request = urllib.request.Request(url, headers={"Accept": "text/csv,text/plain,*/*"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read().decode("utf-8", errors="replace")


def _maybe_decode_base64(text: str) -> str:
    compact = "".join(text.split())
    if len(compact) < 24 or not re.fullmatch(r"[A-Za-z0-9+/=]+", compact):
        return text
    try:
        decoded = base64.b64decode(compact, validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError):
        return text
    return decoded if "," in decoded or "\n" in decoded else text


def _walk_json(value: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(value, dict):
        if _looks_like_file_entry(value):
            found.append(value)
        for child in value.values():
            found.extend(_walk_json(child))
    elif isinstance(value, list):
        for child in value:
            found.extend(_walk_json(child))
    return found


def _looks_like_file_entry(entry: dict[str, Any]) -> bool:
    keys = {k.casefold() for k in entry}
    has_id = any("id" in k for k in keys)
    has_name = any("name" in k or "title" in k for k in keys)
    return has_id and has_name


def _candidates(text: str) -> list[dict[str, str]]:
    try:
        parsed = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return []
    candidates = []
    for entry in _walk_json(parsed):
        id_key = next((k for k in entry if "id" in k.casefold()), None)
        name_key = next(
            (k for k in entry if "name" in k.casefold() or "title" in k.casefold()), None
        )
        if id_key and name_key:
            candidates.append({"id": str(entry[id_key]), "name": str(entry[name_key])})
    return candidates


async def _discover_tools() -> tuple[Any, Any, list[Any]]:
    response = await _connector_client().beta.connectors.list_tools_async(
        connector_id_or_name=CONNECTOR_NAME
    )
    tools: list[Any] = list(getattr(response, "tools", None) or [])
    if not tools and isinstance(response, dict):
        tools = list(response.get("tools") or [])
    if not tools:
        raise RuntimeError(
            f"Le connecteur '{CONNECTOR_NAME}' n'expose aucun outil. "
            "Vérifiez la connexion du connecteur dans Mistral Studio."
        )
    search_tool = _pick_tool(tools, _SEARCH_HINTS)
    read_tool = _pick_tool(tools, _READ_HINTS)
    if read_tool is None:
        raise RuntimeError(
            f"Aucun outil de lecture trouvé sur le connecteur '{CONNECTOR_NAME}' "
            f"(outils : {', '.join(_tool_name(t) for t in tools)})."
        )
    return search_tool, read_tool, tools


async def fetch_csv(file_query: str, file_id: str | None = None) -> dict[str, Any]:
    search_tool, read_tool, tools = await _discover_tools()
    if not file_id:
        if search_tool is None:
            raise RuntimeError(
                f"Aucun outil de recherche trouvé sur le connecteur '{CONNECTOR_NAME}' "
                f"(outils : {', '.join(_tool_name(t) for t in tools)})."
            )
        search_props = _tool_properties(search_tool)
        query_arg = _first_arg(search_props, _QUERY_ARG_HINTS)
        arguments: dict[str, Any] = {query_arg: file_query} if query_arg else {"query": file_query}
        candidates = _candidates(_extract_text(await _call(_tool_name(search_tool), arguments)))
        if not candidates:
            return {"status": "not_found", "query": file_query}
        csv_candidates = [
            c for c in candidates if c["name"].casefold().endswith(".csv")
        ] or candidates
        if len(csv_candidates) > 1:
            lowered = file_query.casefold().strip()
            narrowed = [
                c
                for c in csv_candidates
                if lowered in c["name"].casefold() or c["name"].casefold().endswith(".csv")
            ]
            csv_candidates = narrowed or csv_candidates
        if len(csv_candidates) > 1:
            return {"status": "ambiguous", "query": file_query, "candidates": csv_candidates[:10]}
        file_id = csv_candidates[0]["id"]
        file_name = csv_candidates[0]["name"]
    else:
        file_name = file_query or file_id

    read_props = _tool_properties(read_tool)
    id_arg = _first_arg(read_props, _ID_ARG_HINTS)
    if id_arg is None:
        id_arg = next(iter(read_props), "file_id")
    result = await _call(_tool_name(read_tool), {id_arg: file_id})
    text = _extract_text(result)
    if _looks_like_url(text):
        text = _fetch_url(text)
    else:
        text = _maybe_decode_base64(text)
    return {"status": "loaded", "file_name": file_name, "content": text}
