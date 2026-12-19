"""Retrieve only the private, frozen darts forecast file. Never print credentials or data."""
import os,json,base64,sys
from pathlib import Path
from urllib.request import Request,build_opener,HTTPRedirectHandler
ROOT=Path(__file__).resolve().parent
BASE='https://api.github.com/repos/bmk3434/cbb-research-data'
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):return None
def fetch(path):
    key=os.environ.get('CBB_RESEARCH_TOKEN','')
    if not key: raise ValueError('Private research credential unavailable')
    req=Request(BASE+path,headers={'Authorization':'Bearer '+key,'Accept':'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28','User-Agent':'DartsPaperTracker'})
    with build_opener(NoRedirect()).open(req,timeout=30) as response:return json.load(response)
def main():
    try:
        meta=fetch('')
        if meta.get('full_name')!='bmk3434/cbb-research-data' or meta.get('private') is not True:raise ValueError('Private destination not verified')
        f=fetch('/contents/darts/forecasts.json?ref=main')
        if f.get('type')!='file' or f.get('encoding')!='base64' or f.get('size',0)>200000:raise ValueError('Unexpected private forecast file')
        data=json.loads(base64.b64decode(f['content']))
        if not isinstance(data,list) or not data:raise ValueError('Empty private forecast list')
        (ROOT/'forecasts.json').write_text(json.dumps(data))
        print('Private frozen forecasts loaded:',len(data))
    except Exception as e:
        print('Private forecast retrieval failed:',type(e).__name__,file=sys.stderr);return 1
    return 0
if __name__=='__main__':sys.exit(main())
