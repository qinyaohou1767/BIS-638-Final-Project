"""Verify the saved cohort and model outputs and run post-hoc analyses.

Run after analyze.py and analyze_sensitivity.py. This stage reranks the private
exports in SQLite, refits the adjusted models, and compares study totals with
the saved aggregate export from sql/09_independent_source_audit.sql.

The checks and supplementary results go to audit/ as CSV and JSON files.
The derived S09 cohort stays in data_private/. The source comparison uses
previously exported aggregates and the local files.
"""
from pathlib import Path
import hashlib
import json
import sqlite3
import time
import warnings
import numpy as np
import pandas as pd
import statsmodels.api as sm
from patsy import dmatrices, build_design_matrices
from scipy.special import expit
from analyze import GROUPS, bootstrap, cohort_summary

ROOT=Path(__file__).resolve().parent
DATA=ROOT/'data_private'; OUT=ROOT/'audit'; OUT.mkdir(exist_ok=True)

def write_json(name,obj):
    """Write an audit JSON file and normalize NumPy scalars to JSON values."""
    (OUT/name).write_text(json.dumps(obj,ensure_ascii=False,indent=2,
        default=lambda x:x.item() if isinstance(x,np.generic) else str(x),allow_nan=False)+'\n')

def local_selection_audit():
    """Rerank eligible admissions in SQLite and compare with the saved cohorts.

    Return the combined narrow export and per-cohort membership checks.
    SQLite uses the exported eligibility and diagnosis flags. The saved
    independent source aggregates provide a separate check on source selection.
    """
    # Each export was split by patient ID parity. Put the two halves back
    # together before using SQLite to rank the admissions again.
    raw=pd.concat([pd.read_csv(DATA/f'eligible_part{i}.csv') for i in (0,1)],ignore_index=True)
    wide=pd.concat([pd.read_csv(DATA/f'expanded_part{i}.csv') for i in (0,1)],ignore_index=True)
    conn=sqlite3.connect(':memory:'); raw.to_sql('hf',conn,index=False);wide.to_sql('wide',conn,index=False)
    # S01 and S03 change eligibility before ranking. S02 and S07 apply
    # their restrictions to the first eligible admission already selected.
    definitions={
      'A0':('hf','1=1','1=1'),
      'S01':('hf','hf_principal_flag=1','1=1'),
      'S02':('hf','1=1','hospital_expire_flag=0'),
      'S07':('hf','1=1','age_obfuscated_flag=0'),
      'S03':('wide','hf_expanded_flag=1','1=1')}
    checks=[]
    for v,(table,pre,post) in definitions.items():
        sql=f'''WITH ranked AS (SELECT *,ROW_NUMBER() OVER(
          PARTITION BY subject_id ORDER BY admittime,hadm_id) AS independently_ranked
          FROM {table} WHERE {pre})
          SELECT * FROM ranked WHERE independently_ranked=1 AND {post}'''
        # Align by admission ID so a cohort can differ in row order but
        # still has to contain the same visits and values.
        independent=pd.read_sql_query(sql,conn).set_index('hadm_id').sort_index()
        saved=pd.read_csv(DATA/f'cohort_{v}.csv').set_index('hadm_id').sort_index()
        assert independent.index.equals(saved.index),v+' index membership differs'
        for col in ['subject_id','dm_flag','ckd_flag','icu_use','hospital_los_days']:
            assert np.allclose(independent[col],saved[col]),v+' '+col+' differs'
        checks.append({'version':v,'n':len(saved),'all_admission_ids_and_five_fields_match':True})
    # Explicitly check exported dates without depending on the source rank columns.
    los=(pd.to_datetime(raw.dischtime)-pd.to_datetime(raw.admittime)).dt.total_seconds()/86400
    assert np.allclose(los,raw.hospital_los_days,atol=1e-9,rtol=0)
    conn.close()
    return raw,checks

def sensitivity_intervals():
    """Write pointwise bootstrap contrasts for the seven index-admission variants."""
    rows=[]
    for i in range(1,8):
        v=f'S{i:02}'; frame=pd.read_csv(DATA/f'cohort_{v}.csv')
        # Each of these cohorts has one admission per patient, so a row
        # represents one independent bootstrap sampling unit.
        assert not frame.subject_id.duplicated().any()
        _,effects=bootstrap(frame)
        effects.insert(0,'version',v);rows.append(effects)
    effects=pd.concat(rows,ignore_index=True)
    # Each of the seven cohorts reports four metrics for each comparison with G00.
    assert len(effects)==7*3*4
    effects.to_csv(OUT/'sensitivity_contrasts_95ci.csv',index=False)
    return effects

