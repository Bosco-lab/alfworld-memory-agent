"""One logical request through the group's B client; no secrets printed.

B's bounded transport retries still apply. This is a key/model smoke, not an episode.
"""
from datetime import datetime,timezone
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from agent.llm_client import LLMClient


def main():
    llm=LLMClient()
    response=llm.chat([{'role':'user','content':'Reply in JSON only: {"status":"ok"}'}],
                       purpose='generate',task_id='CD-key-smoke-v1',step=0,max_completion_tokens=128)
    success=response.parsed=={'status':'ok'} and not response.truncated
    report={'passed':success,'model':llm.model,'key_alias':llm.key_alias,
            'logical_requests':1,'call':response.log}
    dest=ROOT/'logs/cd_api_smoke'/('smoke_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'.json')
    dest.parent.mkdir(parents=True,exist_ok=True)
    dest.write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print('API SMOKE PASSED' if success else 'API SMOKE FAILED')
    print(f'Model: {llm.model}; report: {dest}')
    return int(not success)


if __name__=='__main__':raise SystemExit(main())
