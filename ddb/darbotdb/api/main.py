import os
import platform
import socket
import time
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse
from uvicorn import run as uvicorn_run
from darbotdb.config import settings
from darbotdb.api.routers import health, aql, collections
from darbotdb.api.routers import micro, cards_router, memory, graph_router, triad_router
from darbotdb.api.routers import agui_router, manifests, scene, sessions, txt2kg_router
from darbotdb.api.routers import graph3d_router
from darbotdb.api.routers import knowledge

app = FastAPI(title="DarbotDB API", version="0.6.0")
started_at = time.monotonic()
requests_total = 0
request_errors_total = 0

@app.middleware("http")
async def record_requests(request: Request, call_next):
    global requests_total, request_errors_total
    requests_total += 1
    try:
        response = await call_next(request)
    except Exception:
        request_errors_total += 1
        raise
    if response.status_code >= 500:
        request_errors_total += 1
    return response

# Core DarbotDB routers backed by the DDB graph engine
app.include_router(health.router, prefix="/health", tags=["health"])
app.include_router(aql.router, prefix="/v1/aql", tags=["aql"])
app.include_router(collections.router, prefix="/v1", tags=["collections"])

# DDB extension routers
app.include_router(micro.router, prefix="/v1/micro", tags=["micro"])
app.include_router(cards_router.router, prefix="/v1/cards", tags=["cards"])
app.include_router(memory.router, prefix="/v1/memory", tags=["memory"])
app.include_router(graph_router.router, prefix="/v1/graph", tags=["graph"])
app.include_router(triad_router.router, prefix="/v1/triad", tags=["triad"])

# Native session, manifest, and scene APIs
app.include_router(sessions.router, prefix="/v1/sessions", tags=["sessions"])
app.include_router(manifests.router, prefix="/v1/manifests", tags=["manifests"])
app.include_router(scene.router, prefix="/v1/scenes", tags=["scenes"])

# 3D knowledge graph
app.include_router(graph3d_router.router, prefix="/v1/3dkg", tags=["3dkg"])
app.include_router(knowledge.router, prefix="/v1/knowledge", tags=["canonical-memory"])

# AG-UI protocol (SSE streaming agent sessions)
app.include_router(agui_router.router, prefix="/v1/agui", tags=["agui"])

# txt2kg knowledge graph bridge (darbot@10.1.8.69)
app.include_router(txt2kg_router.router, prefix="/v1/txt2kg", tags=["txt2kg"])

def _graph_engine_up() -> int:
    target = urlparse(settings.DDB_HOSTS)
    try:
        with socket.create_connection(
            (target.hostname or "127.0.0.1", target.port or 8529),
            timeout=0.5,
        ):
            return 1
    except OSError:
        return 0

@app.get("/metrics", include_in_schema=False)
def metrics() -> PlainTextResponse:
    root = Path(settings.MICRO_DATA_ROOT)
    databases = list(root.rglob("*.ddb")) if root.exists() else []
    database_bytes = sum(path.stat().st_size for path in databases if path.exists())
    node = (os.environ.get("COMPUTERNAME") or socket.gethostname()).lower()
    labels = f'node="{node}",service="darbotdb-api",runtime="{platform.system().lower()}-native-python"'
    payload = "\n".join(
        [
            "# HELP ddb_api_up DDB API process is running.",
            "# TYPE ddb_api_up gauge",
            f"ddb_api_up{{{labels}}} 1",
            "# HELP ddb_api_uptime_seconds DDB API process uptime.",
            "# TYPE ddb_api_uptime_seconds gauge",
            f"ddb_api_uptime_seconds{{{labels}}} {time.monotonic() - started_at:.3f}",
            "# HELP ddb_api_requests_total DDB API requests.",
            "# TYPE ddb_api_requests_total counter",
            f"ddb_api_requests_total{{{labels}}} {requests_total}",
            "# HELP ddb_api_request_errors_total DDB API request errors.",
            "# TYPE ddb_api_request_errors_total counter",
            f"ddb_api_request_errors_total{{{labels}}} {request_errors_total}",
            "# HELP ddb_micro_databases Node-local SQLite micro database count.",
            "# TYPE ddb_micro_databases gauge",
            f"ddb_micro_databases{{{labels}}} {len(databases)}",
            "# HELP ddb_micro_database_bytes Node-local SQLite micro database bytes.",
            "# TYPE ddb_micro_database_bytes gauge",
            f"ddb_micro_database_bytes{{{labels}}} {database_bytes}",
            "# HELP ddb_graph_engine_up Local DDB graph engine TCP reachability.",
            "# TYPE ddb_graph_engine_up gauge",
            f"ddb_graph_engine_up{{{labels}}} {_graph_engine_up()}",
            "",
        ]
    )
    return PlainTextResponse(payload, media_type="text/plain; version=0.0.4")


def run():
    uvicorn_run("darbotdb.api.main:app", host="0.0.0.0", port=settings.API_PORT, reload=False)
