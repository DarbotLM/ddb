from __future__ import annotations

import json
from copy import deepcopy
from datetime import datetime, timezone

import pytest

from schemas import schema_path
from schemas.lancedb import (arrow_schemas, configured_catalog, create_reference_database,
                             create_reference_indexes, load_catalog, validate_catalog)


def test_catalog_covers_every_canonical_table_and_column():
    catalog = load_catalog()
    validate_catalog(catalog)
    kg = json.loads(schema_path("kg_dv_schema.json").read_text(encoding="utf-8"))
    tables = {t["name"]: t for t in catalog["tables"]}
    for canonical in kg["tables"]:
        table = tables[canonical["logicalName"]]
        assert table["primaryKey"] == canonical["primaryIdAttribute"]
        fields = {f["name"]: f for f in table["fields"]}
        assert set(fields) == {c["logicalName"] for c in canonical["columns"]}
        for column in canonical["columns"]:
            assert fields[column["logicalName"]]["sourceType"] == column["type"]
            assert fields[column["logicalName"]]["nullable"] == (
                column.get("requiredLevel") not in {"SystemRequired", "ApplicationRequired"})
    assert {"ddb_document", "ddb_chunk", "ddb_embedding"} <= tables.keys()


@pytest.mark.parametrize("mutation", ["duplicate_table", "duplicate_field", "missing_key",
                                   "bad_reference", "bad_profile", "bad_index"])
def test_invalid_catalog_rejected(mutation):
    catalog = deepcopy(load_catalog())
    table = catalog["tables"][0]
    if mutation == "duplicate_table":
        catalog["tables"].append(deepcopy(table))
    elif mutation == "duplicate_field":
        table["fields"].append(deepcopy(table["fields"][0]))
    elif mutation == "missing_key":
        table["primaryKey"] = "missing"
    elif mutation == "bad_reference":
        table["fields"][0]["references"] = {"table": "missing", "field": "id"}
    elif mutation == "bad_profile":
        catalog["tables"][-1]["fields"][7]["vectorProfile"] = "missing"
    else:
        table["indexes"][0]["type"] = "IVF_FLAT"
    with pytest.raises(ValueError):
        validate_catalog(catalog)


@pytest.mark.parametrize("dimensions", [0, -1, 1.5, True, 65537])
def test_invalid_dimensions_rejected(dimensions):
    from jsonschema import ValidationError
    with pytest.raises(ValidationError):
        configured_catalog(dimensions=dimensions)


def test_arrow_types():
    pa = pytest.importorskip("pyarrow")
    schemas = arrow_schemas(configured_catalog(dimensions=3, model="test/model-v1"))
    assert schemas["ddb_embedding"].field("ddb_vector").type == pa.list_(pa.float32(), 3)
    assert not schemas["ddb_embedding"].field("ddb_vector").nullable
    assert schemas["ddb_document"].field("ddb_createdon").type == pa.timestamp("us", tz="UTC")
    assert schemas["ddb_kgrelationship"].field("ddb_relationshiptype").type == pa.int32()


def embedding_row(identifier, text, vector):
    return {"ddb_embeddingid": identifier, "ddb_ownertable": "ddb_chunk",
            "ddb_ownerid": "chunk-" + identifier, "ddb_text": text, "ddb_model": "test/model-v1",
            "ddb_vector": vector, "ddb_createdon": datetime.now(timezone.utc)}


def test_real_database_roundtrip_indexes_and_schema_drift(tmp_path):
    pytest.importorskip("lancedb")
    pa = pytest.importorskip("pyarrow")
    catalog = configured_catalog(dimensions=3, model="test/model-v1")
    tables = create_reference_database(tmp_path / "catalog", catalog)
    assert len(tables) == 13
    assert all(r["status"] == "deferred-empty" for r in create_reference_indexes(tables, catalog))
    table = tables["ddb_embedding"]
    rows = [embedding_row("a", "semantic graph", [1., 0., 0.]),
            embedding_row("b", "audio pipeline", [0., 1., 0.])]
    table.add(pa.Table.from_pylist(rows, schema=table.schema))
    assert table.search([1., 0., 0.], vector_column_name="ddb_vector").metric("cosine").limit(1).to_list()[0]["ddb_embeddingid"] == "a"
    reports = create_reference_indexes(tables, catalog)
    assert any(r["status"] == "deferred-training-rows" for r in reports)
    assert table.search("semantic", query_type="fts", fts_columns="ddb_text").to_list()[0]["ddb_embeddingid"] == "a"
    reopened = create_reference_database(tmp_path / "catalog", catalog)
    assert reopened["ddb_embedding"].count_rows() == 2
    assert any(r["status"] == "exists" for r in create_reference_indexes(reopened, catalog))
    for other in [configured_catalog(dimensions=4, model="test/model-v1"),
                  configured_catalog(dimensions=3, model="test/model-v2")]:
        with pytest.raises(ValueError, match="Schema mismatch"):
            create_reference_database(tmp_path / "catalog", other)
    assert table.count_rows() == 2
    with pytest.raises((ValueError, pa.ArrowInvalid)):
        table.add(pa.Table.from_pylist([embedding_row("bad", "invalid", [1., 0.])], schema=table.schema))


def test_vector_index_build_and_search(tmp_path):
    pytest.importorskip("lancedb")
    pa = pytest.importorskip("pyarrow")
    catalog = configured_catalog(dimensions=3, model="test/model-v1")
    tables = create_reference_database(tmp_path / "indexed", catalog)
    table = tables["ddb_embedding"]
    rows = [embedding_row(str(i), f"record {i}", [1., float(i) / 256, 0.5]) for i in range(256)]
    table.add(pa.Table.from_pylist(rows, schema=table.schema))
    report = create_reference_indexes(tables, catalog)
    assert any(r["type"] == "IVF_FLAT" and r["status"] == "created" for r in report)
    assert table.search([1., 0., 0.5], vector_column_name="ddb_vector").metric("cosine").limit(1).to_list()[0]["ddb_embeddingid"] == "0"
