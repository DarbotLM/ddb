"""Transactional canonical graph storage with DDB card/link/spatial projections.

These dedicated micro databases are owned by this API. The canonical payload is
authoritative; projections must not be edited by another writer.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from micro.schema import ALL_DDL, SCHEMA_VERSION


class RevisionConflict(Exception):
    pass


class KnowledgeStore:
    def __init__(self, root: Path):
        self.root = Path(root)

    def _path(self, key: str) -> Path:
        if not re.fullmatch(r"[a-z0-9_-][a-z0-9_.-]{0,99}", key):
            raise ValueError("Invalid graph storage key")
        return self.root / (key + ".ddb")

    def read(self, key: str):
        path = self._path(key)
        if not path.exists():
            return None
        with closing(sqlite3.connect(path, timeout=10)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='canonical_graph'").fetchone():
                return None
            row = db.execute("SELECT revision, payload FROM canonical_graph WHERE id=1").fetchone()
            return (row[0], json.loads(row[1])) if row else None

    def list(self):
        return [item[1] for path in sorted(self.root.glob("*.ddb"))
                if (item := self.read(path.stem)) is not None]

    @staticmethod
    def validate(graph: dict):
        if not isinstance(graph, dict) or not isinstance(graph.get("name"), str):
            raise ValueError("A named canonical graph is required")
        for field in ("nodes", "edges", "clusters"):
            items = graph.get(field, [])
            if not isinstance(items, list) or len(items) > 10000:
                raise ValueError("Graph collection limit is 10000")
            ids = [item.get("id") for item in items if isinstance(item, dict)]
            if len(ids) != len(items) or any(not isinstance(i, str) or not i or len(i) > 512 for i in ids) or len(set(ids)) != len(ids):
                raise ValueError("Graph IDs must be nonempty and unique")
        for node in graph.get("nodes", []):
            if not isinstance(node.get("name"), str):
                raise ValueError("Node name is required")
            pos = node.get("position")
            if pos is not None and (not isinstance(pos, dict) or any(
                isinstance(pos.get(axis), bool) or not isinstance(pos.get(axis), (int, float))
                or not math.isfinite(pos[axis]) for axis in ("x", "y", "z")
            )):
                raise ValueError("Coordinates must be finite")
        for edge in graph.get("edges", []):
            if not all(isinstance(edge.get(k), str) and edge[k] for k in ("sourceId", "targetId", "type")):
                raise ValueError("Edge endpoints and type are required")

    def write(self, key: str, graph: dict | None, expected: str | None):
        if graph is not None:
            self.validate(graph)
        path = self._path(key)
        self.root.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=10)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                db.execute("BEGIN IMMEDIATE")
                for ddl in ALL_DDL:
                    db.execute(ddl)
                db.execute("CREATE TABLE IF NOT EXISTS canonical_graph (id INTEGER PRIMARY KEY CHECK(id=1), revision TEXT NOT NULL, payload TEXT NOT NULL)")
                row = db.execute("SELECT revision FROM canonical_graph WHERE id=1").fetchone()
                if (row[0] if row else None) != expected:
                    raise RevisionConflict()
                # Only this API owns these files; replace all derived records in the same transaction.
                db.execute("DELETE FROM links")
                db.execute("DELETE FROM node_positions")
                db.execute("DELETE FROM cards")
                db.execute("DELETE FROM canonical_graph")
                if graph is None:
                    return None
                now = datetime.now(timezone.utc).isoformat()
                revision = uuid.uuid4().hex
                payload = json.dumps(graph, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
                db.execute("INSERT INTO canonical_graph VALUES (1,?,?)", (revision, payload))
                db.execute("INSERT OR REPLACE INTO meta VALUES ('schema_version',?)", (SCHEMA_VERSION,))
                db.execute("INSERT OR REPLACE INTO meta VALUES ('owner','darbot-memory-canonical')")
                for node in graph.get("nodes", []):
                    card = {"type": "AdaptiveCard", "version": "1.6",
                            "_ddb": {"id": node["id"], "card_type": "memory", "zone": node.get("scope"),
                                     "source": node.get("source"), "spatial": node.get("position")},
                            "body": [{"type": "TextBlock", "text": node["name"]},
                                     {"type": "TextBlock", "text": node.get("content") or "", "wrap": True}]}
                    encoded = json.dumps(card, ensure_ascii=False)
                    db.execute("""INSERT INTO cards(id,card_type,title,schema_json,content_md,tags,zone,created_at,updated_at,hash)
                                  VALUES (?,?,?,?,?,?,?,?,?,?)""",
                               (node["id"], node.get("type", "memory"), node["name"], encoded,
                                node.get("content"), json.dumps(node.get("tags", [])), node.get("scope"),
                                node.get("createdAt") or now, node.get("updatedAt") or now,
                                hashlib.sha256(encoded.encode()).hexdigest()))
                    if (pos := node.get("position")) is not None:
                        db.execute("INSERT INTO node_positions VALUES (?,?,?,?,?,?)",
                                   (node["id"], node.get("type", "memory"), pos["x"], pos["y"], pos["z"], now))
                for edge in graph.get("edges", []):
                    db.execute("INSERT INTO links(link_type,source_id,target_uri,metadata,created_at) VALUES (?,?,?,?,?)",
                               (edge["type"], edge["sourceId"], edge["targetId"], json.dumps(edge), edge.get("createdAt") or now))
                return revision

    def layout(self, key: str, scope: str, expected: str):
        from graph3d.models import Node3D, Edge3D, Graph3DSnapshot
        from graph3d.sync import Graph3DSync

        item = self.read(key)
        if item is None:
            raise KeyError(key)
        revision, graph = item
        if revision != expected:
            raise RevisionConflict()
        nodes = [n for n in graph["nodes"] if n.get("scope") == scope]
        if len(nodes) > 500:
            raise ValueError("Layout is limited to 500 nodes per scope")
        ids = {n["id"] for n in nodes}
        positioned = []
        for node in nodes:
            # Stable initialization, then the real DDB force-directed engine refines coordinates.
            digest = hashlib.sha256(node["id"].encode()).digest()
            pos = node.get("position") or {a: (int.from_bytes(digest[i*4:i*4+4], "big") / 2**32 - .5) * 100
                                         for i, a in enumerate(("x", "y", "z"))}
            positioned.append(Node3D(id=node["id"], node_type=node.get("type", "memory"),
                                      label=node["name"], **pos))
        edges = [Edge3D(id=e["id"], from_id=e["sourceId"], to_id=e["targetId"], edge_type=e["type"])
                 for e in graph["edges"] if e["sourceId"] in ids and e["targetId"] in ids
                 and e.get("scope") in (None, scope)]
        snapshot = Graph3DSync(layout_iterations=30).apply_layout(
            Graph3DSnapshot(nodes=positioned, edges=edges), jitter=False)
        positions = {n.id: {"x": n.x, "y": n.y, "z": n.z} for n in snapshot.nodes}
        for node in graph["nodes"]:
            if node["id"] in positions:
                node["position"] = positions[node["id"]]
        graph["updatedAt"] = datetime.now(timezone.utc).isoformat()
        return self.write(key, graph, revision), graph
