"""Check cohort-selection and aggregation rules on in-memory SQLite fixtures.

The fixture covers eligibility, indexing, diagnosis matching, and outcome
derivation. Results are written to validation/synthetic_validation.json.
"""
import sqlite3,json,math
from pathlib import Path
from cohort_sql import cohort_query

def main():
    """Run all three index variants and exit with failure if a check fails."""
    db = sqlite3.connect(':memory:');db.row_factory=sqlite3.Row
    db.executescript('''
    CREATE TABLE patients(subject_id INT, gender TEXT, anchor_age INT, anchor_year INT, anchor_year_group TEXT);
    CREATE TABLE admissions(subject_id INT, hadm_id INT, admittime TEXT, dischtime TEXT, admission_type TEXT, hospital_expire_flag INT);
    CREATE TABLE diagnoses_icd(subject_id INT, hadm_id INT, seq_num INT, icd_code TEXT, icd_version INT);
    CREATE TABLE icustays(subject_id INT, hadm_id INT, stay_id INT, intime TEXT, outtime TEXT);
    ''')
    # Include adults, people near the age threshold, and a masked anchor age.
    ages={1:60,2:17,3:50,4:65,5:40,6:91,7:17,8:70}
    db.executemany('INSERT INTO patients VALUES (?,?,?,?,?)',[(i,'F' if i%2 else 'M',age,2100,'2008 - 2010') for i,age in ages.items()])
    # The order of these rows is deliberate. Patient 4 has tied admission
    # times, with the higher admission ID inserted first.
    admissions=[
      (1,101,'2100-01-01 00:00:00','2100-01-02 00:00:00',0),
      (1,102,'2100-02-01 12:00:00','2100-02-06 18:00:00',0),
      (1,103,'2100-03-01 00:00:00','2100-03-03 00:00:00',0),
      (2,201,'2100-01-01 00:00:00','2100-01-04 00:00:00',0),
      (2,202,'2101-01-01 00:00:00','2101-01-02 00:00:00',0),
      (3,301,'2100-01-03 00:00:00','2100-01-01 00:00:00',0),
      (3,302,'2100-02-01 00:00:00','2100-02-01 00:00:00',0),
      (4,402,'2100-01-01 00:00:00','2100-01-03 00:00:00',0),
      (4,401,'2100-01-01 00:00:00','2100-01-02 00:00:00',0),
      (5,501,'2100-01-01 00:00:00','2100-01-02 00:00:00',0),
      (6,601,'2100-01-01 00:00:00','2100-01-03 00:00:00',0),
      (7,701,'2100-01-01 00:00:00','2100-01-02 00:00:00',0),
      (8,801,'2100-01-01 00:00:00','2100-01-02 00:00:00',1),
      (8,802,'2100-02-01 00:00:00','2100-02-02 00:00:00',0),
    ]
    db.executemany('INSERT INTO admissions VALUES (?,?,?,?,?,?)',[(s,h,a,d,'EW EMER.',e) for s,h,a,d,e in admissions])
    # Repeat the HF diagnosis on a stay with two ICU stays to detect join
    # fanout. Include the same normalized code under a conflicting ICD version.
    dx=[(1,101,1,'J189',10),(1,102,2,'I50.9',10),(1,102,3,'I509',10),
        (1,102,4,'E119',10),(1,102,5,'N183',10),(1,103,1,'I509',10),
        (2,201,1,'I509',10),(2,202,1,'I509',10),
        (3,301,1,'I509',10),(3,302,1,'I509',10),(3,302,2,'E119',10),
        (4,401,1,'I509',10),(4,401,2,'N179',10),(4,402,1,'I509',10),
        (5,501,1,'I509',9),(6,601,1,'428.0',9),(6,601,2,'250.00',9),
        (6,601,3,'585.4',9),(7,701,1,'I509',10),(8,801,1,'I509',10),
        (8,802,1,'I509',10)]
    db.executemany('INSERT INTO diagnoses_icd VALUES (?,?,?,?,?)',dx)
    # Patient 2's ICU stay belongs to the admission before they were 18.
    # Their later eligible admission should have no ICU use.
    db.executemany('INSERT INTO icustays VALUES (?,?,?,?,?)',[
        (1,102,1001,'2100-02-02 00:00:00','2100-02-03 00:00:00'),
        (1,102,1002,'2100-02-04 00:00:00','2100-02-05 00:00:00'),
        (2,201,2001,'2100-01-01 00:00:00','2100-01-03 00:00:00')])
    # Reuse the same rows for baseline A0, principal-coded S01, and S02 survival.
    a0=[dict(r) for r in db.execute(cohort_query('sqlite'))]
    principal=[dict(r) for r in db.execute(cohort_query('sqlite','S01'))]
    survivors=[dict(r) for r in db.execute(cohort_query('sqlite','S02'))]
    by={r['subject_id']:r for r in a0}; primary_by={r['subject_id']:r for r in principal}
    checks={
      'six_expected_patients':set(by)=={1,2,3,4,6,8},
      'first_eligible_not_first_ever':by[1]['hadm_id']==102,
      'adult_filter_before_index':by[2]['hadm_id']==202 and by[2]['age_at_admission']==18,
      'invalid_dates_excluded_before_index':by[3]['hadm_id']==302,
      'valid_zero_los_retained':by[3]['hospital_los_days']==0,
      'deterministic_tie_break':by[4]['hadm_id']==401,
      'no_diagnosis_times_icu_row_multiplication':len(a0)==6 and len({r['hadm_id'] for r in a0})==6,
      'multiple_icu_stays_counted_once_for_use':by[1]['n_icu_stays']==2 and by[1]['icu_use']==1,
      'icu_aggregation_not_inflated_by_diagnoses':math.isclose(by[1]['icu_total_days'],2),
      'icu_on_other_admission_not_leaked':by[2]['icu_use']==0,
      'fractional_hospital_los':math.isclose(by[1]['hospital_los_days'],5.25),
      'icd_version_and_decimal_normalization':5 not in by and by[6]['comorbidity_group']=='G11',
      'aki_alone_not_ckd':by[4]['ckd_flag']==0,
      'high_age_deidentification_flag':by[6]['age_obfuscated_flag']==1,
      # S01 can pick a later principal-coded admission. S02 filters the A0
      # index after ranking, so patient 8's later surviving stay stays out.
      'principal_hf_reselects_first_eligible':primary_by[1]['hadm_id']==103,
      'survivor_analysis_does_not_reselect_later_admission':8 not in {r['subject_id'] for r in survivors} and len(survivors)==5,
    }
    result={'data_kind':'wholly_synthetic_not_MIMIC','engine':'SQLite','bigquery_dialect_executed':False,
            'checks':checks,'passed':sum(checks.values()),'total':len(checks),'all_passed':all(checks.values())}
    out=Path(__file__).parent/'validation';out.mkdir(exist_ok=True)
    (out/'synthetic_validation.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2))
    if not result['all_passed']:raise SystemExit(1)

if __name__=='__main__':main()
