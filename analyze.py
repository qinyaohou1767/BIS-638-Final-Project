"""Build the primary HF cohort and estimate hospital LOS and ICU use.

Read both saved eligible-admission partitions in data_private/. Write the A0,
S01, S02 and S07 cohorts there for later stages. Save tables, model diagnostics,
figures and run metadata in results/.

All comparisons describe associations based on discharge diagnosis codes.
"""
from pathlib import Path
import datetime as dt
import hashlib
import importlib.metadata as metadata
import json
import time
import warnings

import numpy as np
import pandas as pd
import matplotlib
# Use a headless backend for terminal runs and file export.
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import statsmodels.api as sm
from patsy import build_design_matrices, dmatrices
from statsmodels.stats.proportion import proportion_confint

ROOT = Path(__file__).resolve().parent
DATA = ROOT/'data_private'
OUT = ROOT/'results'
# The two digits encode the presence of DM and CKD codes, in that order.
GROUPS = ['G00','G10','G01','G11']
LABELS = {'G00':'Neither recorded','G10':'DM only','G01':'CKD only','G11':'DM + CKD'}
COLORS = ['#64748b','#2686a8','#d89b37','#a74c68']
# Keep the bootstrap draws reproducible across local reruns.
REPS = 1000
SEED = 6380

def save_json(path, data):
    """Write JSON, converting NumPy scalars and rejecting non-finite values."""
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2,default=lambda x:x.item() if isinstance(x,np.generic) else str(x),allow_nan=False)+'\n')

def cohort_summary(frame, version):
    """Summarize LOS and ICU use by group, with one row per exposure group.

    Count admissions and unique patients separately because S08 permits repeats.
    Supply Wilson ICU intervals for index cohorts. The sensitivity stage replaces
    the S08 intervals with patient-cluster bootstrap intervals.
    """
    rows=[]
    for g in GROUPS:
        a=frame.loc[frame.comorbidity_group==g]
        n=len(a); k=int(a.icu_use.sum())
        lo,hi=proportion_confint(k,n,alpha=.05,method='wilson') if n else (np.nan,np.nan)
        los=a.hospital_los_days
        rows.append(dict(version=version,group=g,label=LABELS[g],n=n,n_patients=a.subject_id.nunique(),
            icu_events=k,icu_rate=k/n if n else np.nan,icu_ci_low=lo,icu_ci_high=hi,
            los_mean=los.mean(),los_sd=los.std(),los_median=los.median(),los_q25=los.quantile(.25),
            los_q75=los.quantile(.75),los_p90=los.quantile(.9),los_max=los.max(),
            deaths=int(a.hospital_expire_flag.sum()),masked_age_n=int(a.age_obfuscated_flag.sum())))
    return pd.DataFrame(rows)

def bootstrap(frame):
    """Return pointwise 95% bootstrap intervals and unadjusted G00 contrasts.

    Each row represents one index patient. Resampling within each group keeps
    the observed group sizes fixed. Blocks bound the array size.
    """
    rng=np.random.default_rng(SEED); draws={}; ci=[]
    for g in GROUPS:
        a=frame.loc[frame.comorbidity_group==g]
        los=a.hospital_los_days.to_numpy(); icu=a.icu_use.to_numpy()
        if not len(a): raise ValueError('Empty primary exposure group')
        vals=[]
        for start in range(0,REPS,20):
            # Use the same sampled patients for the LOS and ICU summaries in each draw.
            indices=rng.integers(0,len(a),size=(min(20,REPS-start),len(a)))
            vals.append(np.column_stack([los[indices].mean(axis=1),np.median(los[indices],axis=1),icu[indices].mean(axis=1)]))
        draws[g]=np.vstack(vals)
        for i,metric in enumerate(['los_mean','los_median','icu_rate']):
            lo,hi=np.quantile(draws[g][:,i],[.025,.975])
            ci.append(dict(group=g,metric=metric,ci_low=lo,ci_high=hi))
    effects=[]
    # Compare the group and G00 estimates from the same replicate.
    for g in GROUPS[1:]:
        a=frame[frame.comorbidity_group==g]; b=frame[frame.comorbidity_group=='G00']
        for metric,i,point in [('los_mean_difference_days',0,a.hospital_los_days.mean()-b.hospital_los_days.mean()),
                ('los_median_difference_days',1,a.hospital_los_days.median()-b.hospital_los_days.median()),
                ('icu_risk_difference',2,a.icu_use.mean()-b.icu_use.mean())]:
            lo,hi=np.quantile(draws[g][:,i]-draws['G00'][:,i],[.025,.975])
            effects.append(dict(group=g,reference='G00',metric=metric,estimate=point,ci_low=lo,ci_high=hi))
        rr=draws[g][:,2]/draws['G00'][:,2]
        lo,hi=np.quantile(rr,[.025,.975])
        effects.append(dict(group=g,reference='G00',metric='icu_risk_ratio',
            estimate=a.icu_use.mean()/b.icu_use.mean(),ci_low=lo,ci_high=hi))
    return pd.DataFrame(ci),pd.DataFrame(effects)

