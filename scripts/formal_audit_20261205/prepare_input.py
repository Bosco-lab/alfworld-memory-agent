"""Extract the 1,090 D-scope logs from A's original authenticated archive."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import tarfile
import zipfile

def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--archive',type=Path,required=True)
    p.add_argument('--core',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    args=p.parse_args()
    assert digest(args.archive)=='9c6effee8016ac3384aca457e82b695dcdbd5a507e855ce3f781aa3af4d2cd4e'
    assert digest(args.core)=='523cfdab097dc1b460dd34e6b2ce6e48c240bae4f52eb81c452ef4097af446c2'
    with zipfile.ZipFile(args.core) as z:
        summaries=[json.loads(x) for x in z.read('summary.jsonl').decode().splitlines() if x.strip()]
    wanted={}
    for i,row in enumerate(summaries):
        if row['group'] not in ('M4-V','M5-V','M4-SC'):continue
        member=row['log_path'].removeprefix('logs/')
        assert member not in wanted
        wanted[member]={'episode_id':f'ep_{i:04d}','source_member':member,'local_path':f'episodes/ep_{i:04d}.jsonl','summary':row}
    assert len(wanted)==1090
    out=args.output.resolve();(out/'episodes').mkdir(parents=True,exist_ok=True)
    found=set()
    with tarfile.open(args.archive,'r|gz') as archive:
        for member in archive:
            name=member.name.removeprefix('./')
            if name not in wanted:continue
            assert member.isfile() and not member.issym() and not member.islnk()
            assert name not in found
            found.add(name)
            data=archive.extractfile(member).read()
            item=wanted[name];item['sha256']=hashlib.sha256(data).hexdigest();item['bytes']=len(data)
            dest=(out/item['local_path']).resolve();assert dest.is_relative_to(out)
            if dest.exists():assert digest(dest)==item['sha256']
            else:dest.write_bytes(data)
            if len(found)%200==0:print(f'Extracted {len(found)}/1090',flush=True)
    assert found==set(wanted)
    index=sorted(wanted.values(),key=lambda r:r['episode_id'])
    (out/'index.json').write_text(json.dumps(index,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    receipt={'source_archive_sha256':digest(args.archive),'core_archive_sha256':digest(args.core),'episodes':len(index),
             'groups':dict(Counter(x['summary']['group'] for x in index)),
             'steps':sum(x['summary']['steps'] for x in index),'bytes':sum(x['bytes'] for x in index),
             'index_sha256':digest(out/'index.json')}
    (out/'preparation_receipt.json').write_text(json.dumps(receipt,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(receipt),flush=True)

if __name__=='__main__':main()
