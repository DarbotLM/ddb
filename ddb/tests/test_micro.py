"""Tests for the DDB micro database module."""

import json
from pathlib import Path

import pytest
import pytest_asyncio

from micro.engine import MicroDB
from micro.manager import MicroDBManager
from micro.schema import SCHEMA_VERSION
from micro.knowledge import KnowledgeStore, RevisionConflict
import sqlite3


@pytest_asyncio.fixture
async def db(tmp_path: Path):
    path = tmp_path / "test.ddb"
    async with MicroDB(path) as _db:
        yield _db


@pytest.fixture
def manager(tmp_path: Path):
    return MicroDBManager(tmp_path)


# -- schema ------------------------------------------------------------------

def test_canonical_graph_revision_and_atomic_projections(tmp_path):
    store = KnowledgeStore(tmp_path)
    graph = {"name": "g", "nodes": [{"id": "a", "name": "Alpha", "scope": "repository:example/one",
                                    "position": {"x": 1, "y": 2, "z": 3}, "properties": {"source": "retained"}}],
             "edges": [], "clusters": [], "metadata": {"retained": True}}
    revision = store.write("g", graph, None)
    assert KnowledgeStore(tmp_path).read("g") == (revision, graph)
    with pytest.raises(RevisionConflict):
        store.write("g", {**graph, "nodes": []}, None)
    assert store.read("g")[1] == graph
    with sqlite3.connect(tmp_path / "g.ddb") as db:
        assert db.execute("SELECT id,zone FROM cards").fetchone() == ("a", "repository:example/one")
        assert db.execute("SELECT x,y,z FROM node_positions").fetchone() == (1, 2, 3)
    with pytest.raises(ValueError):
        store.write("../escape", graph, None)
    revision2 = store.write("g", {**graph, "nodes": []}, revision)
    assert revision2 != revision
    with sqlite3.connect(tmp_path / "g.ddb") as db:
        assert db.execute("SELECT COUNT(*) FROM cards").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM node_positions").fetchone()[0] == 0
    store.write("g", None, revision2)
    assert store.list() == []


def test_canonical_layout_preserves_other_scopes_and_provenance(tmp_path):
    store = KnowledgeStore(tmp_path)
    graph = {"name": "g", "nodes": [
        {"id": "a", "name": "A", "scope": "repository:example/one", "source": "source:a"},
        {"id": "b", "name": "B", "scope": "repository:example/one", "source": "source:b"},
        {"id": "c", "name": "C", "scope": "repository:example/two", "position": {"x": 9, "y": 8, "z": 7}}],
        "edges": [{"id": "e", "sourceId": "a", "targetId": "b", "type": "depends_on", "fact": "A needs B"}]}
    revision = store.write("g", graph, None)
    new_revision, laid_out = store.layout("g", "repository:example/one", revision)
    assert laid_out["nodes"][0]["position"] != laid_out["nodes"][1]["position"]
    assert laid_out["nodes"][0]["source"] == "source:a"
    assert laid_out["nodes"][2] == graph["nodes"][2]
    assert laid_out["edges"] == graph["edges"]
    assert KnowledgeStore(tmp_path).read("g")[0] == new_revision
    with pytest.raises(RevisionConflict):
        store.layout("g", "repository:example/one", revision)


@pytest.mark.asyncio
async def test_canonical_http_auth_and_preconditions(tmp_path, monkeypatch):
    import httpx
    from fastapi import FastAPI
    from darbotdb.api.routers import knowledge
    monkeypatch.setenv("DDB_MEMORY_TOKEN", "test-only-credential")
    monkeypatch.setattr(knowledge.settings, "MICRO_DATA_ROOT", str(tmp_path))
    app = FastAPI()
    app.include_router(knowledge.router, prefix="/v1/knowledge")
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 1234))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.get("/v1/knowledge")).status_code == 401
        client.headers["Authorization"] = "Bearer test-only-credential"
        graph = {"name": "g", "nodes": [], "edges": []}
        assert (await client.put("/v1/knowledge/g", json=graph)).status_code == 428
        assert (await client.put("/v1/knowledge/g", json=graph, headers={"If-None-Match": "*"})).status_code == 200
        response = await client.get("/v1/knowledge/g")
        assert response.json() == graph
        assert response.headers["etag"]
        assert (await client.put("/v1/knowledge/g", json=graph, headers={"If-None-Match": "*"})).status_code == 412
        assert (await client.get("/v1/knowledge", headers={"Origin": "https://example.org"})).status_code == 403
        monkeypatch.delenv("DDB_MEMORY_TOKEN")
        assert (await client.get("/v1/knowledge")).status_code == 503

