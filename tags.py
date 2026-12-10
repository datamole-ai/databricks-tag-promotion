"""Moves column tags between Unity Catalog catalogs through a tag file.

export  writes the tags of a catalog to the tag file and prints what changed
apply   sets the tags of the tag file in a catalog
check   fails when a catalog and the tag file differ, or a column has no tag

Several commands are separated by a comma, for example "apply,check".

With --allow-untagged, check does not fail for a column that has no tag and no entry in the
tag file. The tagging job of a release uses it, because such a column waits for the next
pipeline run, which drops it. After a pipeline run the check is strict.
"""

# How to read this file: run_sql talks to Databricks. catalog_tags, catalog_columns and file_tags
# load the three inputs. compare finds the differences between them. export, apply and check are
# the commands. A column is always named "schema.table.column", without the catalog, so that the
# same name is valid in every catalog.

import argparse
import os
import sys
import time
from pathlib import Path

# The governed tag that this script moves, and its values from the weakest to the strictest.
# The export uses the order to decide whether a changed tag is stricter or weaker.
TAG = "pii_classification"
STRICTNESS = ["non_pii", "non_sensitive_pii", "sensitive_pii"]


def run_sql(statement):
    """Runs one SQL statement and returns its rows as lists of values.

    This is the only function that knows where the SQL runs:
    - Inside a Databricks job, it uses the Spark session of the task. No SQL warehouse starts.
    - Anywhere else (a GitHub workflow or a laptop), it sends the statement to the SQL warehouse
      named in DATABRICKS_WAREHOUSE_ID. The Databricks SDK reads the connection from its standard
      environment variables or from the default profile of the CLI.
    """
    if "DATABRICKS_RUNTIME_VERSION" in os.environ:  # Databricks sets this variable on its compute
        # Imported here, because pyspark exists only on Databricks compute.
        from pyspark.sql import SparkSession

        return [list(row) for row in SparkSession.builder.getOrCreate().sql(statement).collect()]

    # Imported here, because the SDK is not needed inside a job.
    from databricks.sdk import WorkspaceClient
    from databricks.sdk.service.sql import StatementState

    api = WorkspaceClient().statement_execution
    response = api.execute_statement(
        statement=statement, 
        warehouse_id=os.environ["DATABRICKS_WAREHOUSE_ID"], 
        wait_timeout="30s"
    )
    
    # A stopped warehouse needs more than 30 seconds to start, so wait until the statement ends.
    while response.status.state in (StatementState.PENDING, StatementState.RUNNING):
        time.sleep(2)
        response = api.get_statement(response.statement_id)
    if response.status.state != StatementState.SUCCEEDED:
        raise RuntimeError(f"{statement}\n{response.status.error.message}")
    if response.result is None:  # an ALTER statement has no result
        return []
    return response.result.data_array or []  # an empty result has no data_array


def catalog_tags(catalog):
    """Returns the tags that are set in the catalog now, as {"schema.table.column": tag value}.

    Only columns that have the tag are in the result.
    """
    rows = run_sql(
        f"SELECT schema_name, table_name, column_name, tag_value "
        f"FROM {catalog}.information_schema.column_tags WHERE tag_name = '{TAG}'"
    )
    return {".".join(row[:3]): row[3] for row in rows}


def catalog_columns(catalog):
    """Returns all columns that should have a tag, as a set of "schema.table.column".

    These are the columns of all materialized views of the catalog. A pipeline also creates
    internal tables (an event log and a backing table) in the schema. They have the type
    MANAGED, so the filter on the type leaves them out.
    """
    rows = run_sql(
        f"SELECT c.table_schema, c.table_name, c.column_name "
        f"FROM {catalog}.information_schema.columns c "
        f"JOIN {catalog}.information_schema.tables t USING (table_schema, table_name) "
        f"WHERE t.table_type = 'MATERIALIZED_VIEW'"
    )
    return {".".join(row) for row in rows}


def file_tags(path):
    """Returns the wanted tags from the tag file, as {"schema.table.column": tag value}.

    Every line of the file is "schema.table.column: value". Empty lines and comment lines are
    skipped. A missing file gives an empty result, which is the state before the first export.
    """
    tags = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if line.strip() and not line.lstrip().startswith("#"):
                column, value = line.split(":")
                tags[column.strip()] = value.strip()
    return tags


