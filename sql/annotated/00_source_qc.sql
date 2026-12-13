-- Compare row totals with distinct candidate keys and count missing key fields.
-- The separate diagnosis key audit checks what happens when ICD version is added.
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
-- Keep unmatched admissions visible so missing patient links can be counted.
SELECT 'orphan_admissions_patient', COUNTIF(p.subject_id IS NULL), NULL, NULL, NULL
FROM `physionet-data.mimiciv_3_1_hosp.admissions` a
LEFT JOIN `physionet-data.mimiciv_3_1_hosp.patients` p ON a.subject_id=p.subject_id
UNION ALL
-- Match on both admission and patient IDs to catch links to the wrong patient.
SELECT 'orphan_diagnosis_admission_or_subject_mismatch', COUNTIF(a.hadm_id IS NULL), NULL, NULL, NULL
FROM `physionet-data.mimiciv_3_1_hosp.diagnoses_icd` d
LEFT JOIN `physionet-data.mimiciv_3_1_hosp.admissions` a ON d.hadm_id=a.hadm_id AND d.subject_id=a.subject_id
UNION ALL
SELECT 'orphan_icu_admission_or_subject_mismatch', COUNTIF(a.hadm_id IS NULL), NULL, NULL, NULL
FROM `physionet-data.mimiciv_3_1_icu.icustays` i
LEFT JOIN `physionet-data.mimiciv_3_1_hosp.admissions` a ON i.hadm_id=a.hadm_id AND i.subject_id=a.subject_id
ORDER BY source;
