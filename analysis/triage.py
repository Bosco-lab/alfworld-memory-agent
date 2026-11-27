"""Create a review queue from observed failures; tags are not root-cause claims."""
import argparse
from collections import Counter
from pathlib import Path

from eval.cli import dump, read_jsonl, validate


def triage(rows):
    if validate(rows,"summary"):
        raise ValueError("invalid or duplicate completed summary records")
    queue=[]
    for row in rows:
        if row.get("won") is True and row.get("status","completed")=="completed":
            continue
        tags=[]
        status=row.get("status","completed")
        if status!="completed":
            tags.append(status)
        if row.get("end_reason")=="step_limit":
            tags.append("step_limit_reached")
        if row.get("format_error_steps",0)>0:
            tags.append("format_error_steps_observed")
        if row.get("invalid_actions",0)>0:
            tags.append("invalid_actions_observed")
        queue.append({"split":row.get("split"),"config_id":row.get("config_id"),"task_id":row.get("task_id"),
                      "repeat_id":row.get("repeat_id",0),"tags":tags or ["unclassified_failure"],
                      "evidence":{k:row.get(k) for k in ("end_reason","steps","format_error_steps","invalid_actions","error_type")},
                      "log_path":row.get("log_path"),"root_cause":"not_determined",
                      "next_evidence":"step-level trace and run metadata; replay/facts required for semantic attribution"})
    return {"review_queue":queue,"tag_counts":dict(Counter(tag for item in queue for tag in item["tags"])),
            "warning":"Tags describe recorded symptoms and cannot establish semantic failure causes."}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files",type=Path,nargs="+")
    parser.add_argument("--out",type=Path,required=True)
    args=parser.parse_args(argv)
    if args.out.exists():
        parser.error("output already exists")
    rows=[]
    for path in args.files:
        batch,issues=read_jsonl(path)
        if issues:
            parser.error(str(issues))
        rows.extend(batch)
    result=triage(rows)
    dump(args.out,result)
    print(f"Queued {len(result['review_queue'])} records for review")


if __name__=="__main__":
    main()
