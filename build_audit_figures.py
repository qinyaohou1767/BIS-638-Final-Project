"""Render the cohort flowchart, database diagram, and sensitivity forest plot.

Use the saved cohort flow and bootstrap CSVs under results/ and audit/.
Write each figure as a vector PDF and a PNG under audit/figures/.
"""
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib
# Render to files even when the script runs without a display.
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from reportlab.graphics.shapes import Drawing,Rect,String,Line,Polygon
from reportlab.graphics import renderPDF
from reportlab.lib import colors
import pypdfium2 as pdfium

ROOT=Path(__file__).resolve().parent;OUT=ROOT/'audit'/'figures';OUT.mkdir(parents=True,exist_ok=True)
BLUE=colors.HexColor('#234f70');PALE=colors.HexColor('#edf3f7');GREY=colors.HexColor('#627588')

def box(d,x,y,w,h,title,lines):
    """Draw a labelled box in ReportLab page coordinates, measured in points."""
    d.add(Rect(x,y,w,h,rx=5,fillColor=PALE,strokeColor=BLUE,strokeWidth=1))
    d.add(String(x+9,y+h-17,title,fontName='Helvetica-Bold',fontSize=10,fillColor=BLUE))
    for i,line in enumerate(lines):d.add(String(x+9,y+h-33-i*12,line,fontName='Helvetica',fontSize=8.2,fillColor=colors.black))

def arrow(d,x1,y1,x2,y2,label=None,lx=None,ly=None):
    """Connect two points and place any label at the midpoint or supplied location."""
    d.add(Line(x1,y1,x2,y2,strokeColor=GREY,strokeWidth=1))
    # Rotate the arrowhead from the direction of the line so diagonal
    # and vertical arrows use the same shape.
    theta=np.arctan2(y2-y1,x2-x1);c=np.cos(theta);s=np.sin(theta)
    points=[x2,y2,x2-6*c+3*s,y2-6*s-3*c,x2-6*c-3*s,y2-6*s+3*c]
    d.add(Polygon(points,fillColor=GREY,strokeColor=GREY))
    if label:d.add(String(lx if lx is not None else (x1+x2)/2,ly if ly is not None else (y1+y2)/2,label,fontName='Helvetica',fontSize=8,fillColor=BLUE))

def diagrams():
    """Draw the cohort flow and the source grains used to build the index mart."""
    f=pd.read_csv(ROOT/'results'/'cohort_flow.csv').set_index('stage')
    # The fixed labels reproduce the audited flow counts for this extract.
    d=Drawing(700,390)
    box(d,160,322,375,55,'Full MIMIC-IV v3.1 admissions',[
        f'{int(f.loc["01_linked_admissions","n_admissions"]):,} admissions | 223,452 patients'])
    box(d,160,241,375,55,'Valid admission / discharge timestamps',['545,853 admissions | 223,382 patients'])
    arrow(d,348,322,348,296);arrow(d,535,350,560,350)
    d.add(String(565,352,'Excluded: 175',fontSize=8.5,fontName='Helvetica-Bold',fillColor=BLUE))
    d.add(String(565,338,'Missing / reversed dates',fontSize=8,fontName='Helvetica'))
    box(d,160,160,375,55,'Adult age proxy (>=18 years)',['545,853 admissions | no additional exclusions'])
    arrow(d,348,241,348,215)
    box(d,160,79,375,55,'HF at any diagnosis position (428* / I50*)',['80,590 admissions | 31,364 patients'])
    arrow(d,348,160,348,134)
    box(d,160,0,375,55,'First eligible admission per patient',['31,364 admissions | four DM / CKD groups'])
    arrow(d,348,79,348,55);arrow(d,535,106,560,106)
    d.add(String(565,108,'Not HF: 465,263',fontSize=8.5,fontName='Helvetica-Bold',fillColor=BLUE))
    d.add(String(9,27,'49,226 repeat eligible',fontName='Helvetica',fontSize=8.5))
    d.add(String(9,14,'admissions not selected',fontName='Helvetica',fontSize=8.5))
    arrow(d,160,27,145,27)
    renderPDF.drawToFile(d,str(OUT/'cohort_flowchart.pdf'))
    # Show how admission-level diagnosis flags and ICU counts reduce
    # one-to-many source links before the join to the index mart.
    e=Drawing(740,430)
    box(e,15,315,185,95,'patients (1 row / patient)',['PK: subject_id','anchor_age, anchor_year','gender, anchor_year_group'])
    box(e,258,315,185,95,'admissions (1 row / visit)',['PK: hadm_id; FK: subject_id','admittime, dischtime','admission_type, expire flag'])
    arrow(e,200,362,258,362,'1 : many',209,372)
    box(e,15,155,185,105,'d_icd_diagnoses',['PK: icd_code + icd_version','long_title','Used for value-set audit'])
    box(e,258,155,185,105,'diagnoses_icd (many)',['Composite PK: hadm_id +','seq_num + icd_code + version','FK: subject_id, hadm_id'])
    arrow(e,200,209,258,209,'1 : many',209,222)
    arrow(e,350,315,350,260,'1 : many',359,285)
    box(e,495,315,190,95,'icustays (many)',['PK: stay_id','FK: subject_id + hadm_id','Record presence defines A0 ICU'])
    arrow(e,443,363,495,363,'1 : many',449,375)
    box(e,495,155,190,105,'transfers (many)',['PK: transfer_id','FK: subject_id + hadm_id','careunit labels define S06'])
    e.add(Line(443,327,470,290,strokeColor=GREY,strokeWidth=1))
    e.add(Line(470,290,470,225,strokeColor=GREY,strokeWidth=1))
    arrow(e,470,225,495,225,'1 : many',447,279)
    box(e,258,5,320,97,'hf_index_mart (selected admissions)',['PK: subject_id; UNIQUE: hadm_id','1 patient = 1 index admission','DM / CKD flags, hospital LOS, ICU record flag','Aggregate diagnoses and ICU BEFORE joining'])
    arrow(e,350,155,350,102,'MAX flags',359,127)
    e.add(Line(685,362,716,362,strokeColor=GREY,strokeWidth=1))
    e.add(Line(716,362,716,55,strokeColor=GREY,strokeWidth=1))
    arrow(e,716,55,578,55,'ICU count',627,66)
    e.add(String(18,50,'Arrows show source linkage.',fontName='Helvetica',fontSize=8))
    e.add(String(18,36,'Patients / admissions each contribute',fontName='Helvetica',fontSize=8))
    e.add(String(18,22,'0 or 1 rows to the selected mart.',fontName='Helvetica',fontSize=8))
    renderPDF.drawToFile(e,str(OUT/'database_diagram.pdf'))

