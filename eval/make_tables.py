"""Generate descriptive CSV/LaTeX tables and plots from validated summary logs."""
from __future__ import annotations

import argparse
import csv
import hashlib
from collections import defaultdict
from pathlib import Path

from .cli import aggregate, dump, read_jsonl, validate
from .gate_subset import task_type


def latex_escape(value):
    replacements={"\\":r"\textbackslash{}","&":r"\&","%":r"\%","$":r"\$","#":r"\#",
                  "_":r"\_","{":r"\{","}":r"\}","~":r"\textasciitilde{}","^":r"\textasciicircum{}"}
    return "".join(replacements.get(c,c) for c in str(value))


def typed_tables(rows):
    buckets=defaultdict(list)
    for row in rows:
        kind=row.get("task_type")
        if not kind:
            try:
                kind=task_type(row["task_id"])
            except ValueError:
                kind="unknown"
        buckets[kind].append(row)
    output=[]
    for kind,batch in sorted(buckets.items()):
        output.extend({"task_type":kind,**group} for group in aggregate(batch))
    return output


def write_csv(path,rows):
    if not rows:
        path.write_text("",encoding="utf-8")
        return
    fields=[k for k,v in rows[0].items() if not isinstance(v,(dict,list))]
    with path.open("w",encoding="utf-8-sig",newline="") as stream:
        writer=csv.DictWriter(stream,fields,extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def generate(rows,out,label):
    out=Path(out)
    if out.exists():
        raise ValueError("output directory already exists")
    if validate(rows,"summary"):
        raise ValueError("invalid or duplicate completed summaries")
    exclusions={(r["split"],r["task_id"]) for r in rows if r.get("status")=="content_filter"}
    clean=[dict(r,status="excluded_content_filter") if (r["split"],r["task_id"]) in exclusions else r for r in rows]
    groups=aggregate(clean)
    by_type=typed_tables(clean)
    out.mkdir(parents=True)
    write_csv(out/"overall.csv",groups)
    write_csv(out/"by_task_type.csv",by_type)
    body=[r"\begin{tabular}{llrrr}",r"\toprule",r"Split & Config & $n$ & Success (\%) & Steps \\",r"\midrule"]
    for g in groups:
        success="--" if g["success_rate"] is None else f"{100*g['success_rate']:.1f}"
        steps="--" if g["avg_steps"] is None else f"{g['avg_steps']:.1f}"
        body.append(f"{latex_escape(g['split'])} & {latex_escape(g['config_id'])} & {g['episodes']} & {success} & {steps} "+r"\\")
    body.extend([r"\bottomrule",r"\end{tabular}"])
    (out/"overall.tex").write_text("\n".join(body)+"\n",encoding="utf-8")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    valid=[g for g in groups if g["episodes"]]
    if valid:
        fig,axes=plt.subplots(1,2,figsize=(9,3.8),layout="constrained")
        names=[f"{g['config_id']}\n{g['split']} (n={g['episodes']})" for g in valid]
        axes[0].bar(names,[100*g["success_rate"] for g in valid],color="#406da2")
        axes[0].set(ylabel="Task success (%)",ylim=(0,105))
        for i,g in enumerate(valid):
            axes[0].text(i,100*g["success_rate"]+1,f"{g['won']}/{g['episodes']}",ha="center",fontsize=9)
        costs=[g for g in valid if g["avg_cost_yuan_nominal"] is not None]
        axes[1].bar([f"{g['config_id']}\n{g['split']}" for g in costs],
                    [g["avg_cost_yuan_nominal"] for g in costs],color="#b17d3b")
        axes[1].set(ylabel="Nominal cost / episode (CNY)")
        fig.suptitle(label,fontsize=11)
        fig.savefig(out/"overview.png",dpi=180)
        fig.savefig(out/"overview.pdf")
        plt.close(fig)
    result={"label":label,"groups":groups,"by_task_type":by_type,
            "content_filter_exclusions":[list(k) for k in sorted(exclusions)],
            "note":"Descriptive estimates only. Group outcome denominators can differ with infra failures; paired tests require complete matched tasks. No repeated-run pooling for significance."}
    dump(out/"tables.json",result)
    return result


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files",type=Path,nargs="+")
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--label",required=True,help="Explicitly identify development vs formal data")
    args=parser.parse_args(argv)
    rows=[]
    sources=[]
    for path in args.files:
        batch,issues=read_jsonl(path)
        if issues:
            parser.error(str(issues))
        rows.extend(batch)
        sources.append({"file":str(path),"sha256":hashlib.sha256(path.read_bytes()).hexdigest()})
    try:
        result=generate(rows,args.out,args.label)
    except ValueError as exc:
        parser.error(str(exc))
    dump(args.out/"provenance.json",{"sources":sources,"label":args.label})
    print(f"Generated {len(result['groups'])} overall rows; outputs: {args.out}")


if __name__=="__main__":
    main()
