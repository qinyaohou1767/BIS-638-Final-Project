"""Write source QC and the admission-level SQL for the local analyses.

The extract retains all eligible HF admissions so S01 can select the first
principal-coded admission and S08 can analyze repeat admissions. Running
this module writes SQL templates for the full extract and its two partitions.
"""
from pathlib import Path
from cohort_sql import ctes

def eligible_extract(part=None):
    """Return the eligible-admissions SELECT, optionally restricted by parity.

    Partitions 0 and 1 jointly cover the extract. Partitioning on subject_id
    keeps all admissions for a given patient together for the window ranks.
    """
    partition = '' if part is None else f'WHERE MOD(e.subject_id, 2) = {int(part)}\n'
    # Read from eligible so later admissions are still available. For S01,
    # the local analysis keeps principal-coded rows and uses the rank within
    # that subset. A0 uses the rank across all eligible rows for the patient.
    return ctes() + """
SELECT e.*, CONCAT('G', CAST(e.dm_flag AS STRING), CAST(e.ckd_flag AS STRING)) AS comorbidity_group,
    ROW_NUMBER() OVER (PARTITION BY e.subject_id ORDER BY e.admittime, e.hadm_id) AS index_rank_any,
    ROW_NUMBER() OVER (PARTITION BY e.subject_id, e.hf_principal_flag ORDER BY e.admittime, e.hadm_id) AS index_rank_within_hf_position,
    CASE WHEN COALESCE(i.n_icu_stays, 0) > 0 THEN 1 ELSE 0 END AS icu_use,
    COALESCE(i.n_icu_stays, 0) AS n_icu_stays, i.first_icu_intime, i.icu_total_days,
    COALESCE(i.n_icu_time_anomalies, 0) AS n_icu_time_anomalies
FROM eligible e
LEFT JOIN icu_by_admission i ON e.subject_id = i.subject_id AND e.hadm_id = i.hadm_id
""" + partition + 'ORDER BY e.subject_id, e.admittime, e.hadm_id;\n'

if __name__ == '__main__':
    folder = Path(__file__).parent/'sql'
    (folder/'04_eligible_admissions_extract.sql').write_text(eligible_extract())
    # Patient ID parity puts every admission in exactly one of the two exports.
    for part in (0, 1):
        (folder/f'04_eligible_admissions_part{part}.sql').write_text(
            '-- Deterministic export partition, NOT a sample: use BOTH parts.\n'+eligible_extract(part))
    # Source primary-key and referential checks stay in BigQuery, returning only
    # aggregate counts. Avoid relying on a duplicate-free final mart as evidence
    # that the original joins and source keys were correct.
    (folder/'00_source_qc.sql').write_text("""-- Diagnosis sequence is only a candidate key here; see 00_diagnosis_key_audit.sql for full composite-key verification.
WITH checks AS (
SELECT 'patients' AS source, COUNT(*) AS n_records,
 COUNT(DISTINCT CAST(subject_id AS STRING)) AS n_unique_keys,
 COUNTIF(subject_id IS NULL) AS n_null_keys
FROM `physionet-data.mimiciv_3_1_hosp.patients`
UNION ALL SELECT 'admissions', COUNT(*), COUNT(DISTINCT CAST(hadm_id AS STRING)), COUNTIF(subject_id IS NULL OR hadm_id IS NULL)
FROM `physionet-data.mimiciv_3_1_hosp.admissions`
UNION ALL SELECT 'diagnoses_icd', COUNT(*), COUNT(DISTINCT CONCAT(CAST(hadm_id AS STRING), ':', CAST(seq_num AS STRING))), COUNTIF(subject_id IS NULL OR hadm_id IS NULL OR seq_num IS NULL)
FROM `physionet-data.mimiciv_3_1_hosp.diagnoses_icd`
UNION ALL SELECT 'd_icd_diagnoses', COUNT(*), COUNT(DISTINCT CONCAT(CAST(icd_version AS STRING), ':', icd_code)), COUNTIF(icd_version IS NULL OR icd_code IS NULL)
FROM `physionet-data.mimiciv_3_1_hosp.d_icd_diagnoses`
UNION ALL SELECT 'icustays', COUNT(*), COUNT(DISTINCT CAST(stay_id AS STRING)), COUNTIF(subject_id IS NULL OR hadm_id IS NULL OR stay_id IS NULL)
FROM `physionet-data.mimiciv_3_1_icu.icustays`
)
SELECT *, n_records - n_unique_keys AS duplicate_key_excess FROM checks
UNION ALL
SELECT 'orphan_admissions_patient', COUNTIF(p.subject_id IS NULL), NULL, NULL, NULL
FROM `physionet-data.mimiciv_3_1_hosp.admissions` a
LEFT JOIN `physionet-data.mimiciv_3_1_hosp.patients` p ON a.subject_id=p.subject_id
UNION ALL
SELECT 'orphan_diagnosis_admission_or_subject_mismatch', COUNTIF(a.hadm_id IS NULL), NULL, NULL, NULL
FROM `physionet-data.mimiciv_3_1_hosp.diagnoses_icd` d
LEFT JOIN `physionet-data.mimiciv_3_1_hosp.admissions` a ON d.hadm_id=a.hadm_id AND d.subject_id=a.subject_id
UNION ALL
SELECT 'orphan_icu_admission_or_subject_mismatch', COUNTIF(a.hadm_id IS NULL), NULL, NULL, NULL
FROM `physionet-data.mimiciv_3_1_icu.icustays` i
LEFT JOIN `physionet-data.mimiciv_3_1_hosp.admissions` a ON i.hadm_id=a.hadm_id AND i.subject_id=a.subject_id
ORDER BY source;
""")
    print('Prepared all eligible HF admission extract and source key QC.')