@pytest.mark.asyncio
async def test_create_micro_db(tmp_path: Path):
    path = tmp_path / "new.ddb"
    db = MicroDB(path)
    await db.create(agent_id="agent-1")
    assert path.exists()
    ver = await db.get_meta("schema_version")
    assert ver == SCHEMA_VERSION
    agent = await db.get_meta("agent_id")
    assert agent == "agent-1"
    await db.close()


@pytest.mark.asyncio
async def test_open_existing(tmp_path: Path):
    path = tmp_path / "existing.ddb"
    db = MicroDB(path)
    await db.create()
    await db.close()
    db2 = MicroDB(path)
    await db2.open()
    ver = await db2.get_meta("schema_version")
    assert ver == SCHEMA_VERSION
    await db2.close()


# -- turns -------------------------------------------------------------------

@pytest.mark.asyncio
async def test_insert_and_get_turn(db: MicroDB):
    turn = {
        "conversation_id": "conv-1",
        "turn_number": 1,
        "role": "user",
        "content": "Hello world",
        "model": "claude-opus-4-6",
    }
    row_id = await db.insert_turn(turn)
    assert row_id == 1

    turns = await db.get_turns("conv-1")
    assert len(turns) == 1
    assert turns[0]["content"] == "Hello world"
    assert turns[0]["hash"] is not None


@pytest.mark.asyncio
async def test_turn_hash_deterministic(db: MicroDB):
    turn = {
        "conversation_id": "conv-1",
        "turn_number": 1,
        "role": "user",
        "content": "Same content",
    }
    await db.insert_turn(turn)
    turns = await db.get_turns("conv-1")
    hash1 = turns[0]["hash"]
    assert len(hash1) == 64  # SHA256 hex


# -- cards -------------------------------------------------------------------

@pytest.mark.asyncio
async def test_insert_and_search_card(db: MicroDB):
    card = {
        "id": "card-001",
        "card_type": "memory",
        "title": "API Rate Limiting Pattern",
        "schema_json": {"type": "AdaptiveCard", "body": []},
        "content_md": "Discovered a rate limiting pattern in the API gateway",
        "tags": ["api", "pattern", "rate-limit"],
        "zone": "engineering",
    }
    await db.insert_card(card)

    fetched = await db.get_card("card-001")
    assert fetched is not None
    assert fetched["title"] == "API Rate Limiting Pattern"
    assert fetched["hash"] is not None

    results = await db.search_cards("rate limiting")
    assert len(results) >= 1
    assert results[0]["id"] == "card-001"


@pytest.mark.asyncio
async def test_card_tree(db: MicroDB):
    parent = {
        "id": "root",
        "card_type": "index",
        "title": "Root Index",
        "schema_json": "{}",
    }
    child1 = {
        "id": "child-1",
        "card_type": "memory",
        "title": "Child Memory 1",
        "schema_json": "{}",
        "parent_card_id": "root",
    }
    child2 = {
        "id": "child-2",
        "card_type": "memory",
        "title": "Child Memory 2",
        "schema_json": "{}",
        "parent_card_id": "root",
    }
    grandchild = {
        "id": "grandchild-1",
        "card_type": "observation",
        "title": "Grandchild Observation",
        "schema_json": "{}",
        "parent_card_id": "child-1",
    }
    for c in (parent, child1, child2, grandchild):
        await db.insert_card(c)

    tree = await db.get_card_tree("root", depth=2)
    assert len(tree) == 4
    depths = {t["id"]: t["_depth"] for t in tree}
    assert depths["root"] == 0
    assert depths["child-1"] == 1
    assert depths["grandchild-1"] == 2


# -- thoughts ---------------------------------------------------------------

