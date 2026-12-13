"""Reconcile saved BigQuery OLAP aggregates against the local A0 patient mart.

Run after the primary and sensitivity analyses. Both the OLAP aggregates
and extraction use the same cohort generator, so agreement tests aggregation
and export consistency. audit_experiments.py checks the separate SQL 09
export and independently reranks the local cohorts.

Write the checks to results/cross_validation.json and link audited numerical
values back to their source CSV cells in audit/numerical_trace.csv.
"""
from pathlib import Path
import json
import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parent
out=ROOT/'results'


def write_numerical_trace():
    """Record populated numerical cells with their source file and row number."""
    sources = {
        'primary': 'group_outcomes_all_variants.csv',
        'unadjusted': 'primary_unadjusted_effects.csv',
        'adjusted': 'standardized_differences.csv',
        'source_rows': 'source_qc.csv',
        'flow': 'cohort_flow.csv',
    }
    traces = []
    for section, filename in sources.items():
        frame = pd.read_csv(out / filename)
        if section == 'primary':
            # Keep the original row index so the trace points back to the
            # right line in the CSV that contains all the cohort variants.
            frame = frame[frame.version.eq('A0')]
        columns = frame.select_dtypes(include='number').columns
        for row_number, row in frame.iterrows():
            for column in columns:
                if pd.notna(row[column]):
                    traces.append({
                        'section': section,
                        'source_file': f'results/{filename}',
                        # CSV lines are one-based and line one is the header.
                        'csv_row_including_header': row_number + 2,
                        'column': column,
                        'value': row[column],
                        'status': 'read_from_source',
                    })
    pd.DataFrame(traces).to_csv(ROOT / 'audit' / 'numerical_trace.csv', index=False)


# Match the OLAP age bands, giving the mask flag precedence over numeric age.
a=pd.read_csv(ROOT/'data_private'/'cohort_A0.csv')
a['age_band']=np.select([a.age_obfuscated_flag.eq(1),a.age_at_admission.lt(45),a.age_at_admission.lt(65),a.age_at_admission.lt(80)],
    ['Age masked','18-44','45-64','65-79'],default='80+')
cube=pd.read_csv(out/'olap_cube.csv')
for row in cube.itertuples():
    # Apply each dimension's value only when it is present in the grouping set.
    # A subtotal includes all values on that dimension.
    b=a
    if row.group_subtotal==0:b=b[b.comorbidity_group.eq(row.comorbidity_group)]
    if row.age_subtotal==0:b=b[b.age_band.eq(row.age_band)]
    if row.admission_subtotal==0:b=b[b.admission_type.eq(row.admission_type)]
    # Check group size and event totals along with the reported averages.
    assert len(b)==row.n and int(b.icu_use.sum())==row.icu_n
    assert np.isclose(b.hospital_los_days.sum(),row.sum_los_days,rtol=1e-10,atol=1e-6)
    assert np.isclose(b.icu_use.mean(),row.icu_rate,rtol=1e-10)
    assert np.isclose(b.hospital_los_days.mean(),row.mean_los_days,rtol=1e-10)
# Compare the warehouse counts before and after picking one visit per patient.
flow=pd.read_csv(out/'cohort_flow.csv').set_index('stage')
assert int(flow.loc['04_eligible_hf','n_admissions'])==80590
assert int(flow.loc['05_first_eligible','n_admissions'])==len(a)==31364
# The source QC export counts duplicate keys, missing keys, and broken links.
qc=pd.read_csv(out/'source_qc.csv').set_index('source')
assert (qc.loc[['patients','admissions','icustays','d_icd_diagnoses'],'duplicate_key_excess']==0).all()
assert (qc.loc[qc.index.str.startswith('orphan_'),'n_records']==0).all()
assert (qc.loc[~qc.index.str.startswith('orphan_'),'n_null_keys']==0).all()
# The repeated admission sequences span ICD versions in the saved source audit.
keys=pd.read_csv(out/'diagnosis_key_audit.csv').set_index('key_definition')
assert keys.loc['hadm_id + seq_num + icd_version','duplicate_key_excess']==0
assert keys.loc['complete record','duplicate_key_excess']==0
assert keys.loc['repeated sequence groups; different ICD versions','n_records']==116
assert keys.loc['repeated sequence groups; different ICD versions','n_unique_keys']==116
models=json.loads((out/'model_diagnostics.json').read_text())
# Require full design rank as well as optimizer convergence.
assert all(x['converged'] and x['design_rank']==x['design_columns'] and not x['warnings'] for x in models)
# The crude models contain only group indicators. Their standardized values
# should recover the empirical ICU proportion and average LOS for each group.
summary=pd.read_csv(out/'group_outcomes_all_variants.csv')
std=pd.read_csv(out/'standardized_outcomes.csv')
for row in summary[summary.version.eq('A0')].itertuples():
    p=std[(std.model=='crude_logistic')&(std.group==row.group)].estimate.iloc[0]
    mu=std[(std.model=='crude_gamma_log')&(std.group==row.group)].estimate.iloc[0]
    assert np.isclose(p,row.icu_rate) and np.isclose(mu,row.los_mean)
report={'olap_rows_independently_reconciled':len(cube),'source_foreign_key_checks':'passed',
    'olap_scope':'Different aggregation engines; shared cohort SQL generator, not an independent phenotype definition',
    'source_non_diagnosis_primary_keys':'passed','diagnosis_sequence_key_excess':int(qc.loc['diagnoses_icd','duplicate_key_excess']),
    'diagnosis_key_note':'All 116 sequence repeats span different ICD versions; adding version yields a unique key. Official schema includes code and version.',
    'diagnosis_complete_record_duplicates':0,
    'source_key_nulls':0,'cohort_flow_matches':True,'model_rank_and_convergence':'passed',
    'unadjusted_models_reproduce_observed_group_rates_and_means':True}
(out/'cross_validation.json').write_text(json.dumps(report,indent=2)+'\n')
write_numerical_trace()
print(json.dumps(report,indent=2))
