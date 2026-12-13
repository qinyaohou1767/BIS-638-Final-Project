"""Generate the baseline cohort, flow, and ICD audit SQL.

The BigQuery form targets MIMIC-IV v3.1. The SQLite form uses the same cohort
rules for the synthetic checks in validate_synthetic.py. Candidate families
are reviewed against the full-version ICD dictionary before interpretation.
"""
from pathlib import Path
import json

# Each family applies only to its listed ICD version. A zero flag indicates
# that no diagnosis matched the selected codes on that admission.
FAMILIES = {
    'HF': {9: ['428'], 10: ['I50']},
    'DM': {9: ['249', '250'], 10: ['E08', 'E09', 'E10', 'E11', 'E13']},
    'CKD': {9: ['585'], 10: ['N18']},
}
DATASETS = {'hosp': 'physionet-data.mimiciv_3_1_hosp',
            'icu': 'physionet-data.mimiciv_3_1_icu'}

def table(name, dialect, datasets):
    """Resolve a source name for BigQuery or the unqualified SQLite fixture."""
    module = 'icu' if name == 'icustays' else 'hosp'
    return name if dialect == 'sqlite' else f'`{datasets[module]}.{name}`'

def match(concept, field='code'):
    """Build a version-specific prefix predicate for a normalized ICD code."""
    clauses = []
    # Pair each prefix list with its version before combining the matches.
    # A code with the right prefix in the wrong version shouldn't set a flag.
    for version, prefixes in FAMILIES[concept].items():
        checks = ' OR '.join(f"{field} LIKE '{prefix}%'" for prefix in prefixes)
        clauses.append(f'(icd_version = {version} AND ({checks}))')
    return '(' + ' OR '.join(clauses) + ')'

def ctes(dialect='bigquery', variant='A0', datasets=None):
    """Build shared CTEs through selection of each patient's first eligible stay.

    A0 and S02 use any matching HF diagnosis. S01 applies the sequence-one
    HF criterion before ranking. Both source dialects break ties by hadm_id.
    """
    if dialect not in ('bigquery', 'sqlite') or variant not in ('A0', 'S01', 'S02'):
        raise ValueError('Unsupported dialect or experiment variant')
    datasets = datasets or DATASETS
    refs = {name: table(name, dialect, datasets) for name in
            ('patients', 'admissions', 'diagnoses_icd', 'icustays')}
    # Keep durations in fractional days in each dialect. The production
    # BigQuery form uses timestamp differences in seconds.
    if dialect == 'sqlite':
        year = "CAST(substr(a.admittime, 1, 4) AS INTEGER)"
        hospital_los = '(julianday(a.dischtime) - julianday(a.admittime))'
        icu_los = '(julianday(outtime) - julianday(intime))'
    else:
        year = 'EXTRACT(YEAR FROM a.admittime)'
        hospital_los = 'TIMESTAMP_DIFF(CAST(a.dischtime AS TIMESTAMP), CAST(a.admittime AS TIMESTAMP), SECOND) / 86400.0'
        icu_los = 'TIMESTAMP_DIFF(CAST(outtime AS TIMESTAMP), CAST(intime AS TIMESTAMP), SECOND) / 86400.0'
    # Collapse diagnosis flags and ICU stays separately at admission grain
    # before the joins. This prevents their source rows from multiplying.
    flag_selects = ',\n        '.join(
        f'MAX(CASE WHEN {match(concept)} THEN 1 ELSE 0 END) AS {concept.lower()}_flag'
        for concept in FAMILIES)
    hf_condition = 'hf_principal_flag = 1' if variant == 'S01' else 'hf_flag = 1'
    return f"""WITH normalized_diagnoses AS (
    SELECT subject_id, hadm_id, seq_num, icd_version,
        UPPER(REPLACE(TRIM(icd_code), '.', '')) AS code
    FROM {refs['diagnoses_icd']}
), diagnosis_flags AS (
    SELECT subject_id, hadm_id, COUNT(*) AS diagnosis_record_count,
        {flag_selects},
        MAX(CASE WHEN {match('HF')} AND seq_num = 1 THEN 1 ELSE 0 END) AS hf_principal_flag
    FROM normalized_diagnoses
    GROUP BY subject_id, hadm_id
), icu_by_admission AS (
    SELECT subject_id, hadm_id, COUNT(DISTINCT stay_id) AS n_icu_stays,
        MIN(intime) AS first_icu_intime,
        SUM(CASE WHEN outtime >= intime THEN {icu_los} ELSE NULL END) AS icu_total_days,
        SUM(CASE WHEN intime IS NULL OR outtime IS NULL OR outtime < intime THEN 1 ELSE 0 END) AS n_icu_time_anomalies
    FROM {refs['icustays']}
    GROUP BY subject_id, hadm_id
), base AS (
    SELECT a.subject_id, a.hadm_id, a.admittime, a.dischtime,
        p.anchor_age + {year} - p.anchor_year AS age_at_admission,
        CASE WHEN p.anchor_age = 91 THEN 1 ELSE 0 END AS age_obfuscated_flag,
        p.gender, p.anchor_year_group, a.admission_type,
        a.hospital_expire_flag,
        COALESCE(d.hf_flag, 0) AS hf_flag,
        COALESCE(d.hf_principal_flag, 0) AS hf_principal_flag,
        COALESCE(d.dm_flag, 0) AS dm_flag,
        COALESCE(d.ckd_flag, 0) AS ckd_flag,
        COALESCE(d.diagnosis_record_count, 0) AS diagnosis_record_count,
        {hospital_los} AS hospital_los_days
    FROM {refs['admissions']} a
    INNER JOIN {refs['patients']} p ON a.subject_id = p.subject_id
    LEFT JOIN diagnosis_flags d ON a.subject_id = d.subject_id AND a.hadm_id = d.hadm_id
), eligible AS (
    SELECT * FROM base
    WHERE age_at_admission >= 18 AND {hf_condition}
        AND admittime IS NOT NULL AND dischtime IS NOT NULL
        AND dischtime >= admittime
), numbered AS (
    SELECT *, ROW_NUMBER() OVER (PARTITION BY subject_id ORDER BY admittime, hadm_id) AS admission_rank
    FROM eligible
), selected_admissions AS (
    SELECT * FROM numbered WHERE admission_rank = 1
)"""

