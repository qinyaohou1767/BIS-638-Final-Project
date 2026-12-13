-- Use the same code normalization and version-specific prefixes as the cohort query.
WITH normalized AS (
    SELECT subject_id, hadm_id, icd_version, seq_num,
        UPPER(REPLACE(TRIM(icd_code), '.', '')) AS code
    FROM `physionet-data.mimiciv_3_1_hosp.diagnoses_icd`
), observed AS (
    -- Count diagnosis rows and distinct admissions separately.
    -- An admission can contain more than one row for the same code.
    SELECT icd_version, code, COUNT(*) AS n_records,
        COUNT(DISTINCT hadm_id) AS n_admissions
    FROM normalized WHERE ((icd_version = 9 AND (code LIKE '428%')) OR (icd_version = 10 AND (code LIKE 'I50%'))) OR ((icd_version = 9 AND (code LIKE '249%' OR code LIKE '250%')) OR (icd_version = 10 AND (code LIKE 'E08%' OR code LIKE 'E09%' OR code LIKE 'E10%' OR code LIKE 'E11%' OR code LIKE 'E13%'))) OR ((icd_version = 9 AND (code LIKE '585%')) OR (icd_version = 10 AND (code LIKE 'N18%')))
    GROUP BY icd_version, code
)
SELECT o.icd_version, o.code, d.long_title, o.n_records, o.n_admissions,
    CASE WHEN ((o.icd_version = 9 AND (o.code LIKE '428%')) OR (o.icd_version = 10 AND (o.code LIKE 'I50%'))) THEN 1 ELSE 0 END AS hf_match,
    CASE WHEN ((o.icd_version = 9 AND (o.code LIKE '249%' OR o.code LIKE '250%')) OR (o.icd_version = 10 AND (o.code LIKE 'E08%' OR o.code LIKE 'E09%' OR o.code LIKE 'E10%' OR o.code LIKE 'E11%' OR o.code LIKE 'E13%'))) THEN 1 ELSE 0 END AS dm_match,
    CASE WHEN ((o.icd_version = 9 AND (o.code LIKE '585%')) OR (o.icd_version = 10 AND (o.code LIKE 'N18%'))) THEN 1 ELSE 0 END AS ckd_match
FROM observed o
-- Keep observed codes even when the dictionary has no matching title.
LEFT JOIN `physionet-data.mimiciv_3_1_hosp.d_icd_diagnoses` d
    ON o.icd_version = d.icd_version
    AND o.code = UPPER(REPLACE(TRIM(d.icd_code), '.', ''))
ORDER BY o.icd_version, o.code;
