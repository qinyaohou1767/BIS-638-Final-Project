WITH normalized_diagnoses AS (
    SELECT subject_id, hadm_id, seq_num, icd_version,
        UPPER(REPLACE(TRIM(icd_code), '.', '')) AS code
    FROM `physionet-data.mimiciv_3_1_hosp.diagnoses_icd`
), diagnosis_flags AS (
    SELECT subject_id, hadm_id, COUNT(*) AS diagnosis_record_count,
        MAX(CASE WHEN (((icd_version = 9 AND (code LIKE '428%')) OR (icd_version = 10 AND (code LIKE 'I50%'))) OR ((icd_version=9 AND code IN ('39891', '40201', '40211', '40291', '40401', '40403', '40411', '40413', '40491', '40493')) OR (icd_version=10 AND code IN ('I110', 'I130', 'I132')))) THEN 1 ELSE 0 END) AS hf_expanded_flag,
        MAX(CASE WHEN (((icd_version = 9 AND (code LIKE '585%')) OR (icd_version = 10 AND (code LIKE 'N18%'))) OR ((icd_version=9 AND (code LIKE '403%' OR code LIKE '404%')) OR (icd_version=10 AND (code LIKE 'I12%' OR code LIKE 'I13%' OR code IN ('E0822','E0922','E1022','E1122','E1322'))))) THEN 1 ELSE 0 END) AS ckd_expanded_flag,
        MAX(CASE WHEN ((icd_version=9 AND code LIKE '250%' AND LENGTH(code)=5 AND SUBSTR(code,-1) IN ('0','2')) OR (icd_version=10 AND code LIKE 'E11%')) THEN 1 ELSE 0 END) AS dm_t2_compatible_flag,
        MAX(CASE WHEN ((icd_version = 9 AND (code LIKE '428%')) OR (icd_version = 10 AND (code LIKE 'I50%'))) THEN 1 ELSE 0 END) AS hf_flag,
        MAX(CASE WHEN ((icd_version = 9 AND (code LIKE '249%' OR code LIKE '250%')) OR (icd_version = 10 AND (code LIKE 'E08%' OR code LIKE 'E09%' OR code LIKE 'E10%' OR code LIKE 'E11%' OR code LIKE 'E13%'))) THEN 1 ELSE 0 END) AS dm_flag,
        MAX(CASE WHEN ((icd_version = 9 AND (code LIKE '585%')) OR (icd_version = 10 AND (code LIKE 'N18%'))) THEN 1 ELSE 0 END) AS ckd_flag,
        MAX(CASE WHEN ((icd_version = 9 AND (code LIKE '428%')) OR (icd_version = 10 AND (code LIKE 'I50%'))) AND seq_num = 1 THEN 1 ELSE 0 END) AS hf_principal_flag
    FROM normalized_diagnoses
    GROUP BY subject_id, hadm_id
), icu_by_admission AS (
    SELECT subject_id, hadm_id, COUNT(DISTINCT stay_id) AS n_icu_stays,
        MIN(intime) AS first_icu_intime,
        SUM(CASE WHEN outtime >= intime THEN TIMESTAMP_DIFF(CAST(outtime AS TIMESTAMP), CAST(intime AS TIMESTAMP), SECOND) / 86400.0 ELSE NULL END) AS icu_total_days,
        SUM(CASE WHEN intime IS NULL OR outtime IS NULL OR outtime < intime THEN 1 ELSE 0 END) AS n_icu_time_anomalies
    FROM `physionet-data.mimiciv_3_1_icu.icustays`
    GROUP BY subject_id, hadm_id
), base AS (
    SELECT a.subject_id, a.hadm_id, a.admittime, a.dischtime,
        p.anchor_age + EXTRACT(YEAR FROM a.admittime) - p.anchor_year AS age_at_admission,
        CASE WHEN p.anchor_age = 91 THEN 1 ELSE 0 END AS age_obfuscated_flag,
        p.gender, p.anchor_year_group, a.admission_type,
        a.hospital_expire_flag,
        COALESCE(d.hf_flag, 0) AS hf_flag,
        COALESCE(d.hf_expanded_flag,0) AS hf_expanded_flag,
        COALESCE(d.ckd_expanded_flag,0) AS ckd_expanded_flag,
        COALESCE(d.dm_t2_compatible_flag,0) AS dm_t2_compatible_flag,
        COALESCE(d.hf_principal_flag, 0) AS hf_principal_flag,
        COALESCE(d.dm_flag, 0) AS dm_flag,
        COALESCE(d.ckd_flag, 0) AS ckd_flag,
        COALESCE(d.diagnosis_record_count, 0) AS diagnosis_record_count,
        TIMESTAMP_DIFF(CAST(a.dischtime AS TIMESTAMP), CAST(a.admittime AS TIMESTAMP), SECOND) / 86400.0 AS hospital_los_days
    FROM `physionet-data.mimiciv_3_1_hosp.admissions` a
    INNER JOIN `physionet-data.mimiciv_3_1_hosp.patients` p ON a.subject_id = p.subject_id
    LEFT JOIN diagnosis_flags d ON a.subject_id = d.subject_id AND a.hadm_id = d.hadm_id
), eligible AS (
    SELECT * FROM base
    WHERE age_at_admission >= 18 AND hf_expanded_flag = 1
        AND admittime IS NOT NULL AND dischtime IS NOT NULL
        AND dischtime >= admittime
), numbered AS (
    SELECT *, ROW_NUMBER() OVER (PARTITION BY subject_id ORDER BY admittime, hadm_id) AS admission_rank
    FROM eligible
), selected_admissions AS (
    SELECT * FROM numbered WHERE admission_rank = 1
), transfer_icu AS (
SELECT subject_id,hadm_id,MAX(CASE WHEN careunit IN ('Cardiac Vascular Intensive Care Unit (CVICU)', 'Coronary Care Unit (CCU)', 'Intensive Care Unit (ICU)', 'Medical Intensive Care Unit (MICU)', 'Medical/Surgical Intensive Care Unit (MICU/SICU)', 'Neuro Surgical Intensive Care Unit (Neuro SICU)', 'Surgical Intensive Care Unit (SICU)', 'Trauma SICU (TSICU)') THEN 1 ELSE 0 END) AS transfers_icu_use
FROM `physionet-data.mimiciv_3_1_hosp.transfers` WHERE hadm_id IS NOT NULL GROUP BY subject_id,hadm_id
)
SELECT e.subject_id,e.hadm_id,e.admittime,e.dischtime,e.age_at_admission,e.age_obfuscated_flag,e.gender,e.admission_type,
 e.hospital_expire_flag,e.hf_flag,e.dm_flag,e.ckd_flag,e.hf_expanded_flag,e.ckd_expanded_flag,e.dm_t2_compatible_flag,
 e.hospital_los_days,ROW_NUMBER() OVER(PARTITION BY e.subject_id ORDER BY e.admittime,e.hadm_id) AS expanded_index_rank,
 CASE WHEN COALESCE(i.n_icu_stays,0)>0 THEN 1 ELSE 0 END AS icu_use,
 COALESCE(t.transfers_icu_use,0) AS transfers_icu_use
FROM eligible e
LEFT JOIN icu_by_admission i ON e.subject_id=i.subject_id AND e.hadm_id=i.hadm_id
LEFT JOIN transfer_icu t ON e.subject_id=t.subject_id AND e.hadm_id=t.hadm_id
WHERE MOD(e.subject_id,2)=0
ORDER BY e.subject_id,e.admittime,e.hadm_id;
