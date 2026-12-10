# Tag propagation prototype

A person sets a classification tag on a column in the dev catalog once. This prototype shows how
the same tag reaches the tst catalog through a reviewed file and a tagging job, without anybody
setting a tag in tst by hand.

All data is invented. The tag values are placeholders.

## The idea in one picture

```mermaid
flowchart LR
    steward(["A person tags<br/>a dev column"])
    dev[("tagpoc_dev")]
    file[/"tags/column_tags.yml"/]
    pr{{"Pull request:<br/>review and check"}}
    job["Tagging job<br/>(inside Databricks)"]
    tst[("tagpoc_tst")]

    steward --> dev
    dev -- "export" --> file
    file --> pr
    pr -- "merge: release" --> job
    job -- "apply, check" --> tst
```

The tagging task runs at three moments, and it is safe to run it again without a change:

| Moment | What runs | Purpose |
|---|---|---|
| Pull request | `check` on the dev catalog | Every dev column has a tag, and the tag file equals the dev tags. |
| Release (merge to `main`) | Deployment to tst, then the tagging job | A changed classification reaches tst at once. |
| After every pipeline run | The tagging task, as the second task of the pipeline job | A column that the run created gets its tag. |

The release comes before the pipeline run, so at the release the tst table still has the old
columns. Two differences are therefore expected at the release, and they are not errors:

- A column that is in the tag file and not yet in the catalog is pending. The next pipeline run
  creates it, and the tagging task after the run sets its tag.
- A column that has no tag and no entry in the tag file waits for the drop. The release removed
  its tag, and the next pipeline run drops it. Only the tagging job allows this, with the option
  `--allow-untagged` of `check`. After a pipeline run the check is strict, so a column without
  a tag fails there.

Only the tagging task writes tags in tst, and it runs inside Databricks. The GitHub workflows
only read tags, so their identity needs no `APPLY TAG` privilege. The review of the pull request
is the approval step of a data steward. The prototype does not enforce the review.

## The tag file

`tags/column_tags.yml` is the wanted state of the column tags, stored in git. No Databricks
feature copies tags between catalogs, so this file is the only thing that carries a
classification from dev to tst. Each line is one column and its tag value. The line has no
catalog name, so the same file applies to every catalog:

```yaml
hr.employee.birth_date: non_sensitive_pii
hr.employee.department: non_sensitive_pii
hr.employee.salary: non_sensitive_pii
```

The three commands of the script use the file in different directions:

| Command | Where it runs | What it does with the file |
|---|---|---|
| `export` | dev | Writes it. It reads the tags of the dev catalog and overwrites the file. |
| `apply` | tst | Reads it. It sets or removes tags until the catalog equals the file. |
| `check` | dev and tst | Compares the catalog with it. In dev this shows that the file is current and that every column has a tag. In tst it finds a tag that was changed by hand. |

Nobody edits the file by hand, because a person classifies in the dev catalog and the export
overwrites the file. The dev catalog is therefore the source of the file, and the file is the
source of tst. A tag that is changed in dev has no effect on tst until somebody runs the export
and the pull request is merged.

The file is in git for three reasons:

- **Review.** A changed classification is a diff of one line per column in a pull request, which
  the data steward approves.
- **Release together with the code.** A new column and its tag are in the same merge, so tst
  does not get one without the other.
- **History.** The git history of the file shows who changed which classification and when.

The tagging job in tst never reads the dev catalog. It needs only the file, which the bundle
deploys next to the job. A further catalog, also one in another workspace, could therefore be
tagged in the same way. The prototype did not test this.

## Why the tagging is a script and not generated SQL

An alternative design is that the export also writes a SQL file with the `ALTER` statements,
and that the job only runs this file. The prototype does not do this, for the reasons below.
The first two come from the Databricks documentation and were not tested here.