def fit_models(frame):
    """Fit crude and adjusted GLMs and return estimates and diagnostics.

    Use logistic regression for ICU use and a log-link Gamma model for positive
    LOS. Standardize fitted means to the cohort covariate distribution and use
    the HC0 coefficient covariance for delta-method intervals.
    """
    data=frame.copy()
    # Center and scale unmasked age proxies. A separate indicator handles masked ages.
    data['age10']=np.where(data.age_obfuscated_flag.eq(0),(data.age_at_admission-65)/10,0)
    exposure="C(comorbidity_group, Treatment(reference='G00'))"
    adjust=' + age10 + I(age10 ** 2) + age_obfuscated_flag + C(gender) + C(admission_type)'
    coefficients=[]; standardized=[]; contrasts=[]; checks=[]
    for outcome in ['icu_use','hospital_los_days']:
        for adjusted in [False,True]:
            subset=data.copy()
            # Zero-length stays pass cohort validation, but the Gamma model needs positive LOS.
            if outcome=='hospital_los_days' and (subset[outcome]<=0).any():
                raise ValueError('Zero LOS found: pre-specify a zero-compatible model before fitting Gamma')
            family=sm.families.Binomial() if outcome=='icu_use' else sm.families.Gamma(link=sm.families.links.Log())
            formula=outcome+' ~ '+exposure+(adjust if adjusted else '')
            # Fail on missing model inputs so the fit cannot silently drop admissions.
            response, design = dmatrices(formula, subset, return_type='dataframe', NA_action='raise')
            design_info = design.design_info
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter('always')
                model=sm.GLM(response,design,family=family,missing='raise').fit(cov_type='HC0',maxiter=200)
            model_name=('adjusted_' if adjusted else 'crude_')+('logistic' if outcome=='icu_use' else 'gamma_log')
            if not model.converged: raise RuntimeError(model_name+' did not converge')
            cov=np.asarray(model.cov_params()); params=np.asarray(model.params)
            checks.append(dict(model=model_name,n=int(model.nobs),converged=bool(model.converged),
                formula=formula,covariance='HC0',design_rank=int(np.linalg.matrix_rank(model.model.exog)),
                design_columns=model.model.exog.shape[1],warnings=[str(w.message) for w in caught],
                pearson_chi2_per_df=float(model.pearson_chi2/model.df_resid),
                fitted_mean_min=float(model.fittedvalues.min()),fitted_mean_max=float(model.fittedvalues.max())))
            intervals=model.conf_int()
            for term in model.params.index:
                coefficients.append(dict(model=model_name,outcome=outcome,term=term,coefficient=model.params[term],
                    robust_se=model.bse[term],exp_coefficient=np.exp(model.params[term]),
                    exp_ci_low=np.exp(intervals.loc[term,0]),exp_ci_high=np.exp(intervals.loc[term,1])))
            means={}; gradients={}
            # Give every row the same group label and keep its observed covariates.
            # Reuse the fitted design so prediction uses the same factor coding.
            for g in GROUPS:
                counterfactual=subset.copy(); counterfactual['comorbidity_group']=g
                x=np.asarray(build_design_matrices([design_info],counterfactual)[0])
                eta=x@params
                mu=1/(1+np.exp(-eta)) if outcome=='icu_use' else np.exp(eta)
                # Average the response-scale predictions and derivatives across patients.
                # The derivative carries coefficient uncertainty through to the mean.
                gradient=((mu*(1-mu) if outcome=='icu_use' else mu)[:,None]*x).mean(axis=0)
                value=float(mu.mean()); se=float(np.sqrt(max(0,gradient@cov@gradient)))
                means[g]=value;gradients[g]=gradient
                standardized.append(dict(model=model_name,group=g,outcome=outcome,estimate=value,se=se,
                    ci_low=max(0,value-1.96*se),ci_high=min(1,value+1.96*se) if outcome=='icu_use' else value+1.96*se))
            for g in GROUPS[1:]:
                # Both means use the same fit, so the contrast uses their joint covariance.
                grad=gradients[g]-gradients['G00'];se=float(np.sqrt(max(0,grad@cov@grad)))
                delta=means[g]-means['G00']
                contrasts.append(dict(model=model_name,group=g,reference='G00',outcome=outcome,
                    estimate=delta,se=se,ci_low=delta-1.96*se,ci_high=delta+1.96*se))
    return pd.DataFrame(coefficients),pd.DataFrame(standardized),pd.DataFrame(contrasts),checks

