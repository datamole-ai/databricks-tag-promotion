# Test report: tag propagation prototype

This report describes one run of the demonstration scenario of the prototype: the parameters,
the result of every step with its output, the measured times and the findings. [README.md](README.md)
describes the prototype itself.

## Parameters

| Parameter | Value |
|---|---|
| Date | 2026-12-10 |
| Workspace | One Databricks workspace on AWS with Unity Catalog |
| Catalogs | `tagpoc_dev` (a person sets the tags) and `tagpoc_tst` (the tagging task sets the tags) |
| Table | `hr.employee`, a materialized view of a serverless Lakeflow pipeline, five rows |
| Tag | Governed tag `pii_classification` with the values `non_pii`, `non_sensitive_pii`, `sensitive_pii` |
| Tagging task | Python task on serverless job compute, environment version 4 |
| SQL warehouse | One serverless warehouse of the size Small, used by the setup and by the local commands |
| Tools | Databricks CLI 1.28.0, Python 3.12, Databricks SDK for Python |
| Identity | One workspace user, who owns both catalogs |

## Limits of the test

The test had three limits:

- **The GitHub workflows did not run.** At the time of the test the repository was not published,
  so no pull request and no workflow run existed. Each workflow step was replaced by the same command, run locally:
  the export and the check by `python tags.py ...`, the merge by a git commit, and the release
  by `databricks bundle deploy -t tst` and `databricks bundle run -t tst tagging_job`.
  The label `weakens-protection` and the pull request description were therefore not tested.
- **One identity did everything.** A workspace user who owns both catalogs deployed the bundle,
  ran the jobs and set the tags. The two service principals and their privileges were not tested.
- **The script changed after the scenario.** The nine steps ran with the first version of
  `tags.py`. Later changes added the option `--allow-untagged` and made the script shorter. After
  these changes, only parts were tested again: `export`, `check` and `apply` on both catalogs
  with a wrong tag, a missing tag, a pending column and a tag without an entry, and one run of
  the tagging job in tst. The nine steps were not run again as a whole.

## Results

| Step | What was expected | Result |
|---|---|---|
| 1. Setup | The check fails, because no dev column has a tag | As expected |
| 2. First export | Every column is new, and the check on dev passes | As expected |
| 3. First release | Every column is pending, and the pipeline job in tst sets the tags | As expected |
| 4. Changed classification | The changes are in the right groups, and tst gets them without a pipeline run. A second run changes nothing | As expected |
| 5. New column | Pending at the release, tagged after the pipeline job in tst | As expected |
| 6. Schema change without a tag | The check on dev fails and names the column | As expected |
| 7. Tag changed by hand | The check fails, and the tagging job restores the tag | As expected |
| 8. Full refresh | Recorded: the tags remain | The tags remained |
| 9. Dropped column | The release removes the tag, and the pipeline run drops the column | Worked, but the check of the release failed. Fixed afterwards with `--allow-untagged` |

## Steps and outputs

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
column is pending. The task runs `apply` and then `check`, and both print the pending columns:

```
pending (not in tagpoc_tst yet): hr.employee.birth_date
pending (not in tagpoc_tst yet): hr.employee.department
pending (not in tagpoc_tst yet): hr.employee.employee_id
pending (not in tagpoc_tst yet): hr.employee.full_name
pending (not in tagpoc_tst yet): hr.employee.salary
apply on tagpoc_tst: 0 ALTER statements
pending (not in tagpoc_tst yet): hr.employee.birth_date
pending (not in tagpoc_tst yet): hr.employee.department
pending (not in tagpoc_tst yet): hr.employee.employee_id
pending (not in tagpoc_tst yet): hr.employee.full_name
pending (not in tagpoc_tst yet): hr.employee.salary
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
pending (not in tagpoc_tst yet): hr.employee.email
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