def cohort_query(dialect='bigquery', variant='A0', datasets=None):
    """Return the selected cohort at one row per retained patient.

    The comorbidity suffix records DM first and CKD second. The left join
    retains patients without an ICU stay and assigns them zero ICU use.
    """
    group = ("'G' || CAST(s.dm_flag AS TEXT) || CAST(s.ckd_flag AS TEXT)" if dialect == 'sqlite'
             else "CONCAT('G', CAST(s.dm_flag AS STRING), CAST(s.ckd_flag AS STRING))")
    # S02 keeps the original A0 index, then conditions on survival.
    survivor = '\nWHERE s.hospital_expire_flag = 0' if variant == 'S02' else ''
    return ctes(dialect, variant, datasets) + f"""
SELECT s.subject_id, s.hadm_id, s.admittime, s.dischtime,
    s.age_at_admission, s.age_obfuscated_flag, s.gender, s.anchor_year_group,
    s.admission_type, s.hospital_expire_flag,
    s.hf_flag, s.hf_principal_flag, s.dm_flag, s.ckd_flag,
    {group} AS comorbidity_group,
    s.diagnosis_record_count, s.hospital_los_days,
    CASE WHEN COALESCE(i.n_icu_stays, 0) > 0 THEN 1 ELSE 0 END AS icu_use,
    COALESCE(i.n_icu_stays, 0) AS n_icu_stays,
    i.first_icu_intime, i.icu_total_days,
    COALESCE(i.n_icu_time_anomalies, 0) AS n_icu_time_anomalies
FROM selected_admissions s
LEFT JOIN icu_by_admission i ON s.subject_id = i.subject_id AND s.hadm_id = i.hadm_id
{survivor}
ORDER BY s.subject_id, s.hadm_id"""

