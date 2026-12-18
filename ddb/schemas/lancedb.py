"""DDB's portable LanceDB catalog and explicit Arrow schemas.

LanceDB is optional. Importing or validating the catalog needs only jsonschema;
building Arrow schemas or creating tables needs the ``lancedb`` extra.
"""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

from . import schema_path


def load_catalog() -> dict:
    return json.loads(schema_path("lancedb_schema.json").read_text(encoding="utf-8"))


def validate_catalog(catalog: dict) -> None:
    """Check the JSON contract and cross-table references before any writes."""
    from jsonschema import Draft202012Validator

    contract = json.loads(schema_path("lancedb_schema.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(contract)
    Draft202012Validator(contract).validate(catalog)
    tables = {table["name"]: table for table in catalog["tables"]}
    if len(tables) != len(catalog["tables"]):
        raise ValueError("Duplicate table name")
    profiles = catalog["vectorProfiles"]
    for table in tables.values():
        fields = {field["name"]: field for field in table["fields"]}
        if len(fields) != len(table["fields"]):
            raise ValueError(f"Duplicate field in {table['name']}")
        primary = fields.get(table["primaryKey"])
        if primary is None or primary["nullable"] or primary["type"] != "string":
            raise ValueError(f"Invalid primary key in {table['name']}")
        for field in fields.values():
            if field["type"] == "vector" and field.get("vectorProfile") not in profiles:
                raise ValueError(f"Unknown vector profile for {field['name']}")
            if "references" in field:
                ref = field["references"]
                target = tables.get(ref["table"])
                if target is None or ref["field"] != target["primaryKey"]:
                    raise ValueError(f"Invalid reference for {field['name']}")
        seen = set()
        for index in table["indexes"]:
            column = fields.get(index["column"])
            if column is None or index["column"] in seen:
                raise ValueError(f"Invalid or duplicate index in {table['name']}")
            seen.add(index["column"])
            if index["type"] == "IVF_FLAT" and column["type"] != "vector":
                raise ValueError("Vector indexes require vector columns")
            if index["type"] == "FTS" and column["type"] != "string":
                raise ValueError("FTS indexes require string columns")
            if index["type"] == "BTREE" and column["type"] in {"vector", "list_string"}:
                raise ValueError("BTREE indexes require scalar columns")


def configured_catalog(*, dimensions: int | None = None, model: str | None = None,
                       metric: str | None = None) -> dict:
    """Configure the shared embedding space before creating a database."""
    catalog = deepcopy(load_catalog())
    profile = catalog["vectorProfiles"]["semantic"]
    if dimensions is not None:
        profile["dimensions"] = dimensions
    if model is not None:
        profile["model"] = model
    if metric is not None:
        profile["metric"] = metric
    validate_catalog(catalog)
    return catalog


def arrow_schemas(catalog: dict | None = None) -> dict:
    """Build every table with explicit nullability and vector dimensions."""
    import pyarrow as pa

    catalog = load_catalog() if catalog is None else catalog
    validate_catalog(catalog)
    types = {"string": pa.string(), "int32": pa.int32(), "int64": pa.int64(),
             "float64": pa.float64(), "bool": pa.bool_(),
             "timestamp": pa.timestamp("us", tz="UTC"),
             "list_string": pa.list_(pa.string())}
    result = {}
    for table in catalog["tables"]:
        fields = []
        profiles = {}
        for column in table["fields"]:
            if column["type"] == "vector":
                profile = catalog["vectorProfiles"][column["vectorProfile"]]
                dtype = pa.list_(pa.float32(), profile["dimensions"])
                profiles[column["vectorProfile"]] = profile
            else:
                dtype = types[column["type"]]
            metadata = {"ddb:field": json.dumps(column, sort_keys=True)}
            fields.append(pa.field(column["name"], dtype, nullable=column["nullable"], metadata=metadata))
        result[table["name"]] = pa.schema(fields, metadata={
            "ddb:schema": catalog["schemaName"], "ddb:version": catalog["version"],
            "ddb:primary_key": table["primaryKey"],
            "ddb:vector_profiles": json.dumps(profiles, sort_keys=True),
        })
    return result


def create_reference_database(path: str | Path, catalog: dict | None = None) -> dict:
    """Create missing tables, refusing schema drift; never overwrite data.

    Existing tables are all checked before any missing tables are created.
    Creation across tables is resumable, not transactional.
    """
    import lancedb

    schemas = arrow_schemas(catalog)
    db = lancedb.connect(str(path))
    existing = {}
    # table_exists is a namespace-only API on LanceDB 0.41; enumerate the
    # complete local catalog with pagination instead.
    names = set()
    token = None
    while True:
        page = db.list_tables(page_token=token, limit=100)
        names.update(page.tables)
        token = page.page_token
        if token is None:
            break
    for name, schema in schemas.items():
        if name in names:
            table = db.open_table(name)
            if not table.schema.equals(schema, check_metadata=True):
                raise ValueError(f"Schema mismatch for {name}; migrate explicitly or use a new database")
            existing[name] = table
    return {name: existing[name] if name in existing else db.create_table(name, schema=schema)
            for name, schema in schemas.items()}


def create_reference_indexes(tables: dict, catalog: dict | None = None) -> list[dict]:
    """Build declared indexes on populated tables; report deferred indexes.

    A conservative 256-row minimum is used for the one-partition IVF_FLAT
    reference index. Exact vector search works before it is built.
    """
    from lancedb.index import BTree, FTS, IvfFlat

    catalog = load_catalog() if catalog is None else catalog
    expected = arrow_schemas(catalog)
    for name, schema in expected.items():
        if not tables[name].schema.equals(schema, check_metadata=True):
            raise ValueError(f"Schema mismatch for {name}")
    reports = []
    for definition in catalog["tables"]:
        table = tables[definition["name"]]
        indexed = {tuple(index.columns) for index in table.list_indices()}
        for index in definition["indexes"]:
            column, kind = index["column"], index["type"]
            report = {"table": definition["name"], "column": column, "type": kind}
            if (column,) in indexed:
                report["status"] = "exists"
            elif table.count_rows() == 0:
                report["status"] = "deferred-empty"
            elif kind == "IVF_FLAT" and table.count_rows(f"{column} IS NOT NULL") < 256:
                report["status"] = "deferred-training-rows"
            else:
                if kind == "FTS":
                    config = FTS()
                elif kind == "BTREE":
                    config = BTree()
                else:
                    field = next(f for f in definition["fields"] if f["name"] == column)
                    metric = catalog["vectorProfiles"][field["vectorProfile"]]["metric"]
                    config = IvfFlat(distance_type=metric, num_partitions=1)
                table.create_index(column, config=config, replace=False)
                report["status"] = "created"
            reports.append(report)
    return reports