def export(catalog, path):
    """Overwrites the tag file with the tags of the catalog and prints a summary of the changes.

    The summary compares the old file with the new one in four groups: new, stricter, weaker
    and removed. The export workflow uses it as the description of the pull request, and it
    adds a warning label when "weaker" or "removed" is not empty.
    """
    old, new = file_tags(path), catalog_tags(catalog)
    header = (
        f"# Generated by `tags.py export` from the catalog {catalog}. Do not edit by hand:\n"
        f"# set the tag in the catalog {catalog} and run the export.\n"
    )
    # Sorted lines, so that a changed tag is a diff of one line.
    path.write_text(header + "".join(f"{column}: {new[column]}\n" for column in sorted(new)))

    both = sorted(old.keys() & new.keys())
    # Positive when the new tag is stricter than the old one, negative when it is weaker.
    change = {c: STRICTNESS.index(new[c]) - STRICTNESS.index(old[c]) for c in both}
    groups = {
        "new": [f"{c}: {new[c]}" for c in sorted(new.keys() - old.keys())],
        "stricter": [f"{c}: {old[c]} -> {new[c]}" for c in both if change[c] > 0],
        "weaker": [f"{c}: {old[c]} -> {new[c]}" for c in both if change[c] < 0],
        "removed": [f"{c}: {old[c]}" for c in sorted(old.keys() - new.keys())],
    }
    for name, lines in groups.items():
        print(f"{name}: {len(lines)}")
        for line in lines:
            print(f"  {line}")


def compare(catalog, path):
    """Compares the tag file with the catalog. Both apply and check start with it.

    Returns a dictionary with four groups of columns, and the tags of the catalog:
    - pending:  in the file, but the column is not in the catalog yet. The next pipeline run
                creates it. This is not an error.
    - to_set:   {column: value of the file} where the catalog has another value or no tag.
    - to_unset: has a tag in the catalog, but no entry in the file.
    - untagged: no tag in the catalog and no entry in the file.
    - actual:   the result of catalog_tags, so that check can print the value of the catalog.
    """
    wanted, actual, columns = file_tags(path), catalog_tags(catalog), catalog_columns(catalog)
    return {
        "pending": sorted(wanted.keys() - columns),
        "to_set": {c: v for c, v in sorted(wanted.items()) if c in columns and actual.get(c) != v},
        "to_unset": sorted(actual.keys() - wanted.keys()),
        "untagged": sorted(columns - actual.keys() - wanted.keys()),
        "actual": actual,
    }


def apply(catalog, path):
    """Changes the tags of the catalog until they equal the tag file.

    It runs one ALTER statement per column of the groups "to_set" and "to_unset", and none when
    the catalog already equals the file. So it is safe to run it again. A pending column is only
    printed. The statement is for a materialized view, the only table type of the prototype.
    """
    diff = compare(catalog, path)

    def alter(column, clause):
        """Prints and runs the ALTER statement for one column."""
        schema, table, name = column.split(".")
        statement = (
            f"ALTER MATERIALIZED VIEW {catalog}.{schema}.{table} "
            f"ALTER COLUMN {name} {clause}"
        )
        print(statement)
        run_sql(statement)

    for column, value in diff["to_set"].items():
        alter(column, f"SET TAGS ('{TAG}' = '{value}')")
    for column in diff["to_unset"]:
        alter(column, f"UNSET TAGS ('{TAG}')")
    for column in diff["pending"]:
        print(f"pending (not in {catalog} yet): {column}")
    print(f"apply on {catalog}: {len(diff['to_set']) + len(diff['to_unset'])} ALTER statements")


def check(catalog, path, allow_untagged=False):
    """Prints every difference between the catalog and the tag file. Returns True when it passed.

    The groups "to_set" and "to_unset" fail the check. The group "pending" does not. The group
    "untagged" fails it, unless allow_untagged is set (the top of the file gives the reason).
    """
    diff = compare(catalog, path)
    for column in diff["pending"]:
        print(f"pending (not in {catalog} yet): {column}")
    for column, value in diff["to_set"].items():
        in_catalog = diff["actual"].get(column, "no tag")
        print(f"differs: {column}: {catalog} has {in_catalog}, the file has {value}")
    for column in diff["to_unset"]:
        print(f"differs: {column}: {catalog} has {diff['actual'][column]}, the file has no entry")
    label = "waiting for the drop (no tag, no entry in the file)" if allow_untagged else "no tag"
    for column in diff["untagged"]:
        print(f"{label}: {column}")

    failures = len(diff["to_set"]) + len(diff["to_unset"])
    if not allow_untagged:
        failures += len(diff["untagged"])
    result = f"FAILED, {failures} columns" if failures else "passed"
    print(f"check on {catalog}: {result}")
    return failures == 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("commands", help="export, apply or check; several are separated by a comma")
    parser.add_argument("--catalog", required=True)
    parser.add_argument("--file", type=Path, default=Path("tags/column_tags.yml"))
    parser.add_argument("--allow-untagged", action="store_true", help="see above; only for check")
    args = parser.parse_args()

    # The tagging task passes "apply,check": the commands run in this order.
    # Only check returns a result, so a False means that the check failed.
    commands = {
        "export": lambda: export(args.catalog, args.file),
        "apply": lambda: apply(args.catalog, args.file),
        "check": lambda: check(args.catalog, args.file, args.allow_untagged),
    }
    results = [commands[name]() for name in args.commands.split(",")]
    if False in results:
        sys.exit(1)  # a non-zero exit code fails the job task and the GitHub workflow