def flow_query(datasets=None):
    """Count admissions and distinct patients at each A0 eligibility stage."""
    # Use base for the early counts so they include admissions before the HF
    # filter. The last two counts come from the actual cohort CTEs.
    stages = [
        ('01_linked_admissions', 'base', '1=1'),
        ('02_valid_dates', 'base', 'admittime IS NOT NULL AND dischtime IS NOT NULL AND dischtime >= admittime'),
        ('03_valid_dates_adult', 'base', 'admittime IS NOT NULL AND dischtime IS NOT NULL AND dischtime >= admittime AND age_at_admission >= 18'),
        ('04_eligible_hf', 'eligible', '1=1'),
        ('05_first_eligible', 'selected_admissions', '1=1'),
    ]
    selections = [f"SELECT '{label}' AS stage, COUNT(*) AS n_admissions, COUNT(DISTINCT subject_id) AS n_patients FROM {source} WHERE {where}"
                  for label, source, where in stages]
    return ctes(datasets=datasets) + '\n' + '\nUNION ALL\n'.join(selections) + '\nORDER BY stage'

def code_audit_query(datasets=None):
    """Count selected normalized codes and attach their dictionary titles.

    Match the dictionary by code and ICD version. The left join exposes
    selected codes that lack a dictionary entry.
    """
    datasets = datasets or DATASETS
    # Count a code once per admission as well as once per diagnosis row.
    # The two totals can differ when an admission records the same code twice.
    cases = ' OR '.join(match(concept) for concept in FAMILIES)
    return f"""WITH normalized AS (
    SELECT subject_id, hadm_id, icd_version, seq_num,
        UPPER(REPLACE(TRIM(icd_code), '.', '')) AS code
    FROM `{datasets['hosp']}.diagnoses_icd`
), observed AS (
    SELECT icd_version, code, COUNT(*) AS n_records,
        COUNT(DISTINCT hadm_id) AS n_admissions
    FROM normalized WHERE {cases}
    GROUP BY icd_version, code
)
SELECT o.icd_version, o.code, d.long_title, o.n_records, o.n_admissions,
    CASE WHEN {match('HF','o.code').replace('icd_version', 'o.icd_version')} THEN 1 ELSE 0 END AS hf_match,
    CASE WHEN {match('DM','o.code').replace('icd_version', 'o.icd_version')} THEN 1 ELSE 0 END AS dm_match,
    CASE WHEN {match('CKD','o.code').replace('icd_version', 'o.icd_version')} THEN 1 ELSE 0 END AS ckd_match
FROM observed o
LEFT JOIN `{datasets['hosp']}.d_icd_diagnoses` d
    ON o.icd_version = d.icd_version
    AND o.code = UPPER(REPLACE(TRIM(d.icd_code), '.', ''))
ORDER BY o.icd_version, o.code"""

def write_queries(folder):
    """Write the code audit, index cohorts, and flow SQL to a directory."""
    folder.mkdir(parents=True, exist_ok=True)
    for variant in ('A0', 'S01', 'S02'):
        (folder/f'02_cohort_{variant}.sql').write_text('-- Draft conservative code families; audit before final interpretation.\n'+cohort_query(variant=variant)+';\n')
    (folder/'01_code_audit.sql').write_text(code_audit_query()+';\n')
    (folder/'03_cohort_flow.sql').write_text(flow_query()+';\n')

if __name__ == '__main__':
    base = Path(__file__).parent
    write_queries(base/'sql')
    # Write the code list from the same dictionary that generated the queries.
    (base/'candidate_code_families.json').write_text(json.dumps({
        'status': 'explicit_code_families_v1_see_validation_E01_code_audit_summary',
        'families': FAMILIES,
        'notes': ['HF combination codes are not automatically included.',
                  'CKD is explicitly coded CKD; AKI alone is excluded.',
                  'DM includes the listed secondary/drug-related/type 1/type 2/other families.',
                  'Clinical adjudication is not performed; see the full-version technical dictionary audit.']},ensure_ascii=False,indent=2)+'\n')
    print('Generated draft SQL for code audit, A0/S01/S02 cohorts, and cohort flow.')
