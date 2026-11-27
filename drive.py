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

SEARCH_TOOL = "search_files"
DOWNLOAD_TOOL = "download_file_content"
METADATA_TOOL = "get_file_metadata"

CSV_EXPORT_MIME = "text/csv"

_LOADABLE_MIME_CLAUSE = (
    "(mimeType = 'text/csv' or mimeType = 'application/vnd.google-apps.spreadsheet')"
)

_URL_ID_RE = re.compile(r"/d/([A-Za-z0-9_-]{10,})")
_BASE64_RE = re.compile(r"[A-Za-z0-9+/=\s]+")


def _connector_client() -> Any:
    return get_mistral_client(run_as=RunAs.EXECUTOR)


async def _call(tool_name: str, arguments: dict[str, Any]) -> Any:
    return await _connector_client().beta.connectors.call_tool_async(
        connector_id_or_name=CONNECTOR_NAME,
        tool_name=tool_name,
        arguments=arguments,
    )


def _block_texts(block: Any) -> list[str]:
    if isinstance(block, str):
        return [block]
    if isinstance(block, dict):
        text = block.get("text")
        return [text] if isinstance(text, str) and text else []
    text = getattr(block, "text", None)
    return [text] if isinstance(text, str) and text else []


def _payload(result: Any) -> dict[str, Any] | str:
    content = getattr(result, "content", None)
    if content is None and isinstance(result, dict):
        content = result.get("content")
    texts: list[str] = []
    for block in content or []:
        texts.extend(_block_texts(block))
    text = "\n".join(texts).strip()
    if not text:
        return ""
    try:
        parsed = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return text
    return parsed if isinstance(parsed, dict) else text


def _decode_content(payload: dict[str, Any] | str) -> str:
    if isinstance(payload, dict):
        for key in ("content", "file_content"):
            value = payload.get(key)
            if isinstance(value, str) and value:
                return _decode_base64_or_text(value)
        return json.dumps(payload, ensure_ascii=False)
    return _decode_base64_or_text(payload)


def _decode_base64_or_text(value: str) -> str:
    compact = "".join(value.split())
    if len(compact) < 24 or not _BASE64_RE.fullmatch(compact):
        return value
    try:
        return base64.b64decode(compact, validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError):
        return value


def _file_entries(payload: dict[str, Any] | str) -> list[dict[str, Any]]:
    if isinstance(payload, dict):
        files = payload.get("files")
        if isinstance(files, list):
            return [f for f in files if isinstance(f, dict)]
    return []


def extract_file_id(text: str) -> str | None:
    match = _URL_ID_RE.search(text)
    return match.group(1) if match else None


def _query_stem(file_query: str) -> str:
    stem = file_query.strip().rsplit("/", 1)[-1]
    stem = re.sub(r"\.(csv|xlsx|gsheet)$", "", stem, flags=re.IGNORECASE)
    return stem.strip().strip("'\"")


def _escape_drive_query(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


async def _search(query: str) -> list[dict[str, Any]]:
    drive_query = (
        f"title contains '{_escape_drive_query(query)}' and {_LOADABLE_MIME_CLAUSE}"
    )
    payload = _payload(await _call(SEARCH_TOOL, {"query": drive_query}))
    return _file_entries(payload)


async def _metadata(file_id: str) -> dict[str, Any]:
    payload = _payload(await _call(METADATA_TOOL, {"file_id": file_id}))
    return payload if isinstance(payload, dict) else {}


async def _download_csv(file_id: str) -> dict[str, Any]:
    payload = _payload(
        await _call(DOWNLOAD_TOOL, {"file_id": file_id, "export_mime_type": CSV_EXPORT_MIME})
    )
    title = payload.get("title") if isinstance(payload, dict) else None
    content = _decode_content(payload)
    return {"title": title or file_id, "content": content}


def _select_candidate(
    entries: list[dict[str, Any]], stem: str
) -> tuple[str, str] | dict[str, Any]:
    candidates = []
    for entry in entries:
        file_id = entry.get("id")
        title = entry.get("title") or ""
        if not file_id:
            continue
        candidates.append({"id": file_id, "title": title, "mime": entry.get("mime_type") or ""})
    if not candidates:
        return {}
    lowered = stem.casefold()
    csv_only = [c for c in candidates if c["mime"] == "text/csv"]
    pool = csv_only or candidates
    matching = [c for c in pool if lowered in c["title"].casefold()]
    pool = matching or pool
    if len(pool) > 1:
        return {"status": "ambiguous", "candidates": pool[:10]}
    chosen = pool[0]
    return chosen["id"], chosen["title"]


async def fetch_csv(file_query: str, file_id: str | None = None) -> dict[str, Any]:
    url_id = extract_file_id(file_query)
    if url_id:
        file_id = url_id

    if file_id:
        metadata = await _metadata(file_id)
        mime = metadata.get("mime_type") or ""
        if mime and mime not in (
            "text/csv",
            "application/vnd.google-apps.spreadsheet",
        ):
            raise RuntimeError(
                f"Le fichier '{metadata.get('title') or file_id}' est de type '{mime}' : "
                "seuls les fichiers CSV et les Google Sheets peuvent être chargés. "
                "Demandez à l'utilisateur une version CSV ou un Google Sheet."
            )
        file_name = metadata.get("title") or file_query or file_id
    else:
        stem = _query_stem(file_query)
        if not stem:
            raise RuntimeError("Le nom du fichier est vide.")
        selection = _select_candidate(await _search(stem), stem)
        if isinstance(selection, dict):
            if not selection:
                return {"status": "not_found", "query": file_query}
            return {"status": "ambiguous", "query": file_query, "candidates": selection["candidates"]}
        file_id, file_name = selection

    downloaded = await _download_csv(file_id)
    content = downloaded["content"]
    if not content:
        raise RuntimeError(
            f"Le contenu du fichier '{file_name}' est vide ou illisible en CSV."
        )
    return {"status": "loaded", "file_name": file_name, "content": content}
