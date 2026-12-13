# Source SQL

These files preserve the BigQuery statements for constructing and auditing the
MIMIC-IV v3.1 cohorts. The local [analysis runner](../run_audit.sh) reads
saved CSV exports. Independent source checks live in [audit](../audit). The SQL files retain their original bytes for evidence
and checksum checks.

Use the [commented SQL copies](annotated/) for reading or submission. The
audit records reference the original statements in this directory.

| Statement | Output grain | Purpose |
| --- | --- | --- |
| [00_source_qc.sql](00_source_qc.sql) | One row per table or relationship check | Count source records, candidate keys, missing keys, and orphan or mismatched links. |
| [00_diagnosis_key_audit.sql](00_diagnosis_key_audit.sql) | One row per key or duplicate rule | Compare diagnosis keys with and without ICD version and check complete records for duplicates. |
| [01_code_audit.sql](01_code_audit.sql) | One row per selected ICD version and normalized code | Count matching records and admissions and attach dictionary titles for technical review. |
| [02_cohort_A0.sql](02_cohort_A0.sql) | One row per index patient | Select the first eligible admission with any-position HF. |
| [02_cohort_S01.sql](02_cohort_S01.sql) | One row per index patient | Require HF in diagnosis sequence one, then select the first eligible admission. |
| [02_cohort_S02.sql](02_cohort_S02.sql) | One row per surviving A0 index patient | Retain the original A0 index admission for patients discharged alive. |
| [03_cohort_flow.sql](03_cohort_flow.sql) | One row per A0 eligibility stage | Count admissions and distinct patients from the linked source cohort through index selection. |
| [04_eligible_admissions_extract.sql](04_eligible_admissions_extract.sql) | One row per eligible admission | Export all eligible HF admissions with ranking fields for local cohort selection. |
| [04_eligible_admissions_part0.sql](04_eligible_admissions_part0.sql), [part 1](04_eligible_admissions_part1.sql) | One row per eligible admission within each partition | Split the full export by subject-ID parity. Use both partitions to retain the complete cohort. |
| [05_olap.sql](05_olap.sql) | One row per group, stratum, or subtotal | Aggregate admission counts, ICU use, and length of stay. The local verifier reconciles these totals against the saved A0 cohort. |
| [07_expansion_and_units_audit.sql](07_expansion_and_units_audit.sql) | One row per code or unit category | Count expanded HF and CKD codes and inventory transfer and ICU unit labels for the frozen definitions. |
| [08_expanded_part0.sql](08_expanded_part0.sql), [part 1](08_expanded_part1.sql) | One row per expanded-eligible admission within each partition | Export the baseline and alternative diagnosis flags and both ICU-use indicators. Use both partitions for S03-S06. |
| [09_independent_source_audit.sql](09_independent_source_audit.sql) | One row per aggregate group, agreement cell, or discordant unit | Independently select A0 with `EXISTS` and `QUALIFY`. Reconcile group counts, ICU counts, LOS sums, and ICU-definition agreement. |

The shared cohort statements normalize code strings while preserving ICD
version. They collapse diagnoses and ICU stays by patient and admission
before joining. A0 applies the age, eligible dates, and HF criteria before
ranking by admission time and admission ID. The left ICU join retains
admissions without a recorded ICU stay. See the [schema](../schema.mmd) for
source relationships and the index cohort.

Generator logic lives in [cohort_sql.py](../cohort_sql.py),
[build_extract.py](../build_extract.py), and [expanded_sql.py](../expanded_sql.py).
Their command-line entry points write SQL beside the source files, so use a
scratch copy when checking regenerated statements against the saved evidence.
The source QC generator adds an opening diagnosis-key comment to the saved
query body. The expanded extractor checks the HF additions and loads its unit
list from the [frozen definitions](../validation/sensitivity_definitions.json).
The [synthetic checks](../validate_synthetic.py) exercise the SQLite form
using in-memory fixtures.
