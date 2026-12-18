# DDB Schemas

This directory contains first-party semantic contracts for DarbotDB integrations.

| File | Purpose |
|---|---|
| `kg_dv_schema.schema.json` | JSON Schema for Dataverse-aligned knowledge graph solution metadata. |
| `kg_dv_schema.json` | Canonical Dataverse solution/table definition for DDB knowledge graph storage. |
| `ac3_adaptive_agent_card.schema.json` | JSON Schema for Adaptive Card 3.0-style adaptive agent YAML cards. |
| `ac3_adaptive_agent_card.example.yaml` | Human-readable example card that follows the AC3 schema. |
| `schema_registry.json` | Registry of packaged schemas and deployable reference DDB manifests. |
| `lancedb_schema.schema.json` | JSON Schema contract for a typed DDB LanceDB catalog. |
| `lancedb_schema.json` | Complete 13-table reference catalog with 152 columns and index definitions. |
| `lancedb.py` | Catalog validation, Arrow schema generation, database creation, and index construction. |
| `reference_ddbs/*.json` | Deployable reference DDB manifests for KG, SQLite micro DB, and integration-index scenarios. |

## Design principles

- **Dataverse-aligned naming**: tables use Dataverse-style logical names, schema names, display names, primary name attributes, ownership type, columns, keys, relationships, and indexes.
- **Agent-first cards**: AC3 cards are YAML-friendly, schema-first, and suitable for adaptive agent workflows while preserving Adaptive Card-compatible body/action structure.
- **Clean separation**: Dataverse schema files describe persistent knowledge graph storage; AC3 files describe portable agent/human card payloads.
- **Interop-ready**: both schema families expose stable IDs and extension points for MCP tools, micro DBs, graph projection, and 3DKG scene rendering.

## Semantic metadata model

The Dataverse schema includes a portable metadata layer that is shared with AC3 cards:

| Metadata surface | Purpose |
|---|---|
| `semanticAttributes` | Catalog of relatable fields such as confidence, provenance, lineage, sensitivity, and semantic attributes. |
| `relationshipPatterns` | Presentation-ready graph path patterns such as `adaptive-card->evidence->entity` and `workflow->connector->integration-index`. |
| `metadataProfiles` | Named bundles for provenance, semantic relatability, and lineage fields. |
| `ddb_semanticattributesjson` | Per-record JSON payload for aliases, topics, capabilities, path patterns, and routing hints. |
| `ddb_relatableentitiesjson` | Card-level entity references that explain how a card should connect to graph entities. |
| `ddb_provenancejson` | Source, model, observation timestamp, URI, and hash metadata for auditability. |
| `ddb_lineagejson` | Agent, tool, workflow, and transformation steps that produced a graph fact. |

These fields make DDB graph records easier to relate across Dataverse, SQLite `.ddb` files, Arango/DDB graph collections, Qdrant vectors, MCP tools, and adaptive cards.

## Installer integration

Use the repository installer helper to publish schemas and seed a reference `.ddb` micro database:

```bash
python scripts/validate-schemas.py
python scripts/install-ddb-reference-schemas.py --target ~/.ddb/schemas --create-reference-microdb
```

The installed bundle includes `schema_registry.json`, the Dataverse and AC3 contracts, and all `reference_ddbs/*.json` manifests.

## LanceDB reference catalog

LanceDB uses application-defined Arrow schemas. This is DDB's full reference
catalog, not a dump of LanceDB's internal storage format. It includes every field
from all ten tables in `kg_dv_schema.json`:

| Tables | Purpose |
|---|---|
| `ddb_kgentity`, `ddb_kgrelationship` | Graph nodes, typed edges, evidence and confidence. |
| `ddb_adaptivecard`, `ddb_agentconfig`, `ddb_memoryzone`, `ddb_session` | Cards, agent configuration and scoped memory. |
| `ddb_manifest`, `ddb_connector`, `ddb_workflow`, `ddb_integrationindex` | Deployment, tools, workflows and cross-backend routing. |
| `ddb_document`, `ddb_chunk` | Source URIs, repository/commit references, content hashes and ordered text spans. |
| `ddb_embedding` | Precomputed vectors linked by `ddb_ownertable`/`ddb_ownerid`, text for full-text/hybrid search, model identity and provenance. |

