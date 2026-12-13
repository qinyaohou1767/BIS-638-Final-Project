"""Rerun the numerical stages and compare saved outputs byte for byte.

Use a private project copy with the authorized inputs and all target outputs.
The script overwrites generated artifacts and writes its before-and-after
comparison to results/reproducibility_check.json.
"""
from pathlib import Path
import hashlib
import json
import os
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parent
OUT=ROOT/'results'
# Track the numerical files and selected PNGs used in the strict comparison.
GENERATED=[
 'group_outcomes_all_variants.csv','table1_long.csv','primary_bootstrap_intervals.csv',
 'primary_unadjusted_effects.csv','model_coefficients.csv','standardized_outcomes.csv',
 'standardized_differences.csv','model_diagnostics.json','stratified_outcomes.csv','local_qc.json',
 'S04_reclassification.csv','S05_reclassification.csv','S06_icu_definition_agreement.csv',
 'S08_patient_cluster_bootstrap_effects.csv','sensitivity_manifest.json','cross_validation.json',
 'figures/primary_outcomes.png','figures/adjusted_outcomes.png','figures/age_stratified_outcomes.png']
AUDIT_GENERATED=['sensitivity_contrasts_95ci.csv','DM_CKD_interaction.csv',
 'model_supplements.csv','icu_apparent_calibration.csv','S09_group_outcomes.csv',
 'S09_contrasts.csv','principal_HF_adjusted.csv','figures/sensitivity_forest.png']

def digest(name):
    """Return the SHA-256 digest of a file relative to results/."""
    return hashlib.sha256((OUT/name).read_bytes()).hexdigest()

def main():
    """Hash the saved artifacts, rerun the stages, and flag any changed bytes."""
    names=[*['results/'+x for x in GENERATED],*['audit/'+x for x in AUDIT_GENERATED]]
    sha=lambda name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest()
    # Capture the existing snapshot before any stage can replace an output.
    before={x:sha(x) for x in names};start=time.perf_counter()
    env=os.environ.copy()
    # Match the runner's hash seed and default plot cache location.
    env.setdefault('MPLCONFIGDIR',str(Path(env.get('TMPDIR','/tmp'))/'cbb6380-mpl'))
    env['PYTHONHASHSEED']='0'
    logs=[]
    # Use a fresh interpreter per stage and keep the order from run_audit.sh.
    for script in ['analyze.py','analyze_sensitivity.py','verify_results.py','audit_experiments.py','followup_models.py','build_audit_figures.py']:
        run=subprocess.run([sys.executable,str(ROOT/script)],env=env,text=True,capture_output=True,check=True)
        logs.append({'script':script,'stdout':run.stdout,'stderr':run.stderr})
    after={x:sha(x) for x in names}
    # Exact comparison flags any change in formatting or floating-point bytes.
    different=[x for x in names if before[x]!=after[x]]
    record={'fresh_process_rerun':True,'files_compared':len(names),'byte_identical':not different,
        'different_files':different,'sha256':after,'elapsed_seconds':time.perf_counter()-start,
        'scope':'Deterministic local analyses/figures; remote source queries and input CSVs were not re-executed',
        'logs':logs}
    # Write the report before exiting on a mismatch so there is a record to inspect.
    (OUT/'reproducibility_check.json').write_text(json.dumps(record,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({k:v for k,v in record.items() if k not in ['logs','sha256']},indent=2))
    if different:raise SystemExit('Non-identical artifacts: '+', '.join(different))

if __name__=='__main__':main()
