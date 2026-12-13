-- Independently written audit: does not import cohort_sql.py or its CTEs.
-- EXISTS tests avoid diagnosis/ICU join fanout; selection precedes outcomes.
-- Apply the adult age, date, and HF checks before identifying the index admission.
WITH hf_admissions AS (
  SELECT a.subject_id,a.hadm_id,a.admittime,a.dischtime
  FROM `physionet-data.mimiciv_3_1_hosp.admissions` a
  JOIN `physionet-data.mimiciv_3_1_hosp.patients` p USING(subject_id)
  WHERE a.admittime IS NOT NULL AND a.dischtime IS NOT NULL
    AND a.dischtime>=a.admittime
    AND p.anchor_age+EXTRACT(YEAR FROM a.admittime)-p.anchor_year>=18
    AND EXISTS (
      SELECT 1 FROM `physionet-data.mimiciv_3_1_hosp.diagnoses_icd` d
      WHERE d.subject_id=a.subject_id AND d.hadm_id=a.hadm_id
        AND ((d.icd_version=9 AND STARTS_WITH(UPPER(REPLACE(TRIM(d.icd_code),'.','')),'428'))
          OR (d.icd_version=10 AND STARTS_WITH(UPPER(REPLACE(TRIM(d.icd_code),'.','')),'I50')))
    )
  -- Take the earliest eligible admission and use hadm_id to break ties.
  QUALIFY ROW_NUMBER() OVER(PARTITION BY a.subject_id ORDER BY a.admittime,a.hadm_id)=1
), flagged AS (
  -- Look up recorded comorbidities and both ICU indicators on the selected admission.
  SELECT h.*,
    EXISTS(SELECT 1 FROM `physionet-data.mimiciv_3_1_hosp.diagnoses_icd` d
      WHERE d.subject_id=h.subject_id AND d.hadm_id=h.hadm_id AND
      ((d.icd_version=9 AND REGEXP_CONTAINS(UPPER(REPLACE(TRIM(d.icd_code),'.','')),r'^(249|250)'))
       OR (d.icd_version=10 AND REGEXP_CONTAINS(UPPER(REPLACE(TRIM(d.icd_code),'.','')),r'^E(08|09|10|11|13)')))) AS dm,
    EXISTS(SELECT 1 FROM `physionet-data.mimiciv_3_1_hosp.diagnoses_icd` d
      WHERE d.subject_id=h.subject_id AND d.hadm_id=h.hadm_id AND
      ((d.icd_version=9 AND STARTS_WITH(UPPER(REPLACE(TRIM(d.icd_code),'.','')),'585'))
       OR (d.icd_version=10 AND STARTS_WITH(UPPER(REPLACE(TRIM(d.icd_code),'.','')),'N18')))) AS ckd,
    EXISTS(SELECT 1 FROM `physionet-data.mimiciv_3_1_icu.icustays` i
      WHERE i.subject_id=h.subject_id AND i.hadm_id=h.hadm_id) AS main_icu,
    EXISTS(SELECT 1 FROM `physionet-data.mimiciv_3_1_hosp.transfers` t
      WHERE t.subject_id=h.subject_id AND t.hadm_id=h.hadm_id
      AND t.careunit IN ('Cardiac Vascular Intensive Care Unit (CVICU)',
       'Coronary Care Unit (CCU)','Intensive Care Unit (ICU)',
       'Medical Intensive Care Unit (MICU)','Medical/Surgical Intensive Care Unit (MICU/SICU)',
       'Neuro Surgical Intensive Care Unit (Neuro SICU)','Surgical Intensive Care Unit (SICU)',
       'Trauma SICU (TSICU)')) AS transfer_icu
  FROM hf_admissions h
), classified AS (
  -- Put the ICU-stay indicator first and the transfer indicator second.
  -- For example, agreement code 10 means an ICU stay only.
  SELECT *,CONCAT('G',IF(dm,'1','0'),IF(ckd,'1','0')) AS grp,
    CONCAT(CAST(CAST(main_icu AS INT64) AS STRING),CAST(CAST(transfer_icu AS INT64) AS STRING)) AS agreement
  FROM flagged
)
-- Return group sizes, ICU counts, and LOS totals for the local cross-check.
SELECT 'primary_group' AS record_type,grp AS label,COUNT(*) AS n,
  COUNT(DISTINCT subject_id) AS n_patients,COUNTIF(main_icu) AS icu_n,
  SUM(TIMESTAMP_DIFF(CAST(dischtime AS TIMESTAMP),CAST(admittime AS TIMESTAMP),SECOND)/86400.0) AS sum_los_days
FROM classified GROUP BY grp
UNION ALL
SELECT 'agreement',agreement,COUNT(*),COUNT(DISTINCT subject_id),NULL,NULL
FROM classified GROUP BY agreement
UNION ALL
-- For admissions where the ICU indicators disagree, list the unit labels
-- from each source. Count each admission once per label.
SELECT CONCAT('icustays_first_unit_',c.agreement),COALESCE(i.first_careunit,'[NULL]'),
  COUNT(DISTINCT c.hadm_id),COUNT(DISTINCT c.subject_id),NULL,NULL
FROM classified c JOIN `physionet-data.mimiciv_3_1_icu.icustays` i USING(subject_id,hadm_id)
WHERE c.main_icu!=c.transfer_icu GROUP BY c.agreement,i.first_careunit
UNION ALL
SELECT CONCAT('transfers_unit_',c.agreement),COALESCE(t.careunit,'[NULL]'),
  COUNT(DISTINCT c.hadm_id),COUNT(DISTINCT c.subject_id),NULL,NULL
FROM classified c JOIN `physionet-data.mimiciv_3_1_hosp.transfers` t USING(subject_id,hadm_id)
WHERE c.main_icu!=c.transfer_icu GROUP BY c.agreement,t.careunit
ORDER BY record_type,label;
