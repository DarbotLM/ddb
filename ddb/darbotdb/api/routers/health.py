import socket
import platform
from pathlib import Path
from urllib.parse import urlparse

from fastapi import APIRouter
from darbotdb.config import settings

router = APIRouter()

def graph_engine_reachable() -> bool:
    target = urlparse(settings.DDB_HOSTS)
    host = target.hostname or "127.0.0.1"
    port = target.port or 8529
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False

@router.get("/")
def health():
    root = Path(settings.MICRO_DATA_ROOT)
    databases = list(root.rglob("*.ddb")) if root.exists() else []
    reachable = graph_engine_reachable()
    return {
        "ok": True,
        "api": "darbotdb",
        "runtime": f"{platform.system().lower()}-native-python",
        "micro_databases": len(databases),
        "graph_engine": {
            "reachable": reachable,
            "host": settings.DDB_HOSTS,
            "database": settings.DDB_DATABASE,
        },
        "status": "healthy" if reachable else "degraded",
    }
