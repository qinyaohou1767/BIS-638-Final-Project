"""Evaluate alternative cohort, exposure, and ICU definitions for HF.

Read the saved primary and expanded admission partitions and the A0 index
cohort. Reselect the index under expanded HF eligibility for S03, modify one
classification on the A0 index for S04-S06, and analyze every eligible
admission for S08. Write derived cohorts to data_private/ and save summary,
agreement, and uncertainty outputs in results/.
"""
from pathlib import Path
import json
import numpy as np
import pandas as pd
from analyze import ROOT, DATA, OUT, GROUPS, SEED, REPS, cohort_summary

def group_labels(frame):
    """Encode the DM and CKD flags for the current sensitivity definition."""
    return 'G'+frame.dm_flag.astype(int).astype(str)+frame.ckd_flag.astype(int).astype(str)

def main():
    """Check the expanded export and write S03-S06 and S08 results."""
    a=pd.read_csv(DATA/'cohort_A0.csv')
    source=pd.concat([pd.read_csv(DATA/f'eligible_part{i}.csv') for i in (0,1)],ignore_index=True)
    parts=[pd.read_csv(DATA/f'expanded_part{i}.csv') for i in (0,1)]
    assert [len(x) for x in parts]==[40395,40494], 'Incomplete expanded exports'
    assert all((parts[i].subject_id%2==i).all() for i in (0,1))
    expanded=pd.concat(parts,ignore_index=True)
    assert not expanded.hadm_id.duplicated().any()
    # Expanded HF and CKD should keep every original match. The type-2-compatible DM flag
    # should only mark admissions that already meet the original DM definition.
    assert (expanded.hf_expanded_flag>=expanded.hf_flag).all()
    assert (expanded.ckd_expanded_flag>=expanded.ckd_flag).all()
    assert (expanded.dm_t2_compatible_flag<=expanded.dm_flag).all()
    # Confirm the broader extract contains the original HF admissions and outcomes.
    old=expanded[expanded.hf_flag.eq(1)]
    assert set(old.hadm_id)==set(source.hadm_id), 'Expanded extraction must preserve all original HF admissions'
    compared=source.merge(old,on=['subject_id','hadm_id'],validate='one_to_one',suffixes=('_a','_b'))
    for col in ['hospital_los_days','icu_use','dm_flag','ckd_flag','age_at_admission']:
        assert np.allclose(compared[col+'_a'],compared[col+'_b']), 'Main definition drift: '+col
    # S03 reselects one index after broadening the HF definition.
    expanded=expanded.sort_values(['subject_id','admittime','hadm_id'])
    assert (expanded.groupby('subject_id').cumcount()+1==expanded.expanded_index_rank).all()
    wide=expanded[expanded.expanded_index_rank.eq(1)].copy();wide['comorbidity_group']=group_labels(wide)
    # S04-S06 reuse A0's index and substitute the CKD flag, DM flag, or ICU outcome.
    joined=a.merge(expanded[['subject_id','hadm_id','ckd_expanded_flag','dm_t2_compatible_flag','transfers_icu_use']],
        on=['subject_id','hadm_id'],validate='one_to_one')
    assert len(joined)==len(a)
    ckd=joined.copy();ckd['ckd_flag']=ckd.ckd_expanded_flag;ckd['comorbidity_group']=group_labels(ckd)
    t2=joined.copy();t2['dm_flag']=t2.dm_t2_compatible_flag;t2['comorbidity_group']=group_labels(t2)
    transfer=joined.copy();transfer['icu_use']=transfer.transfers_icu_use
    assert np.array_equal(a.hospital_los_days.to_numpy(),transfer.hospital_los_days.to_numpy())
    variants={'S03':wide,'S04':ckd,'S05':t2,'S06':transfer,'S08':source}
    rows=[]
    for v,frame in variants.items():
        rows.append(cohort_summary(frame,v))
        frame.to_csv(DATA/f'cohort_{v}.csv',index=False)
    # Replace these variants on rerun and retain the rows from the primary stage.
    previous=pd.read_csv(OUT/'group_outcomes_all_variants.csv')
    previous=previous[~previous.version.isin(variants)]
    summary=pd.concat([previous,*rows],ignore_index=True).sort_values(['version','group'])
    summary.to_csv(OUT/'group_outcomes_all_variants.csv',index=False)
    # Rows show the original A0 group and columns show the revised group.
    # Keep every group in both dimensions even if no patients make a particular move.
    for version,frame in [('S04',ckd),('S05',t2)]:
        table=pd.crosstab(joined.comorbidity_group,frame.comorbidity_group).reindex(index=GROUPS,columns=GROUPS,fill_value=0)
        table.to_csv(OUT/f'{version}_reclassification.csv')
    # The off-diagonal cells indicate which ICU source picks up the admission.
    agreement=pd.crosstab(joined.icu_use,joined.transfers_icu_use).reindex(index=[0,1],columns=[0,1],fill_value=0)
    agreement.index.name='icustays_icu_use';agreement.columns.name='transfers_icu_use'
    agreement.to_csv(OUT/'S06_icu_definition_agreement.csv')
    # S08 changes the observation to admissions. Resample whole patients, keeping
    # every admission and all cross-group changes of each selected patient.
    people=np.sort(source.subject_id.unique())
    def matrix(column,operation):
        """Reduce admissions to patient-by-group counts or sums."""
        return source.pivot_table(index='subject_id',columns='comorbidity_group',values=column,aggfunc=operation,fill_value=0).reindex(index=people,columns=GROUPS,fill_value=0).to_numpy()
    # Weight each patient's counts and outcomes by its multiplicity in a bootstrap draw.
    n=matrix('hadm_id','count');los=matrix('hospital_los_days','sum');icu=matrix('icu_use','sum')
    rng=np.random.default_rng(SEED+8);draws=[]
    for i in range(0,REPS,20):
        weights=rng.multinomial(len(people),np.full(len(people),1/len(people)),size=min(20,REPS-i))
        # Patients are sampled as clusters, but the outcomes still use admission counts.
        denominators=weights@n
        draws.append(np.stack([(weights@los)/denominators,(weights@icu)/denominators],axis=-1))
    draws=np.concatenate(draws)
    effects=[]
    observed=cohort_summary(source,'S08').set_index('group')
    # Subtract the G00 estimate from the same draw so both groups use the same patient sample.
    for j,g in enumerate(GROUPS[1:],start=1):
        for k,metric,col in [(0,'los_mean_difference_days','los_mean'),(1,'icu_risk_difference','icu_rate')]:
            lo,hi=np.quantile(draws[:,j,k]-draws[:,0,k],[.025,.975])
            effects.append(dict(version='S08',group=g,reference='G00',metric=metric,
                estimate=observed.loc[g,col]-observed.loc['G00',col],ci_low=lo,ci_high=hi))
    pd.DataFrame(effects).to_csv(OUT/'S08_patient_cluster_bootstrap_effects.csv',index=False)
    # Admission-level Wilson intervals assume independent rows. Use clustered intervals for S08.
    summary['icu_ci_method']=np.where(summary.version.eq('S08'),'patient_cluster_bootstrap','Wilson')
    for j,g in enumerate(GROUPS):
        lo,hi=np.quantile(draws[:,j,1],[.025,.975])
        selection=summary.version.eq('S08') & summary.group.eq(g)
        summary.loc[selection,['icu_ci_low','icu_ci_high']]=[lo,hi]
    summary.to_csv(OUT/'group_outcomes_all_variants.csv',index=False)
    manifest={'expanded_hf_eligible_admissions':len(expanded),'expanded_hf_index_patients':len(wide),
        'expanded_additional_index_patients':len(wide)-len(a),
        'S04_reclassified_patients':int((joined.comorbidity_group!=ckd.comorbidity_group).sum()),
        'S05_reclassified_patients':int((joined.comorbidity_group!=t2.comorbidity_group).sum()),
        'S05_label':'Type 2 / unspecified type ICD-9 250 codes with fifth digit 0 or 2, or ICD-10 E11; not strictly adjudicated type 2 diabetes',
        'S06_discordant_patients':int((joined.icu_use!=joined.transfers_icu_use).sum()),
        'S06_los_unchanged':True,'S08_unit':'admission','S08_bootstrap_unit':'patient with all admissions retained',
        'S08_bootstrap_replicates':REPS,'S08_seed':SEED+8,'clinical_adjudication':'not performed; technical dictionary-title audit only'}
    (OUT/'sensitivity_manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    print(json.dumps(manifest,indent=2))

if __name__=='__main__':main()
