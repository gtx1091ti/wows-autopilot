"""Plot independent recorded-proposal clearance audits; never controls the game."""
import argparse,json
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('audits',type=Path,nargs='+');ap.add_argument('--output',type=Path,required=True)
    args=ap.parse_args();fig,axes=plt.subplots(len(args.audits),1,figsize=(12,3.5*len(args.audits)),squeeze=False)
    for ax,path in zip(axes[:,0],args.audits):
        report=json.loads(path.read_text(encoding='utf8'));rows=report['audits']
        x=[r['elapsed'] for r in rows]
        ax.plot(x,[r['nominal_minimum_m'] for r in rows],label='Nominal forecast hull',alpha=.7)
        ax.plot(x,[r['expanded_minimum_m'] for r in rows],label='Forecast hull + empirical error bound',color='#12966f')
        bad=[r for r in rows if not r['inside_empirical_envelope']]
        ax.scatter([r['elapsed'] for r in bad],[r['expanded_minimum_m'] for r in bad],color='#cf4141',s=16,zorder=4,label='Rejected by envelope audit')
        ax.axhline(0,color='#cf4141',linestyle='--');ax.set_yscale('symlog',linthresh=50)
        ax.set_ylabel('Remaining raster clearance (m)');ax.set_xlabel('Elapsed battle time (s)')
        ax.set_title(f"{Path(report['source']).stem}: {len(rows)-len(bad)}/{len(rows)} recorded proposals inside empirical envelope")
        ax.grid(alpha=.2);ax.legend(fontsize=8,loc='upper right')
    fig.suptitle('Prediction envelopes, not exact collision-mesh certification',fontsize=13)
    fig.tight_layout();fig.savefig(args.output,dpi=150)
    print(args.output)


if __name__=='__main__':main()