@pytest.mark.asyncio
async def test_insert_thought(db: MicroDB):
    thought = {
        "thought_number": 1,
        "total_thoughts": 3,
        "perspective": "observer",
        "thought": "The API returns 429 status codes under load",
        "assumptions": [],
        "observations": ["Measured 429 responses at 100 req/s"],
        "verification_level": "artifact",
    }
    row_id = await db.insert_thought(thought)
    assert row_id == 1

    thoughts = await db.get_thoughts("observer")
    assert len(thoughts) == 1
    assert thoughts[0]["perspective"] == "observer"


@pytest.mark.asyncio
async def test_thoughts_filter(db: MicroDB):
    for perspective in ("observer", "orchestrator", "synthesizer"):
        await db.insert_thought({
            "thought_number": 1,
            "total_thoughts": 1,
            "perspective": perspective,
            "thought": f"Thinking as {perspective}",
            "verification_level": "none",
        })
    all_thoughts = await db.get_thoughts()
    assert len(all_thoughts) == 3
    obs = await db.get_thoughts("observer")
    assert len(obs) == 1


# -- meta --------------------------------------------------------------------

@pytest.mark.asyncio
async def test_meta(db: MicroDB):
    await db.set_meta("custom_key", "custom_value")
    val = await db.get_meta("custom_key")
    assert val == "custom_value"
    # overwrite
    await db.set_meta("custom_key", "updated")
    val = await db.get_meta("custom_key")
    assert val == "updated"


# -- links -------------------------------------------------------------------

@pytest.mark.asyncio
async def test_insert_and_get_links(db: MicroDB):
    await db.insert_link({
        "link_type": "graph_node",
        "source_id": "card-001",
        "target_uri": "darbotdb://ddb/cards/card-key",
    })
    await db.insert_link({
        "link_type": "micro_db",
        "source_id": "card-001",
        "target_uri": "ddb://agent-2",
    })
    links = await db.get_links(source_id="card-001")
    assert len(links) == 2
    graph_links = await db.get_links(link_type="graph_node")
    assert len(graph_links) == 1


# -- manager -----------------------------------------------------------------

@pytest.mark.asyncio
async def test_manager_lifecycle(manager: MicroDBManager):
    db = await manager.create_agent_db("agent-alpha", owner="darbot")
    assert db.path.exists()
    agent_id = await db.get_meta("agent_id")
    assert agent_id == "agent-alpha"
    await db.close()

    dbs = manager.list_dbs()
    assert any("agent-alpha" in str(p) for p in dbs)

    db2 = await manager.open_db(db.path)
    assert await db2.get_meta("agent_id") == "agent-alpha"
    await db2.close()

    await manager.delete_db(db.path)
    assert not db.path.exists()


@pytest.mark.asyncio
async def test_api_query_persists_writes(manager: MicroDBManager, monkeypatch):
    from darbotdb.api.routers import micro

    monkeypatch.setattr(micro, "_manager", manager)
    db = await manager.create_agent_db("api-agent")
    await db.close()

    await micro.micro_query(
        "api-agent",
        micro.MicroQueryRequest(
            sql="INSERT INTO meta(key, value) VALUES (?, ?)",
            params=["api-write", "persisted"],
        ),
    )
    async with MicroDB(db.path) as reopened:
        assert await reopened.get_meta("api-write") == "persisted"


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint", ["query", "status"])
async def test_api_reader_closes_database_on_open_error(manager: MicroDBManager, monkeypatch, endpoint):
    from fastapi import HTTPException

    from darbotdb.api.routers import micro

    monkeypatch.setattr(micro, "_manager", manager)
    db = await manager.create_agent_db("api-agent")
    await db.set_meta("schema_version", "999.0")
    await db.close()
    opened = []

    def track_db(path):
        connection = MicroDB(path)
        opened.append(connection)
        return connection

    monkeypatch.setattr(micro, "MicroDB", track_db)
    try:
        if endpoint == "query":
            with pytest.raises(HTTPException) as exc:
                await micro.micro_query("api-agent", micro.MicroQueryRequest(sql="SELECT 1"))
            assert exc.value.status_code == 400
        else:
            with pytest.raises(ValueError, match="Schema mismatch"):
                await micro.micro_status("api-agent")
        assert opened[0]._conn is None
    finally:
        for connection in opened:
            await connection.close()
