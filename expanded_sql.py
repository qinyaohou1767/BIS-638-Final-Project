"""Generate technical audits and expanded admission extracts for S03-S06.

The extraction templates retain the baseline flags alongside the alternative
flags. Frozen definition inputs come from validation/sensitivity_definitions.json.
"""
from pathlib import Path
import json
from cohort_sql import match, ctes

# Match the reviewed combination-code additions by ICD version.
HF_EXTRA9=['39891','40201','40211','40291','40401','40403','40411','40413','40491','40493']
HF_EXTRA10=['I110','I130','I132']
def in_codes(values):
    """Format the predefined codes or frozen careunit names for SQL IN."""
    return '('+', '.join("'"+x+"'" for x in values)+')'
HF_EXTRA=f'((icd_version=9 AND code IN {in_codes(HF_EXTRA9)}) OR (icd_version=10 AND code IN {in_codes(HF_EXTRA10)}))'
# These codes supplement the baseline CKD flag in the sensitivity extract.
CKD_EXTRA="((icd_version=9 AND (code LIKE '403%' OR code LIKE '404%')) OR (icd_version=10 AND (code LIKE 'I12%' OR code LIKE 'I13%' OR code IN ('E0822','E0922','E1022','E1122','E1322'))))"
# ICD-9 250 codes ending in 0 or 2 include type 2 and unspecified type.
DM_T2="((icd_version=9 AND code LIKE '250%' AND LENGTH(code)=5 AND SUBSTR(code,-1) IN ('0','2')) OR (icd_version=10 AND code LIKE 'E11%'))"

def audit_query():
    """Return aggregate code-title counts and observed ICU or transfer unit counts."""
    # Keep code matches separate by concept. The same code can be relevant
    # to both expansions. Unit-label counts go in the same audit export.
    return f"""WITH d AS (
SELECT hadm_id,icd_version,UPPER(REPLACE(TRIM(icd_code),'.','')) AS code
FROM `physionet-data.mimiciv_3_1_hosp.diagnoses_icd`
), matched AS (
SELECT 'HF_expansion' AS concept,* FROM d WHERE {HF_EXTRA}
UNION ALL SELECT 'CKD_expansion',* FROM d WHERE {CKD_EXTRA}
), counts AS (
SELECT concept,icd_version,code,COUNT(*) AS n_records,COUNT(DISTINCT hadm_id) AS n_admissions FROM matched GROUP BY concept,icd_version,code
)
SELECT 'code' AS record_type,c.concept,c.icd_version,c.code,dict.long_title,c.n_records,c.n_admissions
FROM counts c LEFT JOIN `physionet-data.mimiciv_3_1_hosp.d_icd_diagnoses` dict ON c.icd_version=dict.icd_version AND c.code=dict.icd_code
UNION ALL SELECT 'transfer_unit','careunit',NULL,t.careunit,t.careunit,COUNT(*),COUNT(DISTINCT t.hadm_id) FROM `physionet-data.mimiciv_3_1_hosp.transfers` t GROUP BY t.careunit
UNION ALL SELECT 'icu_unit','first_careunit',NULL,i.first_careunit,i.first_careunit,COUNT(*),COUNT(DISTINCT i.hadm_id) FROM `physionet-data.mimiciv_3_1_icu.icustays` i GROUP BY i.first_careunit
ORDER BY record_type,concept,icd_version,code;
"""

def extract_query(units,part):
    """Return one expanded extract partition with both ICU-use indicators.

    Use frozen transfer careunit names. The subject-ID partition preserves
    each patient's stays and ranking, and each output row represents an
    eligible admission under the expanded HF definition.
    """
    # Retain the baseline joins and flags while adding alternatives at the
    # same admission grain. Local sensitivity runs choose the relevant flag.
    core=ctes()
    core=core.replace('COUNT(*) AS diagnosis_record_count,',f'''COUNT(*) AS diagnosis_record_count,
        MAX(CASE WHEN ({match('HF')} OR {HF_EXTRA}) THEN 1 ELSE 0 END) AS hf_expanded_flag,
        MAX(CASE WHEN ({match('CKD')} OR {CKD_EXTRA}) THEN 1 ELSE 0 END) AS ckd_expanded_flag,
        MAX(CASE WHEN {DM_T2} THEN 1 ELSE 0 END) AS dm_t2_compatible_flag,''')
    core=core.replace('COALESCE(d.hf_flag, 0) AS hf_flag,','''COALESCE(d.hf_flag, 0) AS hf_flag,
        COALESCE(d.hf_expanded_flag,0) AS hf_expanded_flag,
        COALESCE(d.ckd_expanded_flag,0) AS ckd_expanded_flag,
        COALESCE(d.dm_t2_compatible_flag,0) AS dm_t2_compatible_flag,''')
    # Expand HF eligibility before the SELECT computes the patient ranks.
    core=core.replace('age_at_admission >= 18 AND hf_flag = 1','age_at_admission >= 18 AND hf_expanded_flag = 1')
    # Reduce matching transfers to one flag per admission before comparing
    # ICU use from transfers with ICU use from the stay records.
    core+=f""", transfer_icu AS (
SELECT subject_id,hadm_id,MAX(CASE WHEN careunit IN {in_codes(units)} THEN 1 ELSE 0 END) AS transfers_icu_use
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
WHERE MOD(e.subject_id,2)={part}
ORDER BY e.subject_id,e.admittime,e.hadm_id;
"""
    return core

if __name__=='__main__':
    root=Path(__file__).parent
    (root/'sql'/'07_expansion_and_units_audit.sql').write_text(audit_query())
    definitions=root/'validation'/'sensitivity_definitions.json'
    if definitions.exists():
        # Check the exact expansion codes and distinct ICU units before
        # reproducing both executed extraction statements.
        frozen=json.loads(definitions.read_text())
        assert frozen['hf_extra_icd9_exact']==HF_EXTRA9
        assert frozen['hf_extra_icd10_exact']==HF_EXTRA10
        units=frozen['transfers_icu_careunits_exact']
        assert len(units)==len(set(units))==8
        for part in (0,1):
            (root/'sql'/f'08_expanded_part{part}.sql').write_text(extract_query(units,part))
        print('Regenerated expansion audit and both extracts using frozen, audited ICU units.')
    else:
        print('Prepared code/unit audit only; freeze reviewed definitions before generating extracts.')