def figures(primary,summary,effects,standardized):
    """Export the primary, adjusted, and age-stratified figures as PNG and PDF."""
    plt.rcParams.update({'font.size':10,'axes.spines.top':False,'axes.spines.right':False,'savefig.dpi':180})
    fig,axes=plt.subplots(1,2,figsize=(11,4.2))
    for g,c in zip(GROUPS,COLORS):
        v=np.sort(primary.loc[primary.comorbidity_group==g,'hospital_los_days'])
        axes[0].step(v,np.arange(1,len(v)+1)/len(v),where='post',label=f'{LABELS[g]} (n={len(v):,})',color=c)
    # The LOS display ends at day 60. The empirical distribution uses all stays.
    axes[0].set(xlabel='Hospital length of stay (days)',ylabel='Cumulative proportion',xlim=(0,60),ylim=(0,1))
    axes[0].legend(fontsize=8,loc='lower right');axes[0].set_title('LOS distribution (display limited to 60 days)')
    # CSVs hold ICU rates and interval bounds as fractions. Show them as percentages in plots.
    s=summary.set_index('group').loc[GROUPS];x=np.arange(4);rate=s.icu_rate.to_numpy()*100
    axes[1].bar(x,rate,color=COLORS,width=.65)
    axes[1].errorbar(x,rate,yerr=np.vstack([rate-s.icu_ci_low.to_numpy()*100,s.icu_ci_high.to_numpy()*100-rate]),fmt='none',color='#172636',capsize=4)
    for i,row in enumerate(s.itertuples()): axes[1].text(i,rate[i]+2,f'{row.icu_events:,}/{row.n:,}',ha='center',fontsize=8)
    axes[1].set(xticks=x,xticklabels=[LABELS[g] for g in GROUPS],ylabel='Any ICU use (%)',ylim=(0,min(100,max(rate)+12)))
    axes[1].set_title('ICU use with 95% Wilson intervals')
    fig.tight_layout();fig.savefig(OUT/'figures'/'primary_outcomes.png');fig.savefig(OUT/'figures'/'primary_outcomes.pdf');plt.close(fig)
    fig,axes=plt.subplots(1,2,figsize=(10,4))
    for ax,outcome,title,scale in zip(axes,['icu_use','hospital_los_days'],['Standardized ICU probability (%)','Standardized mean LOS (days)'],[100,1]):
        a=standardized[(standardized.outcome==outcome)&standardized.model.str.startswith('adjusted')].set_index('group').loc[GROUPS]
        val=a.estimate.to_numpy()*scale
        ax.errorbar(np.arange(4),val,yerr=np.vstack([val-a.ci_low.to_numpy()*scale,a.ci_high.to_numpy()*scale-val]),fmt='o',capsize=4,color='#304b68')
        ax.set(xticks=np.arange(4),xticklabels=[LABELS[g] for g in GROUPS],ylabel=title)
        ax.set_title('Age, gender and admission type adjusted')
    fig.tight_layout();fig.savefig(OUT/'figures'/'adjusted_outcomes.png');fig.savefig(OUT/'figures'/'adjusted_outcomes.pdf');plt.close(fig)
    fig,axes=plt.subplots(1,2,figsize=(11,4.6));bands=['18-44','45-64','65-79','80+','Age masked']
    for j,(g,c) in enumerate(zip(GROUPS,COLORS)):
        rates=[];low=[];high=[];medians=[]
        for band in bands:
            b=primary[(primary.comorbidity_group==g)&(primary.age_band==band)]
            rate=b.icu_use.mean();lo,hi=proportion_confint(int(b.icu_use.sum()),len(b),method='wilson')
            rates.append(rate*100);low.append((rate-lo)*100);high.append((hi-rate)*100);medians.append(b.hospital_los_days.median())
        # Offset the four groups slightly so the ICU intervals are easier to distinguish.
        x=np.arange(len(bands))+(j-1.5)*.08
        axes[0].errorbar(x,rates,yerr=[low,high],fmt='o-',capsize=2,color=c,label=LABELS[g],markersize=4)
        axes[1].plot(x,medians,'o-',color=c,label=LABELS[g],markersize=4)
    for ax in axes:ax.set(xticks=np.arange(len(bands)),xticklabels=bands,xlabel='Age proxy band; masked ages shown separately')
    axes[0].set(ylabel='Any ICU use (%)',title='Age strata: ICU use with 95% Wilson intervals')
    axes[1].set(ylabel='Median hospital LOS (days)',title='Age strata: median LOS (descriptive)')
    fig.legend(*axes[0].get_legend_handles_labels(),loc='lower center',ncol=4,frameon=False)
    fig.tight_layout(rect=(0,.09,1,1));fig.savefig(OUT/'figures'/'age_stratified_outcomes.png');fig.savefig(OUT/'figures'/'age_stratified_outcomes.pdf');plt.close(fig)