- **The pipeline cannot run the statements.** A pipeline source file accepts table and view
  definitions. `ALTER MATERIALIZED VIEW` and `ALTER STREAMING TABLE` "must be run from Databricks
  SQL, not from within a pipeline"
  ([pipeline SQL reference](https://docs.databricks.com/aws/en/ldp/developer/sql-ref)). The SQL
  file would therefore be a separate SQL task of the job.
- **A SQL task needs a SQL warehouse.** "The SQL task requires Databricks SQL and a serverless or
  pro SQL warehouse" ([SQL task for jobs](https://docs.databricks.com/aws/en/jobs/sql)). Every
  release and every pipeline run would then start the warehouse. The Python task runs its SQL on
  the serverless compute of the job, so no warehouse starts.
- **A column that does not exist yet would stop the file.** At the release, a new column is not
  in tst yet (steps 3 and 5). `ALTER ... ALTER COLUMN ... SET TAGS` fails for a missing column
  with `COLUMN_NOT_FOUND_IN_TABLE` (tested), and plain SQL cannot ask first whether the column exists. The script reads the columns of the
  catalog, prints such a column as pending and continues.
- **A removed tag would need a migration.** The tag file describes the wanted state, so it has
  no line for a removed column. The export would have to write an `UNSET TAGS` statement from
  the difference to the previous file. This SQL would have to run exactly once and in order in
  every catalog, and a catalog that missed one run would stay wrong. The script compares the
  file with the tags of the catalog at every run, so it also repairs a tag that was changed by
  hand (step 7).
- **Every run would run every statement.** A prepared file cannot know which tags are already
  set, so it runs one `SET TAGS` statement per column at every run. The script runs no `ALTER`
  statement when nothing changed (step 4).
- **The check is still needed.** The comparison of the catalog with the tag file has to run
  somewhere. It can be written in SQL, but it would then be a second generated program.

Databricks SQL scripting (`IF`, loops, error handlers) could solve the points about the missing
column, the removed tag and the repeated statements. The generated file would then be a program
as complex as the script, and it would be harder to review and to test locally.

### Where a SQL warehouse is used

| Where the script runs | What runs the SQL | SQL warehouse |
|---|---|---|
| Tagging task of the pipeline job and of the tagging job (`apply`, `check`) | Serverless compute of the job | Not used |
| GitHub workflows `export-tags.yml` and `check-tags.yml` (`export`, `check`) | Statement Execution API | Used, `DATABRICKS_WAREHOUSE_ID`. A stopped warehouse starts. |
| `release.yml` | Only deploys the bundle and starts the tagging job | Not used |
| A person, locally | Statement Execution API | Used, `DATABRICKS_WAREHOUSE_ID` |

The export and the check on dev therefore start the warehouse at every export and at every
pull request. Tagging in tst never needs it.

## What is in this project

| Path | What it is |
|------|------------|
| `tags.py` | The script: `export`, `apply` and `check` |
| `tags/column_tags.yml` | The tag file: one line per column, sorted, without the catalog name |
| `pipeline/employee.sql` | The pipeline: one materialized view `employee` with five rows |
| `databricks.yml` | The bundle: the pipeline, the pipeline job and the tagging job, for the targets `dev` and `tst` |
| `sql/setup.sql` | One-time setup: two catalogs, the schema `hr` and the governed tag `pii_classification` |
| `.github/workflows/export-tags.yml` | Manual: exports the dev tags and opens a pull request |
| `.github/workflows/check-tags.yml` | Pull request: runs `check` on the dev catalog |
| `.github/workflows/release.yml` | Push to `main`: deploys to tst and starts the tagging job |

## Deploy and run

The workspace needs Unity Catalog, serverless pipelines, serverless jobs and a SQL warehouse.

```bash
# once: run sql/setup.sql in the SQL editor
databricks bundle deploy -t dev
databricks bundle run -t dev pipeline_job

# the script, locally: the same commands that the workflows run
pip install databricks-sdk
export DATABRICKS_WAREHOUSE_ID=<id of the SQL warehouse>
python tags.py check --catalog tagpoc_dev
python tags.py export --catalog tagpoc_dev
```

The script reads the connection from the standard environment variables of the Databricks SDK,
or from the default profile of the CLI. The workflows need the GitHub secrets `DATABRICKS_HOST`,
`DATABRICKS_CLIENT_ID`, `DATABRICKS_CLIENT_SECRET` and `DATABRICKS_WAREHOUSE_ID`.

## How this prototype was run

The nine steps below ran on 2026-12-10 against a real workspace, with two limits:

- **The GitHub workflows did not run.** The repository was not published, so no pull request and
  no workflow run exists. Each workflow step was replaced by the same command, run locally:
  the export and the check by `python tags.py ...`, the merge by a git commit, and the release
  by `databricks bundle deploy -t tst` and `databricks bundle run -t tst tagging_job`.
  The label `weakens-protection` and the pull request description were therefore not tested.
- **One identity did everything.** A workspace user who owns both catalogs deployed the bundle,
  ran the jobs and set the tags. The two service principals and their privileges were not tested.

## Demonstration scenario

"Run the pipeline job" means `databricks bundle run -t <target> pipeline_job`. The output of
the tagging task is in the run output of the job, not in the output of the CLI.

### 1. Setup

Run `sql/setup.sql`, deploy to dev and run the pipeline job in dev. The check in the job fails,
because the dev columns have no tags:

```
no tag: hr.employee.birth_date
no tag: hr.employee.department
no tag: hr.employee.employee_id
no tag: hr.employee.full_name
no tag: hr.employee.salary
check on tagpoc_dev: FAILED, 5 columns
```

Then set a tag on every dev column by hand. This is the step of the data steward:

```sql
ALTER MATERIALIZED VIEW tagpoc_dev.hr.employee ALTER COLUMN salary
  SET TAGS ('pii_classification' = 'sensitive_pii');
```

### 2. First export

`python tags.py export --catalog tagpoc_dev` writes the tag file and prints the summary. The
check on dev passes afterwards.

```
new: 5
  hr.employee.birth_date: non_sensitive_pii
  hr.employee.department: non_pii
  hr.employee.employee_id: non_pii
  hr.employee.full_name: non_sensitive_pii
  hr.employee.salary: sensitive_pii
stricter: 0
weaker: 0
removed: 0
check on tagpoc_dev: passed
```

### 3. First release

The release deploys to tst and runs the tagging job. The tst table does not exist yet, so every
column is pending:

```
pending (not in tagpoc_tst yet): hr.employee.birth_date
pending (not in tagpoc_tst yet): hr.employee.department
pending (not in tagpoc_tst yet): hr.employee.employee_id
pending (not in tagpoc_tst yet): hr.employee.full_name
pending (not in tagpoc_tst yet): hr.employee.salary
apply on tagpoc_tst: 0 ALTER statements
check on tagpoc_tst: passed
```

Run the pipeline job in tst. Its tagging task sets the tags:

```
ALTER MATERIALIZED VIEW tagpoc_tst.hr.employee ALTER COLUMN birth_date SET TAGS ('pii_classification' = 'non_sensitive_pii')
ALTER MATERIALIZED VIEW tagpoc_tst.hr.employee ALTER COLUMN department SET TAGS ('pii_classification' = 'non_pii')
ALTER MATERIALIZED VIEW tagpoc_tst.hr.employee ALTER COLUMN employee_id SET TAGS ('pii_classification' = 'non_pii')
ALTER MATERIALIZED VIEW tagpoc_tst.hr.employee ALTER COLUMN full_name SET TAGS ('pii_classification' = 'non_sensitive_pii')
ALTER MATERIALIZED VIEW tagpoc_tst.hr.employee ALTER COLUMN salary SET TAGS ('pii_classification' = 'sensitive_pii')
apply on tagpoc_tst: 5 ALTER statements
check on tagpoc_tst: passed
```

### 4. Changed classification, no code change

In dev, `department` was changed to `non_sensitive_pii` and `salary` to `non_sensitive_pii`.
The export shows each change in the right group:

```
new: 0
stricter: 1
  hr.employee.department: non_pii -> non_sensitive_pii
weaker: 1
  hr.employee.salary: sensitive_pii -> non_sensitive_pii
removed: 0
```

The release sets the new tags in tst without a pipeline run. A second run of the tagging job
without a change of the tag file runs no `ALTER` statement:

```
ALTER MATERIALIZED VIEW tagpoc_tst.hr.employee ALTER COLUMN department SET TAGS ('pii_classification' = 'non_sensitive_pii')
ALTER MATERIALIZED VIEW tagpoc_tst.hr.employee ALTER COLUMN salary SET TAGS ('pii_classification' = 'non_sensitive_pii')
apply on tagpoc_tst: 2 ALTER statements
check on tagpoc_tst: passed

(second run)
apply on tagpoc_tst: 0 ALTER statements
check on tagpoc_tst: passed
```

### 5. New column

The column `email` was added to the pipeline definition. After the pipeline job in dev, the
check names the column (`no tag: hr.employee.email`), and the tags of the other columns are
still there. After the tag was set in dev, the export shows:

```
new: 1
  hr.employee.email: non_sensitive_pii
```

The tagging job of the release reports the column as pending, and the pipeline job in tst then
creates the column and sets its tag:

```
pending (not in tagpoc_tst yet): hr.employee.email
apply on tagpoc_tst: 0 ALTER statements
check on tagpoc_tst: passed

(pipeline job in tst)
ALTER MATERIALIZED VIEW tagpoc_tst.hr.employee ALTER COLUMN email SET TAGS ('pii_classification' = 'non_sensitive_pii')
apply on tagpoc_tst: 1 ALTER statements
check on tagpoc_tst: passed
```

### 6. Schema change without a tag

A column `phone` was added to the pipeline definition and the pipeline job ran in dev. No tag
was set. The check, which is the check of the pull request, fails and names the column:

```
no tag: hr.employee.phone
check on tagpoc_dev: FAILED, 1 columns
```

The change was then reverted. The next pipeline run dropped the column, which had no tag.

### 7. Tag changed by hand

The tag of `birth_date` in tst was changed by hand to `non_pii`. The check fails and names the
column, and the next run of the tagging job restores the tag of the file:

```
differs: hr.employee.birth_date: tagpoc_tst has non_pii, the file has non_sensitive_pii
check on tagpoc_tst: FAILED, 1 columns

(tagging job)
ALTER MATERIALIZED VIEW tagpoc_tst.hr.employee ALTER COLUMN birth_date SET TAGS ('pii_classification' = 'non_sensitive_pii')
apply on tagpoc_tst: 1 ALTER statements
check on tagpoc_tst: passed
```

### 8. Full refresh

`databricks bundle run -t tst employee --full-refresh-all` ran the pipeline alone, without the
tagging task. All tags remained: the check passed directly after the refresh, and the tagging
job ran no `ALTER` statement.

```
apply on tagpoc_tst: 0 ALTER statements
check on tagpoc_tst: passed
```

### 9. Dropped column

The column `email` was removed from the pipeline definition.

When the tag is still on the column, the pipeline update fails, and the column and its tag stay:

```
[ErrorClass=INVALID_PARAMETER_VALUE.CANNOT_DROP_TAGGED_COLUMN] Column cannot be dropped because
it has one or more governed tags assigned. Please remove the tag(s) before dropping the column.
Error: Update c75fcb is FAILED since flow 'tagpoc_dev.hr.employee' has failed more than 2 times.
```

After the tag was removed in dev by hand, the pipeline dropped the column. The export shows:

```
removed: 1
  hr.employee.email: non_sensitive_pii
```

The tagging job of the release removes the tag in tst. The column still exists in tst until the
next pipeline run. In this run of the scenario the check was strict in every job, so it failed:

```
ALTER MATERIALIZED VIEW tagpoc_tst.hr.employee ALTER COLUMN email UNSET TAGS ('pii_classification')
apply on tagpoc_tst: 1 ALTER statements
no tag: hr.employee.email
check on tagpoc_tst: FAILED, 1 columns
```

The option `--allow-untagged` was added to the tagging job afterwards (see Findings). Step 9 was
not run again. The option was tested on a tst column without a tag and without an entry in the
tag file, where the check now passes:

```
waiting for the drop (no tag, no entry in the file): hr.employee.salary
check on tagpoc_tst: passed
```

The next run of the pipeline job in tst drops the column, and the check passes:

```
apply on tagpoc_tst: 0 ALTER statements
check on tagpoc_tst: passed
```

## Measured times

| What | Time | How it was measured |
|---|---|---|
| From the merge to the tag in tst | About 29 seconds | `bundle deploy -t tst` and `bundle run -t tst tagging_job`, run locally, two measurements. A GitHub runner adds its own start time, which was not measured. |
| One run of the tagging job | 15 to 22 seconds | Run duration of six runs. About 2 seconds are setup of the serverless compute, the rest is the script. |
| From a change of a tag to `information_schema.column_tags` | Under 3 seconds | Five `ALTER` statements, then the first query returned all five tags. The check that follows `apply` in the same task also sees the new tags every time. |

## Findings

What behaved differently from the specification or from the Databricks documentation, and the
results of the points that the specification asked to verify.

**Different from the specification**

- **The check of the release failed when a tag was removed (step 9).** After `apply` removes
  the tag, the column still exists in tst until the next pipeline run, so a strict `check`
  reports a column without a tag. The release was red although it did the right thing. The
  tagging job now runs `check` with `--allow-untagged`, which reports such a column as waiting
  for the drop and does not fail. The check after a pipeline run stays strict, so a column that
  reaches tst without a classification still fails one pipeline run later.
- **The schema contains internal tables of the pipeline.** `information_schema.columns` also
  lists an event log table and a backing table (`__materialization_...`), both of the type
  `MANAGED`. The script therefore reads only columns of materialized views. A version for
  streaming tables or plain tables needs a different filter.
- **A removed column needs the tag removed first, in every catalog.** The pipeline update
  fails with `CANNOT_DROP_TAGGED_COLUMN` (step 9). In dev a person removes the tag by hand
  before the run. In tst the release removes it, so the release must come before the pipeline
  run. In the test, an update that had failed for this reason was still retrying, and it
  dropped the column after the tag was removed.
- **The tagging job in dev checks the tag file of the last deployment to dev,** not the local
  file. After an export, deploy to dev again before the job is used as a check.
- **A failed check is shown as `SystemExit: 1`** in the output of `bundle run`. The lines of
  the script are in the run output of the task in the workspace.

**Results of the points to verify**

- `information_schema.column_tags` has the columns `catalog_name`, `schema_name`, `table_name`,
  `column_name`, `tag_name` and `tag_value`. A new tag was visible within seconds.
- `ALTER MATERIALIZED VIEW ... ALTER COLUMN ... SET TAGS ('key' = 'value')` and
  `UNSET TAGS ('key')` work on a materialized view of a pipeline, with a governed tag. A value
  outside the list is rejected: `UC_TAG_POLICY_VALUE_NOT_ALLOWED ... Allowed values: [non_pii,
  non_sensitive_pii, sensitive_pii]`.
- Both catalogs use the same governed tag without extra setup. `CREATE GOVERNED TAG` works as
  a SQL statement on the SQL warehouse.
- The tags on the pipeline table remained after a normal pipeline update, after a schema change
  (a new column) and after a full refresh.
- The privileges of the two service principals were not verified, because one user ran
  everything.

**Not tested**

- The three GitHub workflows. One known point: a pull request that a workflow opens with the
  default token of GitHub does not start other workflows, so `check-tags.yml` would not run
  on it. The export workflow uses the secret `PR_TOKEN` when it is set.
- The cost of the serverless tagging task.

## Clean up

```bash
databricks bundle destroy -t dev
databricks bundle destroy -t tst
```

Then drop the catalogs `tagpoc_dev` and `tagpoc_tst` and the governed tag `pii_classification`.
