"""Export a diagnostic comparison; projected area is not damage probability."""
import json
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
report=json.loads((ROOT/'output/schlieffen-first-surface-angles.json').read_text())
angles=[20,30,35,55,90];positions=np.arange(len(angles))
samples={r['bearing_from_bow_degrees']:r for r in report['cases'] if r['descent_degrees']==3}
arcs={r['bow_to_enemy_degrees']:r for r in report['firing_arc_reference_rows']}
fig,axes=plt.subplots(1,2,figsize=(12,5.7),gridspec_kw={'width_ratios':[1,1.35]})
fig.suptitle('Schlieffen: firing access and first-plate geometry',fontsize=16,y=.97)
left,right=axes
left.plot(positions,[arcs[a]['main_barrels']/8*100 for a in angles],'o-',label='Main barrels in horizontal sector',color='#2b6cb0')
left.plot(positions,[arcs[a]['secondary_nominal_output_fraction']*100 for a in angles],'s-',label='Nominal secondary access',color='#805ad5')
left.set_ylim(0,105);left.set_ylabel('Percent of nominal maximum')
left.set_title('Own weapon sectors (not effective damage)',fontsize=11)
bottom=np.zeros(len(angles))
for category,label,color in [('angle_auto_ricochet','Angle meets auto-ricochet threshold','#319795'),
                             ('angle_possible_ricochet','Intermediate ricochet angle','#ecc94b'),
                             ('no_angle_ricochet','Angle does not cause ricochet','#ed8936'),
                             ('overmatch_bypasses_ricochet','Caliber bypasses ricochet check','#c53030')]:
    values=np.array([samples[a]['flat_normal_classification_counts']['406'].get(category,0)*samples[a]['projected_cell_area_model_units_squared'] for a in angles])
    right.bar(positions,values,bottom=bottom,color=color,label=label,width=.65);bottom+=values
right.set_ylabel('Sampled projected area (raw model units squared)')
right.set_title('Incoming 406 mm AP; assumed 3-degree descent',fontsize=11)
for ax in axes:
    ax.set_xticks(positions,[str(a)+'°' for a in angles]);ax.set_xlabel('Enemy bearing from bow (90° = broadside)')
    ax.spines[['top','right']].set_visible(False);ax.grid(axis='y',alpha=.18);ax.set_axisbelow(True)
    ax.legend(loc='upper left',bbox_to_anchor=(0,-.19),fontsize=8,frameon=False)
fig.text(.04,.025,'Offline hull-only geometry. Uniform sampling is NOT a hit/damage probability. Waterline, turret occlusion and normal semantics need validation.',fontsize=8,color='#444444')
fig.subplots_adjust(left=.075,right=.98,top=.84,bottom=.32,wspace=.3)
fig.savefig(ROOT/'output/schlieffen-armor-angle-comparison.png',dpi=160)
print(ROOT/'output/schlieffen-armor-angle-comparison.png')