def main():
    """Validate the saved exports, select index cohorts, and write A0 results."""
    start=time.perf_counter();OUT.mkdir(exist_ok=True);(OUT/'figures').mkdir(exist_ok=True)
    inputs=[DATA/f'eligible_part{i}.csv' for i in (0,1)]
    # Both parity partitions are required to reconstruct all eligible admissions.
    parts=[pd.read_csv(p) for p in inputs]
    assert len(parts[0])==40249 and len(parts[1])==40341, 'Export row count mismatch'
    assert all((parts[i].subject_id%2==i).all() for i in (0,1)), 'Incorrect partition membership'
    all_hf=pd.concat(parts,ignore_index=True)
    assert len(all_hf)==80590 and not all_hf.hadm_id.duplicated().any(), 'Missing/duplicate admissions'
    assert all_hf.hadm_id.notna().all() and all_hf.subject_id.notna().all()
    assert all_hf.age_at_admission.ge(18).all() and all_hf.hf_flag.eq(1).all()
    # Use elapsed time in fractional days. Crossing midnight can still be less than a day.
    for col in ['admittime','dischtime','first_icu_intime']:
        all_hf[col]=pd.to_datetime(all_hf[col],errors='raise')
    difference=(all_hf.dischtime-all_hf.admittime).dt.total_seconds()/86400
    assert np.allclose(difference,all_hf.hospital_los_days,atol=1e-9)
    assert all_hf.hospital_los_days.ge(0).all()
    # Check that the exported summary flags agree with the ICU stay count and diagnosis flags.
    assert (all_hf.icu_use==all_hf.n_icu_stays.gt(0).astype(int)).all()
    expected='G'+all_hf.dm_flag.astype(str)+all_hf.ckd_flag.astype(str)
    assert expected.eq(all_hf.comorbidity_group).all()
    # Check the SQL ranks locally. Use the admission ID to break ties in admission time.
    # S01 starts a new ranking after restricting to admissions with principal-coded HF.
    all_hf=all_hf.sort_values(['subject_id','admittime','hadm_id'])
    expected_rank=all_hf.groupby('subject_id').cumcount()+1
    assert (expected_rank==all_hf.index_rank_any).all()
    principal=all_hf[all_hf.hf_principal_flag.eq(1)].copy()
    assert ((principal.groupby('subject_id').cumcount()+1)==principal.index_rank_within_hf_position).all()
    cohorts={'A0':all_hf[all_hf.index_rank_any.eq(1)].copy(),
        'S01':principal[principal.index_rank_within_hf_position.eq(1)].copy()}
    # S02 and S07 restrict the selected A0 rows and keep each original index.
    cohorts['S02']=cohorts['A0'][cohorts['A0'].hospital_expire_flag.eq(0)].copy()
    cohorts['S07']=cohorts['A0'][cohorts['A0'].age_obfuscated_flag.eq(0)].copy()
    assert not any(a.subject_id.duplicated().any() for a in cohorts.values())
    for v,a in cohorts.items(): a.to_csv(DATA/f'cohort_{v}.csv',index=False)
    summary=pd.concat([cohort_summary(a,v) for v,a in cohorts.items()],ignore_index=True)
    summary.to_csv(OUT/'group_outcomes_all_variants.csv',index=False)
    a=cohorts['A0'];primary=summary[summary.version.eq('A0')]
    # Retain group denominators and missing levels in the descriptive tables.
    table1=[]
    for g in GROUPS:
        b=a[a.comorbidity_group.eq(g)];nonmasked=b[b.age_obfuscated_flag.eq(0)]
        table1.extend([dict(group=g,variable='N',level='',n=len(b),percent=100),
            dict(group=g,variable='Age proxy median (nonmasked)',level='',n=nonmasked.age_at_admission.median(),percent=np.nan),
            dict(group=g,variable='Age masked',level='',n=int(b.age_obfuscated_flag.sum()),percent=100*b.age_obfuscated_flag.mean())])
        for col in ['gender','admission_type','hospital_expire_flag','anchor_year_group']:
            for level,n in b[col].value_counts(dropna=False).items():
                table1.append(dict(group=g,variable=col,level=str(level),n=n,percent=100*n/len(b)))
    pd.DataFrame(table1).rename(columns={'n':'value'}).to_csv(OUT/'table1_long.csv',index=False)
    boot_start=time.perf_counter();cis,effects=bootstrap(a)
    cis.to_csv(OUT/'primary_bootstrap_intervals.csv',index=False);effects.to_csv(OUT/'primary_unadjusted_effects.csv',index=False)
    bootstrap_seconds=time.perf_counter()-boot_start
    coef,std,contrasts,checks=fit_models(a)
    coef.to_csv(OUT/'model_coefficients.csv',index=False);std.to_csv(OUT/'standardized_outcomes.csv',index=False)
    contrasts.to_csv(OUT/'standardized_differences.csv',index=False);save_json(OUT/'model_diagnostics.json',checks)
    # Place masked ages in their own plotting and table stratum.
    a['age_band']=np.select([a.age_obfuscated_flag.eq(1),a.age_at_admission.lt(45),a.age_at_admission.lt(65),a.age_at_admission.lt(80)],
        ['Age masked','18-44','45-64','65-79'],default='80+')
    strata=[]
    # Stratify one variable at a time. Each denominator is one group within a single stratum.
    for dim in ['age_band','gender','admission_type']:
        for level,b in a.groupby(dim,dropna=False):
            s=cohort_summary(b,'A0');s.insert(0,'dimension',dim);s.insert(1,'level',level);strata.append(s)
    pd.concat(strata,ignore_index=True).to_csv(OUT/'stratified_outcomes.csv',index=False)
    figures(a,primary,effects,std)
    qc={'source_eligible_admissions':len(all_hf),'partition_rows':[len(x) for x in parts],
        'primary_patients':len(a),'principal_hf_patients':len(cohorts['S01']),'surviving_index_patients':len(cohorts['S02']),
        'duplicate_admissions':int(all_hf.hadm_id.duplicated().sum()),'duplicate_primary_patients':int(a.subject_id.duplicated().sum()),
        'zero_los_primary':int(a.hospital_los_days.eq(0).sum()),'negative_los_primary':int(a.hospital_los_days.lt(0).sum()),
        'icu_time_anomalies_primary':int(a.n_icu_time_anomalies.sum()),
        'covariate_missing_primary':a[['age_at_admission','gender','admission_type']].isna().sum().to_dict(),
        'all_local_invariants_passed':True}
    save_json(OUT/'local_qc.json',qc)
    # Record exact input checksums, package versions and inferential settings.
    manifest={'run_time_utc':dt.datetime.now(dt.timezone.utc).isoformat(),'seed':SEED,'bootstrap_replicates':REPS,
        'bootstrap_unit':'patient within exposure group; A0 one row per patient',
        'intervals':'Pointwise 95% percentile bootstrap; ICU proportions Wilson; standardized estimates delta method conditional on empirical covariates',
        'multiplicity':'No confirmatory p-values; intervals are not multiplicity-adjusted',
        'definition':'Explicit HF 428/I50; DM 249/250/E08/E09/E10/E11/E13; CKD 585/N18',
        'analyses_executed':['E04','E05','E06','E07','R01','S01','S02','S07'],
        'bootstrap_seconds':bootstrap_seconds,'elapsed_seconds':time.perf_counter()-start,
        'versions':{p:metadata.version(p) for p in ['numpy','pandas','scipy','statsmodels','matplotlib','seaborn','patsy']},
        'inputs':[{'file':str(p.relative_to(ROOT)),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in inputs],
        'limitations':['Discharge-coded conditions, not prospective predictors','Observational associations, residual confounding',
            'Neither group means no selected diagnosis recorded','No independent clinician adjudication',
            'Masked ages are not exact ages','LOS ECDF display truncated at 60 days; all records retained in statistics']}
    save_json(OUT/'run_manifest.json',manifest)
    print(json.dumps(qc,indent=2));print(primary[['group','n','los_median','los_mean','icu_events','icu_rate']].to_string(index=False))
    print('Analysis seconds:',round(manifest['elapsed_seconds'],2))

if __name__=='__main__':main()
