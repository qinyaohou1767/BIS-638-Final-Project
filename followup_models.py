"""Estimate adjusted associations in the principal-HF sensitivity cohort.

Read the S01 index cohort from data_private/ and reuse the audited models and
standardization helpers. Write G11 versus G00 contrasts for ICU use and LOS to
audit/principal_HF_adjusted.csv.
"""
import json
import numpy as np
import pandas as pd
from audit_experiments import ROOT,DATA,OUT,prepare,fit,margins,contrast

def main():
    """Fit the two post-hoc models and standardize them within S01."""
    data=prepare(pd.read_csv(DATA/'cohort_S01.csv'))
    assert not data.subject_id.duplicated().any()
    rows=[]
    for outcome in ['icu_use','hospital_los_days']:
        model,x,formula=fit(data,outcome)
        # Average predictions over the observed mix of S01 patients for each exposure group.
        means,grads,_=margins(data,outcome,model,x.design_info)
        # Both groups use the same fit, so compute the G11 minus G00 interval from the
        # difference of the gradients and the shared coefficient covariance.
        rows.append(dict(version='N01_S01_adjusted',outcome=outcome,n=len(data),formula=formula,
            converged=bool(model.converged),design_rank=int(np.linalg.matrix_rank(x)),design_columns=x.shape[1],
            interpretation='post-hoc conditional on principal-HF eligibility; not causal',
            **contrast(means,grads,np.asarray(model.cov_params()),{'G11':1,'G00':-1})))
    result=pd.DataFrame(rows)
    result.to_csv(OUT/'principal_HF_adjusted.csv',index=False)
    print(result.drop(columns=['formula','interpretation']).to_string(index=False))

if __name__=='__main__':main()
