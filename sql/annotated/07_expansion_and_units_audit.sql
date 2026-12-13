-- Normalize code text for the rule checks and keep the version for lookup.
WITH d AS (
SELECT hadm_id,icd_version,UPPER(REPLACE(TRIM(icd_code),'.','')) AS code
FROM `physionet-data.mimiciv_3_1_hosp.diagnoses_icd`
), matched AS (
-- Audit the additional HF and CKD rules separately. A diagnosis can match both.
SELECT 'HF_expansion' AS concept,* FROM d WHERE ((icd_version=9 AND code IN ('39891', '40201', '40211', '40291', '40401', '40403', '40411', '40413', '40491', '40493')) OR (icd_version=10 AND code IN ('I110', 'I130', 'I132')))
UNION ALL SELECT 'CKD_expansion',* FROM d WHERE ((icd_version=9 AND (code LIKE '403%' OR code LIKE '404%')) OR (icd_version=10 AND (code LIKE 'I12%' OR code LIKE 'I13%' OR code IN ('E0822','E0922','E1022','E1122','E1322'))))
), counts AS (
SELECT concept,icd_version,code,COUNT(*) AS n_records,COUNT(DISTINCT hadm_id) AS n_admissions FROM matched GROUP BY concept,icd_version,code
)
-- Attach dictionary titles while retaining any code with no matching title.
SELECT 'code' AS record_type,c.concept,c.icd_version,c.code,dict.long_title,c.n_records,c.n_admissions
FROM counts c LEFT JOIN `physionet-data.mimiciv_3_1_hosp.d_icd_diagnoses` dict ON c.icd_version=dict.icd_version AND c.code=dict.icd_code
-- Inventory transfer and ICU-stay unit labels for review before choosing
-- the list used by the transfer-based ICU sensitivity analysis.
UNION ALL SELECT 'transfer_unit','careunit',NULL,t.careunit,t.careunit,COUNT(*),COUNT(DISTINCT t.hadm_id) FROM `physionet-data.mimiciv_3_1_hosp.transfers` t GROUP BY t.careunit
UNION ALL SELECT 'icu_unit','first_careunit',NULL,i.first_careunit,i.first_careunit,COUNT(*),COUNT(DISTINCT i.hadm_id) FROM `physionet-data.mimiciv_3_1_icu.icustays` i GROUP BY i.first_careunit
ORDER BY record_type,concept,icd_version,code;