EXPOSURE="C(comorbidity_group, Treatment(reference='G00'))"
ADJUST=' + age10 + I(age10 ** 2) + age_obfuscated_flag + C(gender) + C(admission_type)'

def prepare(frame):
    """Center observed age at 65 years and scale age effects per decade."""
    data=frame.copy()
    # Assign masked ages zero on this scale and let the mask flag capture
    # their contribution to the model.
    data['age10']=np.where(data.age_obfuscated_flag.eq(0),(data.age_at_admission-65)/10,0)
    return data

def fit(data,outcome,adjust=ADJUST):
    """Fit the adjusted GLM and return the model, design matrix, and formula.

    Use a binomial logit for ICU use and a Gamma model with a log link for
    length of stay. Check convergence, design rank, and fitting warnings.
    """
    formula=outcome+' ~ '+EXPOSURE+adjust
    y,x=dmatrices(formula,data,return_type='dataframe',NA_action='raise')
    family=sm.families.Binomial() if outcome=='icu_use' else sm.families.Gamma(link=sm.families.links.Log())
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        model=sm.GLM(y,x,family=family).fit(cov_type='HC0',maxiter=200)
    assert model.converged and np.linalg.matrix_rank(x)==x.shape[1]
    assert not caught, str([str(w.message) for w in caught])
    return model,x,formula

def margins(data,outcome,model,design_info):
    """Average fitted outcomes for each group over the same observed covariates.

    Return the group means, their coefficient gradients, and the design
    matrices used for numerical derivative and influence checks.
    """
    points={};gradients={};matrices={}
    for g in GROUPS:
        new=data.copy();new['comorbidity_group']=g
        # Reuse the fitted design so the factor levels and any spline knots
        # stay fixed when we set every patient's comorbidity group to g.
        x=np.asarray(build_design_matrices([design_info],new)[0]);matrices[g]=x
        mu=model.family.link.inverse(x@np.asarray(model.params))
        # Independent derivative through the inverse-link implementation.
        derivative=model.family.link.inverse_deriv(x@np.asarray(model.params))
        points[g]=mu.mean();gradients[g]=(derivative[:,None]*x).mean(axis=0)
    return points,gradients,matrices

def contrast(points,gradients,cov,weights):
    """Construct a weighted contrast and pointwise Wald interval by the delta method."""
    val=sum(weights.get(g,0)*points[g] for g in GROUPS)
    # The group means use the same fitted coefficients, so the contrast
    # needs their joint uncertainty from the coefficient covariance matrix.
    grad=sum(weights.get(g,0)*gradients[g] for g in GROUPS)
    se=np.sqrt(max(0,float(grad@cov@grad)))
    return dict(estimate=val,se=se,ci_low=val-1.96*se,ci_high=val+1.96*se)