def sensitivity_plot():
    """Plot unadjusted G11 versus G00 contrasts with pointwise 95% intervals."""
    primary=pd.read_csv(ROOT/'results'/'primary_unadjusted_effects.csv');primary.insert(0,'version','A0')
    old=pd.read_csv(ROOT/'audit'/'sensitivity_contrasts_95ci.csv')
    # S08 retains multiple admissions and uses patient-cluster bootstrap
    # intervals. The other plotted cohorts use one admission per patient.
    cluster=pd.read_csv(ROOT/'results'/'S08_patient_cluster_bootstrap_effects.csv')
    extra=pd.read_csv(ROOT/'audit'/'S09_contrasts.csv');extra['version']='S09'
    all_effects=pd.concat([primary,old,cluster,extra],ignore_index=True)
    # Keep the cohort rows in the same order on both outcome panels.
    versions=['A0',*[f'S{i:02}' for i in range(1,10)]]
    labels=['A0 Main','S01 Principal HF','S02 Survived discharge','S03 Expanded HF',
        'S04 Expanded CKD','S05 T2 / unspecified DM','S06 Transfers ICU','S07 Exclude masked ages',
        'S08 All admissions (cluster CI)','S09 Exclude observation labels']
    fig,axes=plt.subplots(1,2,figsize=(11,5.4),sharey=True)
    # Keep LOS in days and convert ICU risk differences to percentage points.
    for ax,metric,scale,title in zip(axes,['los_mean_difference_days','icu_risk_difference'],[1,100],['Mean LOS difference (days)','ICU proportion difference (percentage points)']):
        a=all_effects[(all_effects.group=='G11')&(all_effects.metric==metric)].set_index('version').loc[versions]
        val=a.estimate.to_numpy()*scale;lo=a.ci_low.to_numpy()*scale;hi=a.ci_high.to_numpy()*scale
        y=np.arange(len(versions));ax.axvline(0,color='#9aa9b7',lw=1)
        # Matplotlib takes distances from the estimate, so pass each side
        # of the bootstrap interval separately.
        ax.errorbar(val,y,xerr=[val-lo,hi-val],fmt='o',capsize=3,color='#234f70',markersize=5)
        ax.set(xlabel=title,yticks=y,yticklabels=labels,title='DM + CKD vs neither recorded')
        ax.grid(axis='x',alpha=.15);ax.spines[['top','right']].set_visible(False)
    axes[0].invert_yaxis();fig.suptitle('Unadjusted associations: pointwise 95% bootstrap intervals',fontsize=12)
    fig.tight_layout();fig.savefig(OUT/'sensitivity_forest.png',dpi=180);fig.savefig(OUT/'sensitivity_forest.pdf');plt.close(fig)

if __name__=='__main__':
    diagrams();sensitivity_plot()
    # Rasterize the vector diagrams so each PNG uses the same layout as its PDF.
    for name in ['cohort_flowchart','database_diagram']:
        with pdfium.PdfDocument(str(OUT/f'{name}.pdf')) as pdf:
            pdf[0].render(scale=2).to_pil().save(OUT/f'{name}.png')
    print(OUT)
