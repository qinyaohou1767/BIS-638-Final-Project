# Comorbidity and Hospital Outcomes in Heart Failure

CBB 6380 final project, group **Machine Not Learning**.

## Question

Among adults hospitalized with heart failure (HF), are diabetes (DM) and
chronic kidney disease (CKD) associated with longer hospital stays or more
ICU use?

## Data

We used the full MIMIC-IV v3.1 database (546,028 admissions) through
BigQuery. We took each adult patient's first admission with an HF diagnosis
code, which gave 31,364 patients from 80,590 HF admissions. Patients were
split into four groups by recorded diagnosis codes:

| Group | Meaning |
| --- | --- |
| G00 | Neither DM nor CKD (reference) |
| G10 | DM only |
| G01 | CKD only |
| G11 | Both DM and CKD |

ICD codes: HF `428`, `I50`; DM `249`, `250`, `E08`–`E13` (excluding `E12`);
CKD `585`, `N18`.

## Methods

- **SQL (BigQuery):** built the cohort from the `patients`, `admissions`,
  `diagnoses_icd`, `icustays`, and `d_icd_diagnoses` tables.
- **Python (pandas, statsmodels, matplotlib):** compared the groups.
  - Length of stay (LOS): Gamma regression with a log link.
  - ICU use: logistic regression.
  - Adjusted for age, gender, and admission type, then reported the average
    predicted LOS and ICU probability for each group.
  - 95% confidence intervals from bootstrap (1,000 resamples) or robust
    standard errors.
- **Sensitivity analyses:** repeated the comparison with different
  definitions, for example requiring HF as the main diagnosis, excluding
  in-hospital deaths, or using a broader CKD definition.

## Key findings

Compared with patients who had neither DM nor CKD, after adjustment:

- Patients with CKD only and those with both DM and CKD stayed about 0.6 days
  longer (+0.59 and +0.63 days). Patients with DM only stayed 0.35 days
  shorter.
- All three comorbidity groups had lower ICU use: 2.7 (DM only), 2.6 (CKD
  only), and 4.8 (DM and CKD) percentage points lower than the reference
  group's 39.9%.
- The longer stay for the DM + CKD group held in every sensitivity analysis.
  The lower ICU use did not hold when HF had to be the main diagnosis (see
  [Sensitivity analyses](#sensitivity-analyses)).

![Adjusted hospital outcomes](results/figures/adjusted_outcomes.png)

## Sensitivity analyses

We checked whether the results changed when we used different study
definitions. Each row of the figure compares patients with both DM and CKD
with patients who had neither condition recorded. These are unadjusted
differences. A0 is the main analysis; the other rows change the diagnosis
codes, eligibility, or ICU definition.

| Analysis | What changed |
| --- | --- |
| S01 Principal HF | HF had to be the main (first-listed) diagnosis |
| S02 Survived discharge | Excluded patients who died in hospital |
| S03 Expanded HF | Used a broader set of HF codes |
| S04 Expanded CKD | Used a broader set of CKD codes |
| S05 Type 2 / unspecified DM | Counted only type 2 or unspecified diabetes |
| S06 Transfers ICU | Defined ICU use from the `transfers` table instead of `icustays` |
| S07 Exclude masked ages | Removed patients whose age is capped in MIMIC-IV |
| S08 All admissions | Used every HF admission, not just the first |
| S09 Exclude observation labels | Removed observation-type admissions (added after the main analysis) |

![Sensitivity analyses](audit/figures/sensitivity_forest.png)

- **Length of stay (left):** The difference stayed positive in every version,
  at about one extra day (0.8 to 1.0 days). Every confidence interval was
  above zero.
- **ICU use (right):** The result was more sensitive to the cohort
  definition. When HF had to be the principal diagnosis (S01), ICU use was
  only 0.3 percentage points lower, compared with 3.3 points lower in the main
  analysis, and the confidence interval included zero.

So the LOS difference was consistent across the checks, while the ICU
comparison depended more on how we defined the cohort. Full results are in
[audit/sensitivity_contrasts_95ci.csv](audit/sensitivity_contrasts_95ci.csv).

## Limitations

- This is an observational study, so the results show associations, not
  causes.
- Diagnoses come from billing codes recorded at discharge, which can miss or
  misclassify conditions.
- We did not adjust for disease severity or medications.
- MIMIC-IV comes from a single hospital system, so results may not apply
  elsewhere.

## Repository layout

| Path | Contents |
| --- | --- |
| `sql/` | BigQuery SQL for building the cohort (commented copies in `sql/annotated/`) |
| `analyze.py` | Main analysis: cohort, summaries, models, and figures |
| `analyze_sensitivity.py`, `followup_models.py` | Sensitivity analyses |
| `verify_results.py`, `audit_experiments.py`, `validate_synthetic.py`, `reproduce_local.py` | Checks that the results are correct and reproducible |
| `build_audit_figures.py` | Cohort flowchart, database diagram, and sensitivity forest plot |
| `results/` | Result tables and main figures |
| `audit/` | Sensitivity results and supporting figures |

## How to run

The patient-level data are not included because MIMIC-IV requires
credentialed access. With access, save the outputs of
`sql/04_eligible_admissions_part0.sql`, `part1`, `sql/08_expanded_part0.sql`,
and `part1` in `data_private/` as `eligible_part0.csv`, `eligible_part1.csv`,
`expanded_part0.csv`, and `expanded_part1.csv`. Save the output of
`sql/05_olap.sql` as `results/olap_cube.csv`. It is not included here because
some cells contain very few patients. Then run:

```sh
python3.12 -m venv .venv-local
.venv-local/bin/python -m pip install -r requirements.txt
sh run_audit.sh
```

## Team contributions

- **Entire group:** Agreed on the study population and reviewed the ICD-9 and
  ICD-10 codes for heart failure, diabetes, and chronic kidney disease.
  Included adults with heart failure in any diagnosis position and calculated
  age at admission from the MIMIC-IV anchor fields.
- **Ziwen (Phoebe) Pan:** Wrote the BigQuery SQL to extract records from
  `patients`, `admissions`, `diagnoses_icd`, `d_icd_diagnoses`, and
  `icustays`, matching diagnoses to the dictionary by both code and ICD
  version.
- **Qinyao (Michael) Hou:** Created the database diagram and built the data
  mart with one row per admission. Summarized diagnosis and ICU records before
  joining, then checked for duplicate admissions, missing values, and
  inconsistent dates.
- **Yitian Dai:** Compared hospital length of stay and the percentage of
  admissions with an ICU stay across the four groups, and summarized age,
  recorded gender, and admission type to help interpret the differences.
- **Xintong Chen:** Used pandas and plotting libraries in Python to create the
  summary table and plots of length of stay and ICU use in each group.
- **Entire group:** Prepared the final report and presentation, including the
  cohort flowchart, database diagram, results, and limitations, and organized
  the SQL and Python scripts so the analysis can be repeated.