def models_and_supplements(primary,raw):
    """Recheck primary GLMs and write exploratory sensitivity and interaction outputs.

    Use the A0 patient cohort for refits and model diagnostics. Use the full
    narrow extract to rebuild the first eligible admission for S09.
    """
    data=prepare(primary); stored=pd.read_csv(ROOT/'results'/'model_coefficients.csv')
    diagnostics=[];interactions=[];supplements=[];calibration=[]
    for outcome in ['icu_use','hospital_los_days']:
        model,x,formula=fit(data,outcome)
        name='adjusted_'+('logistic' if outcome=='icu_use' else 'gamma_log')
        # Line up the saved estimates by term before comparing arrays.
        original=stored[stored.model.eq(name)].set_index('term').loc[x.columns]
        assert np.allclose(model.params,original.coefficient,rtol=1e-10,atol=1e-10)
        assert np.allclose(model.bse,original.robust_se,rtol=1e-10,atol=1e-10)
        means,grads,matrices=margins(data,outcome,model,x.design_info)
        # Check every coefficient derivative of every standardized group mean.
        maximum_error=0.; epsilon=1e-6; params=np.asarray(model.params)
        for g in GROUPS:
            for j in range(len(params)):
                plus=params.copy();minus=params.copy();plus[j]+=epsilon;minus[j]-=epsilon
                fd=(model.family.link.inverse(matrices[g]@plus).mean()-model.family.link.inverse(matrices[g]@minus).mean())/(2*epsilon)
                maximum_error=max(maximum_error,abs(fd-grads[g][j]))
        assert maximum_error<1e-6
        influence=model.get_influence(observed=True)
        cooks=np.asarray(influence.cooks_distance[0]);hat=np.asarray(influence.hat_matrix_diag)
        cov=np.asarray(model.cov_params())
        # Robust HC0 sandwich recomputation from per-observation scores/Hessian.
        score=np.asarray(model.model.score_obs(model.params,scale=model.scale))
        bread=np.linalg.inv(-np.asarray(model.model.hessian(model.params,scale=model.scale)))
        manual_cov=bread@(score.T@score)@bread
        assert np.allclose(manual_cov,cov,rtol=1e-6,atol=1e-10)
        worst=np.argsort(cooks)[-5:]
        # Drop influential rows from the fit while retaining the original
        # covariate distribution when averaging the refitted predictions.
        keep=np.ones(len(data),bool);keep[worst]=False
        reduced=sm.GLM(np.asarray(model.model.endog)[keep],np.asarray(x)[keep],family=model.family).fit(cov_type='HC0',maxiter=200)
        assert reduced.converged
        reduced_means={g:model.family.link.inverse(matrices[g]@np.asarray(reduced.params)).mean() for g in GROUPS}
        diagnostics.append(dict(model=name,n=len(data),formula=formula,coefficient_and_se_match=True,
            max_finite_difference_gradient_error=maximum_error,HC0_manual_sandwich_match=True,
            max_cooks_distance=float(cooks.max()),n_cooks_over_4_n=int((cooks>4/len(data)).sum()),
            max_leverage=float(hat.max()),max_abs_pearson_residual=float(np.abs(model.resid_pearson).max()),
            G11_G00_primary_difference=float(means['G11']-means['G00']),
            G11_G00_after_excluding_five_largest_Cooks=float(reduced_means['G11']-reduced_means['G00']),
            influence_exclusion_scope='stress check only; primary cohort and results unchanged'))
        # Compare both conditions with the sum of the single-condition
        # differences on the standardized outcome scale.
        weights={'G11':1,'G10':-1,'G01':-1,'G00':1}
        interactions.append(dict(outcome=outcome,scale='standardized_additive',
            definition='mu11 - mu10 - mu01 + mu00',**contrast(means,grads,cov,weights)))
        # Repeat the interaction contrast on the model link scale. G00 is
        # the reference level, so its group coefficient is zero.
        w=np.zeros(len(model.params))
        for g,value in [('G11',1),('G10',-1),('G01',-1)]:
            w[list(model.params.index).index(EXPOSURE+'[T.'+g+']')]=value
        val=float(w@model.params);se=np.sqrt(float(w@cov@w))
        interactions.append(dict(outcome=outcome,scale='ratio_of_conditional_'+('odds_ratios' if outcome=='icu_use' else 'mean_ratios'),
            definition='exp(beta11 - beta10 - beta01)',estimate=np.exp(val),se=np.nan,
            ci_low=np.exp(val-1.96*se),ci_high=np.exp(val+1.96*se)))
        if outcome=='icu_use':
            # Apparent calibration uses the same patients as the fit. Ties
            # in fitted probabilities can leave fewer than ten bins.
            bins=pd.qcut(model.fittedvalues,10,duplicates='drop')
            for level,idx in data.groupby(bins,observed=True).groups.items():
                calibration.append(dict(bin=str(level),n=len(idx),predicted=model.fittedvalues.loc[idx].mean(),observed=data.loc[idx,'icu_use'].mean()))
        # Vary one model assumption at a time. Use anchor_year_group as
        # a coarse era proxy because it describes the patient's anchor year.
        extra={
            'S10_age_spline':' + bs(age10, df=4, degree=3, include_intercept=False) + age_obfuscated_flag + C(gender) + C(admission_type)',
            'S11_anchor_era_proxy':ADJUST+' + C(anchor_year_group)'}
        for version,adjust in extra.items():
            fitted,xx,ff=fit(data,outcome,adjust)
            mm,gg,_=margins(data,outcome,fitted,xx.design_info)
            supplements.append(dict(version=version,outcome=outcome,n=len(data),formula=ff,
                interpretation='post-hoc association; pointwise delta CI conditional on empirical covariates',
                **contrast(mm,gg,np.asarray(fitted.cov_params()),{'G11':1,'G00':-1})))
    pd.DataFrame(interactions).to_csv(OUT/'DM_CKD_interaction.csv',index=False)
    pd.DataFrame(supplements).to_csv(OUT/'model_supplements.csv',index=False)
    pd.DataFrame(calibration).to_csv(OUT/'icu_apparent_calibration.csv',index=False)
    # Start with all eligible visits so a later visit can become the index
    # admission if the patient's earliest visit has an observation label.
    restricted=raw[~raw.admission_type.str.contains('OBSERVATION',regex=False)].sort_values(['subject_id','admittime','hadm_id']).drop_duplicates('subject_id')
    restricted.to_csv(DATA/'cohort_S09.csv',index=False)
    cohort_summary(restricted,'S09_no_observation_labels').to_csv(OUT/'S09_group_outcomes.csv',index=False)
    _,effects=bootstrap(restricted);effects.insert(0,'version','S09_no_observation_labels')
    effects.to_csv(OUT/'S09_contrasts.csv',index=False)
    # Measure how much of the cohort's total LOS comes from the longest stays.
    tail=primary.hospital_los_days
    return diagnostics,dict(S09_n=len(restricted),S09_rule='Exclude admission_type containing OBSERVATION, then reselect first eligible; not a validated inpatient-status field',
        S09_index_changed_among_shared_patients=int((primary.set_index('subject_id').hadm_id.reindex(restricted.subject_id).to_numpy()!=restricted.hadm_id.to_numpy()).sum()),
        LOS_p99=float(tail.quantile(.99)),LOS_over_60_days_n=int((tail>60).sum()),
        LOS_top_one_percent_share_of_total_days=float(tail.nlargest(int(np.ceil(len(tail)*.01))).sum()/tail.sum()),
        supplementary_status='Post-hoc exploratory; not prespecified confirmatory analyses',bootstrap_replicates=1000,seed=6380,
        clinical_adjudication=False)

