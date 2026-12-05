"""E formal figures with A's common palette and accessible marker shapes."""
import numpy as np

from eval.paper_style import apply_paper_style,save_figure,GROUP_COLORS,GROUP_MARKERS,TEXT,AXIS


def render(out,result,curves,main):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D
    apply_paper_style()
    comparisons=result['primary']['comparisons']
    names=['P1a: M4 - M2 (wide)','P1b: tight gap - wide gap','P2: M5 - M4 (mid)',
           'P3: M4 - M3 (mid)','P4: M4-V - M4 (mid)','P5: M4-V - M4-SC (mid)']
    fig=plt.figure(figsize=(13.6,5.1),layout='constrained')
    grid=fig.add_gridspec(2,2,width_ratios=[5,1.45],height_ratios=[1,.16])
    ax=fig.add_subplot(grid[0,0]);values_ax=fig.add_subplot(grid[0,1]);caption=fig.add_subplot(grid[1,:]);caption.axis('off')
    for i,r in enumerate(comparisons):
        value=100*r['difference'];lo,hi=[100*x for x in r['ci95_unadjusted']]
        group=r.get('treatment',['M4'])[0];color=GROUP_COLORS[group]
        significant=r['significant_holm_05']
        ax.errorbar(value,i,xerr=[[value-lo],[hi-value]],fmt='o' if significant else 's',capsize=4,
            color=color,markerfacecolor=color if significant else '#FFFFFF',markeredgecolor=color,markersize=6,lw=1.5)
        values_ax.text(.0,i,f"{value:+.2f} pp",va='center',fontsize=9.2)
        values_ax.text(.55,i,f"{r['p_holm']:.4g}",va='center',fontsize=9.2)
    ax.axvline(0,color=AXIS,ls='--',lw=1)
    ax.set(yticks=range(6),yticklabels=names,xlim=(-23,18),ylim=(5.6,-.6),xlabel='SR@30 difference (percentage points)')
    ax.tick_params(axis='y',labelsize=9.2)
    ax.set_title('Repeat 0; 274 paired tasks (140 seen + 134 unseen)',pad=10)
    values_ax.set(xlim=(0,1),ylim=(5.6,-.6));values_ax.axis('off')
    values_ax.text(0,1.02,'Difference',transform=values_ax.transAxes,fontweight='bold',fontsize=9.5)
    values_ax.text(.55,1.02,'Holm p',transform=values_ax.transAxes,fontweight='bold',fontsize=9.5)
    fig.suptitle('Primary comparisons on SR@30',fontsize=12.4,fontweight='bold')
    caption.text(0,.7,'Unadjusted 95% split x task-type stratified paired bootstrap intervals; 10,000 resamples.\nFilled circles: six-test Holm p <= .05; open squares: not significant. Treatment minus baseline.',fontsize=8.6,linespacing=1.2,va='top')
    save_figure(fig,out,'primary_SR30');plt.close(fig)

    fig=plt.figure(figsize=(13.6,5.6),layout='constrained')
    grid=fig.add_gridspec(3,2,height_ratios=[1,.11,.15])
    axes=[fig.add_subplot(grid[0,i]) for i in range(2)]
    legend_ax=fig.add_subplot(grid[1,:]);legend_ax.axis('off')
    caption=fig.add_subplot(grid[2,:]);caption.axis('off')
    for ax,endpoint in zip(axes,(30,100)):
        for r in main:
            group=r['group'];x=r['mean_cost_nominal'];y=r[f'SR{endpoint}']
            lo,hi=r[f'SR{endpoint}_wilson95'];xl,xh=r['mean_cost_nominal_ci95']
            ax.errorbar(x,100*y,xerr=[[x-xl],[xh-x]],yerr=[[100*(y-lo)],[100*(hi-y)]],
                fmt=GROUP_MARKERS[group],capsize=3,color=GROUP_COLORS[group],markersize=7,lw=1.25)
        ax.set(xlabel='Nominal usage cost per episode (CNY)',ylabel=f'SR@{endpoint} (%)',ylim=(50,100))
        ax.set_title(f'SR@{endpoint}; mid budget; repeat 0; n=274',pad=9)
    handles=[Line2D([],[],marker=GROUP_MARKERS[r['group']],color=GROUP_COLORS[r['group']],linestyle='none',
        markersize=7,label=r['group']) for r in main]
    legend_ax.legend(handles=handles,loc='center',ncol=8)
    fig.suptitle('Success and nominal inference cost',fontsize=12.4,fontweight='bold')
    caption.text(0,.85,'Vertical intervals: 95% Wilson success-rate CI. Horizontal intervals: 95% stratified task-bootstrap mean-cost CI.\nDescriptive marginal intervals; cash savings from local response caching are not used as nominal compute savings.',fontsize=8.6,linespacing=1.2,va='top')
    save_figure(fig,out,'cost_success');plt.close(fig)

    fig=plt.figure(figsize=(13.6,5.1),layout='constrained')
    grid=fig.add_gridspec(2,2,height_ratios=[1,.17])
    axes=[fig.add_subplot(grid[0,i]) for i in range(2)]
    caption=fig.add_subplot(grid[1,:]);caption.axis('off')
    for ax,base in zip(axes,('M2','M3')):
        for endpoint,color,marker,ls in ((30,'#0F766E','o','-'),(100,'#64748B','s','--')):
            chosen=[r for r in curves if r['baseline']==base and r['endpoint']==endpoint]
            values=np.array([r['difference'] for r in chosen])*100
            ci=np.array([r['ci95_unadjusted'] for r in chosen])*100
            ax.errorbar(range(3),values,yerr=np.array([values-ci[:,0],ci[:,1]-values]),marker=marker,ls=ls,
                capsize=4,label=f'SR@{endpoint}',color=color,lw=1.5,markersize=6)
        ax.axhline(0,color=AXIS,ls='--',lw=1)
        ax.set(xticks=range(3),xticklabels=['Wide','Mid (1700 tokens)','Tight (376 tokens)'],ylabel='M4 minus baseline (percentage points)')
        ax.set_title(f'M4 - {base}; '+('274 pooled tasks' if base=='M2' else '134 unseen tasks'),pad=9)
        ax.legend()
    fig.suptitle('Budget sensitivity by success endpoint',fontsize=12.4,fontweight='bold')
    caption.text(0,.7,'Repeat 0; full paired task sets in the prespecified scope. Error bars: unadjusted 95% split x task-type stratified paired bootstrap intervals.\nNominal budget tiers on x-axis; token medians and truncation counts are supplied in context_by_condition_repeat.csv.',fontsize=8.6,linespacing=1.2,va='top')
    save_figure(fig,out,'budget_effects');plt.close(fig)
