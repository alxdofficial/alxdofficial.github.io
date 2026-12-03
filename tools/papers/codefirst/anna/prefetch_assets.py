"""Download or verify pinned public Pocket TTS assets. No account is required."""
from pathlib import Path
import argparse, hashlib, json, os
BASE=Path(__file__).resolve().parent
p=argparse.ArgumentParser(description=__doc__)
p.add_argument('--voice',choices=['anna','marius','alba','fantine'],default='anna')
p.add_argument('--cache-dir',type=Path,default=BASE/'cache'/'huggingface')
p.add_argument('--check-only',action='store_true',help='Require already cached files; do not contact the network')
a=p.parse_args()
os.environ['HF_HOME']=str(a.cache_dir.resolve())
os.environ['HF_HUB_DISABLE_IMPLICIT_TOKEN']='1'
if a.check_only:os.environ['HF_HUB_OFFLINE']='1'
from huggingface_hub import hf_hub_download
assets=json.loads((BASE/'assets.json').read_text())['assets']
results=[]
for item in assets:
 if item['kind'] not in ['model','tokenizer',a.voice]:continue
 path=Path(hf_hub_download(repo_id=item['repo_id'],filename=item['filename'],revision=item['revision'],local_files_only=a.check_only))
 h=hashlib.sha256()
 with path.open('rb') as f:
  for chunk in iter(lambda:f.read(4*1024*1024),b''):h.update(chunk)
 if path.stat().st_size!=item['size_bytes'] or h.hexdigest()!=item['sha256']:
  raise RuntimeError(f'Integrity mismatch for {item["filename"]}; stop and inspect the source.')
 results.append({'kind':item['kind'],'filename':item['filename'],'sha256':h.hexdigest(),'verified':True})
print(json.dumps({'voice':a.voice,'assets':results},indent=2))
