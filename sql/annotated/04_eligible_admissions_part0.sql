-- Deterministic export partition, NOT a sample: use BOTH parts.
-- Trim and normalize the code text before matching prefixes.
-- Keep the ICD version so each code is tested against the right code family.
WITH normalized_diagnoses AS (
    SELECT subject_id, hadm_id, seq_num, icd_version,
        UPPER(REPLACE(TRIM(icd_code), '.', '')) AS code
    FROM `physionet-data.mimiciv_3_1_hosp.diagnoses_icd`
), diagnosis_flags AS (
    -- Collapse diagnosis rows to one set of flags per admission before joining.
    -- A single matching row sets the flag even if the same condition is coded again.
    SELECT subject_id, hadm_id, COUNT(*) AS diagnosis_record_count,
        MAX(CASE WHEN ((icd_version = 9 AND (code LIKE '428%')) OR (icd_version = 10 AND (code LIKE 'I50%'))) THEN 1 ELSE 0 END) AS hf_flag,
        MAX(CASE WHEN ((icd_version = 9 AND (code LIKE '249%' OR code LIKE '250%')) OR (icd_version = 10 AND (code LIKE 'E08%' OR code LIKE 'E09%' OR code LIKE 'E10%' OR code LIKE 'E11%' OR code LIKE 'E13%'))) THEN 1 ELSE 0 END) AS dm_flag,
        MAX(CASE WHEN ((icd_version = 9 AND (code LIKE '585%')) OR (icd_version = 10 AND (code LIKE 'N18%'))) THEN 1 ELSE 0 END) AS ckd_flag,
        MAX(CASE WHEN ((icd_version = 9 AND (code LIKE '428%')) OR (icd_version = 10 AND (code LIKE 'I50%'))) AND seq_num = 1 THEN 1 ELSE 0 END) AS hf_principal_flag
    FROM normalized_diagnoses
    GROUP BY subject_id, hadm_id
), icu_by_admission AS (
    -- Summarize ICU stays before joining so multiple stays don't multiply admissions.
    -- Only valid time pairs contribute to ICU days. Count timing problems separately.
    SELECT subject_id, hadm_id, COUNT(DISTINCT stay_id) AS n_icu_stays,
        MIN(intime) AS first_icu_intime,
        SUM(CASE WHEN outtime >= intime THEN TIMESTAMP_DIFF(CAST(outtime AS TIMESTAMP), CAST(intime AS TIMESTAMP), SECOND) / 86400.0 ELSE NULL END) AS icu_total_days,
        SUM(CASE WHEN intime IS NULL OR outtime IS NULL OR outtime < intime THEN 1 ELSE 0 END) AS n_icu_time_anomalies
    FROM `physionet-data.mimiciv_3_1_icu.icustays`
    GROUP BY subject_id, hadm_id
), base AS (
    SELECT a.subject_id, a.hadm_id, a.admittime, a.dischtime,
        -- Estimate age in the admission year and keep the masking flag from anchor_age.
        p.anchor_age + EXTRACT(YEAR FROM a.admittime) - p.anchor_year AS age_at_admission,
        CASE WHEN p.anchor_age = 91 THEN 1 ELSE 0 END AS age_obfuscated_flag,
        p.gender, p.anchor_year_group, a.admission_type,
        a.hospital_expire_flag,
        COALESCE(d.hf_flag, 0) AS hf_flag,
        COALESCE(d.hf_principal_flag, 0) AS hf_principal_flag,
        COALESCE(d.dm_flag, 0) AS dm_flag,
        COALESCE(d.ckd_flag, 0) AS ckd_flag,
        COALESCE(d.diagnosis_record_count, 0) AS diagnosis_record_count,
        -- Use elapsed seconds for LOS so partial days count.
        TIMESTAMP_DIFF(CAST(a.dischtime AS TIMESTAMP), CAST(a.admittime AS TIMESTAMP), SECOND) / 86400.0 AS hospital_los_days
    FROM `physionet-data.mimiciv_3_1_hosp.admissions` a
    INNER JOIN `physionet-data.mimiciv_3_1_hosp.patients` p ON a.subject_id = p.subject_id
    LEFT JOIN diagnosis_flags d ON a.subject_id = d.subject_id AND a.hadm_id = d.hadm_id
), eligible AS (
    -- An admission qualifies if it has valid dates, an adult age estimate,
    -- and a recorded HF code in any diagnosis position.
    SELECT * FROM base
    WHERE age_at_admission >= 18 AND hf_flag = 1
        AND admittime IS NOT NULL AND dischtime IS NOT NULL
        AND dischtime >= admittime
), numbered AS (
    SELECT *, ROW_NUMBER() OVER (PARTITION BY subject_id ORDER BY admittime, hadm_id) AS admission_rank
    FROM eligible
), selected_admissions AS (
    SELECT * FROM numbered WHERE admission_rank = 1
)
-- Export all eligible stays so repeated admissions are available locally.
-- The two ranks support any-position HF and principal-HF index selection.
SELECT e.*, CONCAT('G', CAST(e.dm_flag AS STRING), CAST(e.ckd_flag AS STRING)) AS comorbidity_group,
    ROW_NUMBER() OVER (PARTITION BY e.subject_id ORDER BY e.admittime, e.hadm_id) AS index_rank_any,
    ROW_NUMBER() OVER (PARTITION BY e.subject_id, e.hf_principal_flag ORDER BY e.admittime, e.hadm_id) AS index_rank_within_hf_position,
    CASE WHEN COALESCE(i.n_icu_stays, 0) > 0 THEN 1 ELSE 0 END AS icu_use,
    COALESCE(i.n_icu_stays, 0) AS n_icu_stays, i.first_icu_intime, i.icu_total_days,
    COALESCE(i.n_icu_time_anomalies, 0) AS n_icu_time_anomalies
FROM eligible e
-- Keep admissions that have no ICU stay. Their ICU-use indicator is zero.
LEFT JOIN icu_by_admission i ON e.subject_id = i.subject_id AND e.hadm_id = i.hadm_id
-- Split by patient ID so all admissions for one patient stay in the same file.
WHERE MOD(e.subject_id, 2) = 0
ORDER BY e.subject_id, e.admittime, e.hadm_id;
