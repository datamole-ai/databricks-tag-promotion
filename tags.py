"""Moves column tags between Unity Catalog catalogs through a tag file.

export  writes the tags of a catalog to the tag file and prints what changed
apply   sets the tags of the tag file in a catalog
check   fails when a catalog and the tag file differ, or a column has no tag

With --allow-untagged, check does not fail for a column that has no tag and no entry in the
tag file. The tagging job of a release uses it, because such a column waits for the next
pipeline run, which drops it. After a pipeline run the check is strict.

Usage: python tags.py <command>[,<command>] --catalog <catalog> [--file <tag file>] [--allow-untagged]
"""
import argparse
import os
import sys
import time
from pathlib import Path

TAG = "pii_classification"
STRICTNESS = ["non_pii", "non_sensitive_pii", "sensitive_pii"]  # weakest first


def run_sql(statement):
    """Runs one statement and returns its rows. This is the only place that knows where the SQL runs."""
    if "DATABRICKS_RUNTIME_VERSION" in os.environ:  # inside a job: the compute of the task
        from pyspark.sql import SparkSession

        return [list(row) for row in SparkSession.builder.getOrCreate().sql(statement).collect()]

    from databricks.sdk import WorkspaceClient  # elsewhere: the SQL warehouse
    from databricks.sdk.service.sql import StatementState

    api = WorkspaceClient().statement_execution
    response = api.execute_statement(
        statement=statement, warehouse_id=os.environ["DATABRICKS_WAREHOUSE_ID"], wait_timeout="30s"
    )
    while response.status.state in (StatementState.PENDING, StatementState.RUNNING):
        time.sleep(2)
        response = api.get_statement(response.statement_id)
    if response.status.state != StatementState.SUCCEEDED:
        raise RuntimeError(f"{statement}\n{response.status.error.message}")
    return (response.result.data_array or []) if response.result else []


def catalog_tags(catalog):
    """Returns {"schema.table.column": tag value} for every tagged column of the catalog."""
    rows = run_sql(
        f"SELECT schema_name, table_name, column_name, tag_value "
        f"FROM {catalog}.information_schema.column_tags WHERE tag_name = '{TAG}'"
    )
    return {".".join(row[:3]): row[3] for row in rows}


def catalog_columns(catalog):
    """Returns the columns of all materialized views of the catalog, as "schema.table.column".

    A pipeline also creates internal tables (an event log and a backing table) in the schema.
    They have the type MANAGED, so the filter on the type leaves them out.
    """
    rows = run_sql(
        f"SELECT c.table_schema, c.table_name, c.column_name "
        f"FROM {catalog}.information_schema.columns c "
        f"JOIN {catalog}.information_schema.tables t USING (table_schema, table_name) "
        f"WHERE t.table_type = 'MATERIALIZED_VIEW'"
    )
    return {".".join(row) for row in rows}


def read_file(path):
    tags = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if line.strip() and not line.startswith("#"):
                column, value = line.split(":")
                tags[column.strip()] = value.strip()
    return tags


def export(catalog, path, **_):
    old, new = read_file(path), catalog_tags(catalog)
    path.write_text("".join(f"{column}: {new[column]}\n" for column in sorted(new)))

    def changed(direction):
        return [
            f"{column}: {old[column]} -> {new[column]}"
            for column in sorted(old.keys() & new.keys())
            if (STRICTNESS.index(new[column]) - STRICTNESS.index(old[column])) * direction > 0
        ]

    groups = {
        "new": [f"{column}: {new[column]}" for column in sorted(new.keys() - old.keys())],
        "stricter": changed(1),
        "weaker": changed(-1),
        "removed": [f"{column}: {old[column]}" for column in sorted(old.keys() - new.keys())],
    }
    for name, lines in groups.items():
        print(f"{name}: {len(lines)}")
        for line in lines:
            print(f"  {line}")


def compare(catalog, path):
    """Returns what differs between the tag file and the catalog."""
    wanted, actual, columns = read_file(path), catalog_tags(catalog), catalog_columns(catalog)
    return {
        "pending": sorted(wanted.keys() - columns),  # in the file, not yet in the catalog
        "set": {c: v for c, v in sorted(wanted.items()) if c in columns and actual.get(c) != v},
        "unset": sorted(actual.keys() - wanted.keys()),  # tagged in the catalog, not in the file
        "untagged": sorted(columns - actual.keys() - wanted.keys()),
        "actual": actual,
    }


def apply(catalog, path, **_):
    diff = compare(catalog, path)

    def alter(column, clause):
        schema, table, name = column.split(".")
        statement = f"ALTER MATERIALIZED VIEW {catalog}.{schema}.{table} ALTER COLUMN {name} {clause}"
        print(statement)
        run_sql(statement)

    for column, value in diff["set"].items():
        alter(column, f"SET TAGS ('{TAG}' = '{value}')")
    for column in diff["unset"]:
        alter(column, f"UNSET TAGS ('{TAG}')")
    for column in diff["pending"]:
        print(f"pending (not in {catalog} yet): {column}")
    print(f"apply on {catalog}: {len(diff['set']) + len(diff['unset'])} ALTER statements")


def check(catalog, path, allow_untagged=False):
    diff = compare(catalog, path)
    for column in diff["pending"]:
        print(f"pending (not in {catalog} yet): {column}")
    for column, value in diff["set"].items():
        print(f"differs: {column}: {catalog} has {diff['actual'].get(column, 'no tag')}, the file has {value}")
    for column in diff["unset"]:
        print(f"differs: {column}: {catalog} has {diff['actual'][column]}, the file has no entry")
    for column in diff["untagged"]:
        print(f"{'waiting for the drop (no tag, no entry in the file)' if allow_untagged else 'no tag'}: {column}")
    failures = len(diff["set"]) + len(diff["unset"]) + (0 if allow_untagged else len(diff["untagged"]))
    print(f"check on {catalog}: {'FAILED, ' + str(failures) + ' columns' if failures else 'passed'}")
    return failures == 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("commands", help="export, apply or check; several are separated by a comma")
    parser.add_argument("--catalog", required=True)
    parser.add_argument("--file", type=Path, default=Path("tags/column_tags.yml"))
    parser.add_argument("--allow-untagged", action="store_true", help="see above; only for check")
    args = parser.parse_args()
    ok = True
    for command in args.commands.split(","):
        ok = {"export": export, "apply": apply, "check": check}[command](
            args.catalog, args.file, allow_untagged=args.allow_untagged
        ) is not False
    if not ok:
        sys.exit(1)