Install from the repository root (tested with Python 3.12, LanceDB 0.41.0 and
PyArrow 26.0.1):

```powershell
uv venv --python 3.12 .venv-lancedb
uv pip install --python .venv-lancedb/Scripts/python.exe -e './ddb[lancedb,dev]'
.venv-lancedb/Scripts/python.exe scripts/validate-schemas.py
.venv-lancedb/Scripts/python.exe scripts/install-ddb-lancedb.py --path ./out/lancedb-reference --dimensions 384 --model my-embedding-model-v1
```

Set dimensions and the model ID/revision to match your actual embedding model.
The packaged 384-dimensional profile is a template, not a downloaded model.
There are no network model calls, API keys, or automatic embeddings. One catalog
represents one embedding space; use a separate database for a different model or
dimension, even when two models have the same vector width.

The installer creates missing tables and checks **all existing table schemas
before creating any missing ones**. It rejects incompatible types, nullability,
dimensions or model metadata; it never drops or overwrites tables. Creation of
multiple tables is resumable, not transactional. Plan schema migrations explicitly.

```python
import pyarrow as pa
from datetime import datetime, timezone
from schemas.lancedb import configured_catalog, create_reference_database, create_reference_indexes

catalog = configured_catalog(dimensions=3, model="example/manual-v1")
tables = create_reference_database("./out/lancedb-example", catalog)
table = tables["ddb_embedding"]
row = {
    "ddb_embeddingid": "embedding-1",
    "ddb_ownertable": "ddb_chunk", "ddb_ownerid": "chunk-1",
    "ddb_text": "DDB semantic memory", "ddb_model": "example/manual-v1",
    "ddb_vector": [1.0, 0.0, 0.0],
    "ddb_createdon": datetime.now(timezone.utc),
}
# Use an explicit schema so nullable columns and field metadata are retained.
table.add(pa.Table.from_pylist([row], schema=table.schema))
print(create_reference_indexes(tables, catalog))
nearest = table.search([1.0, 0.0, 0.0], vector_column_name="ddb_vector").metric("cosine").limit(5).to_list()
keywords = table.search("memory", query_type="fts", fts_columns="ddb_text").limit(5).to_list()
```

The example uses a synthetic vector; create its owner chunk/document before
using it as application data. The schema supplies **storage contracts**, not a
new DDB API/MCP backend or a migration of existing SQLite/Qdrant data.

Index definitions include BTREE, native FTS, and IVF_FLAT. Call
`create_reference_indexes` after ingestion or rerun the installer with `--indexes`.
Empty-table indexes and IVF_FLAT with fewer than 256 non-null vectors are reported
as deferred. Exact vector search still works before an ANN index exists. The
reference IVF_FLAT uses one partition; tune partition count for production data.
Use the configured distance metric for both indexing and search.

Arrow provides typed columns, UTC microsecond timestamps, nullability and fixed
float32 vector width. JSON payloads retain DDB's `*json` string fields; Picklist
values are int32 option codes, IDs/lookups are strings, and Decimal fields project
to float64 (not exact decimal arithmetic). Key uniqueness, alternate keys,
foreign-key/owner validity, JSON validity, string lengths, confidence ranges and
embedding model identity must be enforced by the ingesting application. Indexes
do not enforce those constraints. Sensitivity labels are metadata, not access
control. Supply finite vectors and avoid zero vectors with cosine distance.

References: [LanceDB Python SDK](https://lancedb.github.io/lancedb/python/python/)
and [LanceDB source](https://github.com/lancedb/lancedb).