def cloud_check(primary):
    """Compare the local A0 results with the saved independent BigQuery totals."""
    path=OUT/'independent_source_audit.csv'
    if not path.exists():return {'status':'pending_aggregate_export'}
    source=pd.read_csv(path)
    groups=source[source.record_type.eq('primary_group')].set_index('label')
    assert set(groups.index)==set(GROUPS)
    for g in GROUPS:
        b=primary[primary.comorbidity_group.eq(g)];s=groups.loc[g]
        assert int(s.n)==len(b)==int(s.n_patients) and int(s.icu_n)==int(b.icu_use.sum())
        assert np.isclose(s.sum_los_days,b.hospital_los_days.sum(),atol=1e-6,rtol=1e-10)
    # The source labels encode the ICU-stay flag first and the transfers
    # flag second, matching the rows and columns of the local table.
    agreement=source[source.record_type.eq('agreement')].set_index('label')
    old=pd.read_csv(ROOT/'results'/'S06_icu_definition_agreement.csv',index_col=0)
    for i in (0,1):
        for j in (0,1):assert int(agreement.loc[str(i)+str(j),'n'])==int(old.iloc[i,j])
    # Keep the source SQL checksum with the comparison for provenance.
    return {'status':'passed','source_query':'sql/09_independent_source_audit.sql',
        'shared_cohort_generator_used':False,'primary_group_counts_icu_counts_los_sums_match':True,
        'ICU_agreement_matches':True,'export_rows':len(source),
        'sql_sha256':hashlib.sha256((ROOT/'sql'/'09_independent_source_audit.sql').read_bytes()).hexdigest()}

def main():
    """Run the audit stages and record the results in audit/verification.json."""
    start=time.perf_counter();raw,selection=local_selection_audit()
    primary=pd.read_csv(DATA/'cohort_A0.csv')
    intervals=sensitivity_intervals()
    diagnostics,supplement=models_and_supplements(primary,raw)
    cloud=cloud_check(primary)
    record=dict(local_index_selection=selection,sensitivity_contrast_rows=len(intervals),
        independent_model_checks=diagnostics,independent_cloud_verification=cloud,
        supplement=supplement,elapsed_seconds=time.perf_counter()-start,
        scope='Checks on complete authorized extracts plus independent aggregate source SQL; no clinical adjudication or full clean-machine cloud re-extraction')
    write_json('verification.json',record)
    print(json.dumps(record,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
