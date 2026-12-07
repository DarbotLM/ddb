"""Loopback-only, bearer-protected canonical memory API; disabled without a token."""

import hmac
import ipaddress
import json
import os
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from darbotdb.config import settings
from micro.knowledge import KnowledgeStore, RevisionConflict


def store():
    return KnowledgeStore(Path(settings.MICRO_DATA_ROOT) / "knowledge")


def authorize(request: Request):
    token = os.environ.get("DDB_MEMORY_TOKEN", "")
    if not token:
        raise HTTPException(503, "Canonical memory API is not configured")
    try:
        local = request.client is not None and ipaddress.ip_address(request.client.host).is_loopback
    except ValueError:
        local = False
    if not local or "origin" in request.headers:
        raise HTTPException(403)
    if not hmac.compare_digest(request.headers.get("authorization", ""), "Bearer " + token):
        raise HTTPException(401)


router = APIRouter(dependencies=[Depends(authorize)])


async def body(request: Request):
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > 20_000_000:
            raise HTTPException(413)
    try:
        return json.loads(data)
    except (ValueError, UnicodeError):
        raise HTTPException(400, "Invalid JSON")


def expected(request: Request):
    if request.headers.get("if-none-match") == "*":
        return None
    revision = request.headers.get("if-match")
    if not revision:
        raise HTTPException(428, "A revision precondition is required")
    return revision.strip('"')


async def invoke(action, *args):
    try:
        return await run_in_threadpool(action, *args)
    except RevisionConflict:
        raise HTTPException(412, "Graph revision changed")
    except (ValueError, TypeError):
        raise HTTPException(400, "Invalid canonical graph request")
    except KeyError:
        raise HTTPException(404)


@router.get("")
async def list_graphs():
    return await invoke(store().list)


@router.get("/{key}")
async def get_graph(key: str):
    item = await invoke(store().read, key)
    if item is None:
        raise HTTPException(404)
    return JSONResponse(item[1], headers={"ETag": '"' + item[0] + '"'})


@router.put("/{key}")
async def put_graph(key: str, request: Request):
    graph = await body(request)
    if not isinstance(graph, dict):
        raise HTTPException(400)
    revision = await invoke(store().write, key, graph, expected(request))
    return JSONResponse({"revision": revision}, headers={"ETag": '"' + revision + '"'})


@router.delete("/{key}")
async def delete_graph(key: str, request: Request):
    await invoke(store().write, key, None, expected(request))
    return JSONResponse({"deleted": True})


@router.post("/{key}/layout")
async def layout_graph(key: str, request: Request):
    payload = await body(request)
    scope = payload.get("scope") if isinstance(payload, dict) else None
    if not isinstance(scope, str) or not scope or len(scope) > 200:
        raise HTTPException(400, "An exact scope is required")
    revision, graph = await invoke(store().layout, key, scope, expected(request))
    return JSONResponse(graph, headers={"ETag": '"' + revision + '"'})
