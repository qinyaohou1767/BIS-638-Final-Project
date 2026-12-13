-- Check which fields distinguish diagnosis rows within an admission.
WITH d AS (
 SELECT subject_id, hadm_id, seq_num, icd_version, icd_code FROM `physionet-data.mimiciv_3_1_hosp.diagnoses_icd`
), seq_keys AS (
 -- For each admission and sequence number, count rows and ICD versions.
 SELECT hadm_id,seq_num,COUNT(*) AS n,COUNT(DISTINCT icd_version) AS versions FROM d GROUP BY hadm_id,seq_num
)
-- Compare the sequence-only key, the key with ICD version, and the full row.
-- The last line checks whether repeated sequence numbers span versions.
SELECT 'hadm_id + seq_num' AS key_definition, COUNT(*) AS n_records,
 COUNT(DISTINCT CONCAT(CAST(hadm_id AS STRING),':',CAST(seq_num AS STRING))) AS n_unique_keys,
 COUNT(*)-COUNT(DISTINCT CONCAT(CAST(hadm_id AS STRING),':',CAST(seq_num AS STRING))) AS duplicate_key_excess FROM d
UNION ALL SELECT 'hadm_id + seq_num + icd_version',COUNT(*),COUNT(DISTINCT CONCAT(CAST(hadm_id AS STRING),':',CAST(seq_num AS STRING),':',CAST(icd_version AS STRING))),COUNT(*)-COUNT(DISTINCT CONCAT(CAST(hadm_id AS STRING),':',CAST(seq_num AS STRING),':',CAST(icd_version AS STRING))) FROM d
UNION ALL SELECT 'complete record',COUNT(*),COUNT(DISTINCT TO_JSON_STRING(d)),COUNT(*)-COUNT(DISTINCT TO_JSON_STRING(d)) FROM d
UNION ALL SELECT 'repeated sequence groups; different ICD versions',COUNTIF(n>1),COUNTIF(n>1 AND versions>1),COUNTIF(n>1 AND versions=1) FROM seq_keys;
