WITH mart AS (
WITH normalized_diagnoses AS (
    SELECT subject_id, hadm_id, seq_num, icd_version,
        UPPER(REPLACE(TRIM(icd_code), '.', '')) AS code
    FROM `physionet-data.mimiciv_3_1_hosp.diagnoses_icd`
), diagnosis_flags AS (
    SELECT subject_id, hadm_id, COUNT(*) AS diagnosis_record_count,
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
    WHERE age_at_admission >= 18 AND hf_flag = 1
        AND admittime IS NOT NULL AND dischtime IS NOT NULL
        AND dischtime >= admittime
), numbered AS (
    SELECT *, ROW_NUMBER() OVER (PARTITION BY subject_id ORDER BY admittime, hadm_id) AS admission_rank
    FROM eligible
), selected_admissions AS (
    SELECT * FROM numbered WHERE admission_rank = 1
)
SELECT s.subject_id, s.hadm_id, s.admittime, s.dischtime,
    s.age_at_admission, s.age_obfuscated_flag, s.gender, s.anchor_year_group,
    s.admission_type, s.hospital_expire_flag,
    s.hf_flag, s.hf_principal_flag, s.dm_flag, s.ckd_flag,
    CONCAT('G', CAST(s.dm_flag AS STRING), CAST(s.ckd_flag AS STRING)) AS comorbidity_group,
    s.diagnosis_record_count, s.hospital_los_days,
    CASE WHEN COALESCE(i.n_icu_stays, 0) > 0 THEN 1 ELSE 0 END AS icu_use,
    COALESCE(i.n_icu_stays, 0) AS n_icu_stays,
    i.first_icu_intime, i.icu_total_days,
    COALESCE(i.n_icu_time_anomalies, 0) AS n_icu_time_anomalies
FROM selected_admissions s
LEFT JOIN icu_by_admission i ON s.subject_id = i.subject_id AND s.hadm_id = i.hadm_id

ORDER BY s.subject_id, s.hadm_id
), dimensions AS (
SELECT *, CASE WHEN age_obfuscated_flag=1 THEN 'Age masked' WHEN age_at_admission<45 THEN '18-44' WHEN age_at_admission<65 THEN '45-64' WHEN age_at_admission<80 THEN '65-79' ELSE '80+' END AS age_band FROM mart
)
SELECT comorbidity_group, age_band, admission_type, GROUPING(comorbidity_group) AS group_subtotal, GROUPING(age_band) AS age_subtotal, GROUPING(admission_type) AS admission_subtotal, COUNT(*) AS n, SUM(icu_use) AS icu_n, SUM(hospital_los_days) AS sum_los_days, SAFE_DIVIDE(SUM(icu_use), COUNT(*)) AS icu_rate, AVG(hospital_los_days) AS mean_los_days
FROM dimensions
GROUP BY GROUPING SETS ((comorbidity_group,age_band,admission_type),(comorbidity_group,age_band),(comorbidity_group),())
ORDER BY group_subtotal,comorbidity_group,age_subtotal,age_band,admission_subtotal,admission_type;
