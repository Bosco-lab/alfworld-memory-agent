"""E plot implementation of A's 2026-12-05 paper visual specification."""
GROUP_COLORS = {'M1':'#64748B','M2':'#3B82F6','M3':'#6366F1','M4':'#2DD4BF',
                'M5':'#0F766E','M4-V':'#F59E0B','M5-V':'#B45309','M4-SC':'#E11D48'}
GROUP_MARKERS = dict(zip(GROUP_COLORS, ('o','s','^','D','P','v','X','*')))
TEXT='#0F172A'; AXIS='#475569'; GRID='#E2E8F0'


def apply_paper_style():
    import matplotlib.pyplot as plt
    plt.rcParams.update({'font.family':'DejaVu Sans','font.size':9.2,
        'axes.titlesize':10.6,'axes.titleweight':'bold','axes.labelsize':9.5,
        'axes.labelweight':'bold','axes.edgecolor':AXIS,'axes.linewidth':1.,
        'axes.facecolor':'#FFFFFF','axes.spines.top':False,'axes.spines.right':False,
        'axes.axisbelow':True,'axes.grid':True,'axes.grid.axis':'y',
        'grid.color':GRID,'grid.linestyle':'--','grid.linewidth':.8,
        'xtick.color':TEXT,'ytick.color':TEXT,'xtick.labelsize':8.6,'ytick.labelsize':8.6,
        'text.color':TEXT,'legend.frameon':True,'legend.facecolor':'#FFFFFF',
        'legend.edgecolor':'#CBD5E1','legend.fontsize':9.,'figure.facecolor':'#FFFFFF',
        'savefig.facecolor':'#FFFFFF','savefig.dpi':300,'svg.fonttype':'none',
        'axes.unicode_minus':False})


def save_figure(fig,out,stem):
    """300dpi raster, editable vector, and PDF; same source figure."""
    for suffix in ('png','svg','pdf'):
        fig.savefig(out/f'{stem}.{suffix}',dpi=300,bbox_inches='tight',facecolor='#FFFFFF',edgecolor='none')
