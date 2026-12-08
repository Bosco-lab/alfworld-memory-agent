"""Verify A's released archive and extract all 4,360 native trajectories."""
from __future__ import annotations
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import tarfile
import zipfile

FULL_SHA = '9c6effee8016ac3384aca457e82b695dcdbd5a507e855ce3f781aa3af4d2cd4e'
CORE_SHA = '523cfdab097dc1b460dd34e6b2ce6e48c240bae4f52eb81c452ef4097af446c2'


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def prepare(archive_path, core_path, out):
    assert digest(archive_path) == FULL_SHA, 'Original trajectory archive hash mismatch'
    assert digest(core_path) == CORE_SHA, 'Original core archive hash mismatch'
    with zipfile.ZipFile(core_path) as archive:
        rows = [json.loads(line) for line in archive.read('summary.jsonl').splitlines() if line.strip()]
        metadata = json.loads(archive.read('run_meta.json'))
    jobs = {}
    for job in metadata['config']['jobs']:
        value = {k: job[k] for k in ('group', 'split', 'max_steps', 'budget_tokens')}
        if job['config_id'] in jobs:
            assert value == jobs[job['config_id']], 'Duplicate config has different scoring scope'
        jobs[job['config_id']] = value
    assert len(rows) == 4360 and sum(r['steps'] for r in rows) == 132344
    wanted = {}
    identities = set()
    for i, row in enumerate(rows):
        member = row['log_path'].removeprefix('logs/')
        assert member not in wanted
        identity = (row['run_key'], row['task_id'], row['repeat_id'])
        assert identity not in identities
        identities.add(identity)
        config = jobs[row['config_id']]
        assert config['group'] == row['group'] and config['split'] == row['split']
        assert config['max_steps'] == 100
        wanted[member] = {'episode_id': f'ep_{i:04d}', 'source_member': member,
                         'local_path': f'episodes/ep_{i:04d}.jsonl',
                         'budget_tokens': config['budget_tokens'], 'max_steps': 100, 'summary': row}
    out = Path(out).resolve()
    (out/'episodes').mkdir(parents=True, exist_ok=True)
    found = set()
    with tarfile.open(archive_path, 'r|gz') as archive:
        for member in archive:
            name = member.name.removeprefix('./')
            if name not in wanted:
                continue
            assert member.isfile() and not member.issym() and not member.islnk() and name not in found
            item = wanted[name]
            data = archive.extractfile(member).read()
            target = (out/item['local_path']).resolve()
            assert target.is_relative_to(out)
            item.update(sha256=hashlib.sha256(data).hexdigest(), bytes=len(data))
            if target.exists():
                assert digest(target) == item['sha256'], 'Existing input file differs'
            else:
                target.write_bytes(data)
            found.add(name)
            if len(found) % 400 == 0:
                print(f'Verified/extracted {len(found)}/4360', flush=True)
    assert found == set(wanted)
    index = sorted(wanted.values(), key=lambda item: item['episode_id'])
    (out/'index.json').write_bytes((json.dumps(index, ensure_ascii=False, indent=2)+'\n').encode())
    receipt = {'source_archive_sha256': FULL_SHA, 'core_archive_sha256': CORE_SHA,
               'index_sha256': digest(out/'index.json'), 'episodes': len(index),
               'steps': sum(r['summary']['steps'] for r in index),
               'by_group': dict(Counter(r['summary']['group'] for r in index)),
               'by_phase': dict(Counter(r['summary']['phase'] for r in index)),
               'main_mid_r0': sum(r['budget_tokens'] == 1700 and r['summary']['repeat_id'] == 0 for r in index),
               'model_api_requests': 0}
    assert receipt['main_mid_r0'] == 2192
    (out/'preparation_receipt.json').write_bytes((json.dumps(receipt, indent=2)+'\n').encode())
    return receipt


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--archive', type=Path, required=True)
    p.add_argument('--core', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    args = p.parse_args()
    print(json.dumps(prepare(args.archive, args.core, args.output)), flush=True)


if __name__ == '__main__':
    main()
