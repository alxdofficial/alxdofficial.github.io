"""One offline Anna synthesis session, then bounded parallel render and QA."""
from pathlib import Path
import argparse,subprocess,sys,json,hashlib,os
from concurrent.futures import ThreadPoolExecutor
R=Path(__file__).resolve().parent
p=argparse.ArgumentParser();p.add_argument('inputs',nargs='+',type=Path);p.add_argument('--synthesize',action='store_true');p.add_argument('--render-workers',type=int,default=2,choices=[1,2]);p.add_argument('--output-root',type=Path,default=R.parents[1]/'rendered');a=p.parse_args()
def run(*args):subprocess.run([str(x) for x in args],check=True)
names=[src.parent.name if src.stem=='episode' else src.stem for src in a.inputs];assert len(names)==len(set(names)),'Output name collision'
run(sys.executable,R/'validate_episode.py',*a.inputs)
if a.synthesize:
 pocket=Path(os.environ.get('PAPER_ANNA_HOME',R.parent/'anna')).resolve()
 gate=pocket/'anna-synthesis.lock'
 run('flock',gate,pocket/'.venv/bin/python',R/'synthesize.py','--pocket-root',pocket,*a.inputs)
def render(item):
 src,name=item;audio=src.with_name(src.stem+'-audio');out=a.output_root/name
 # Avoid remuxing an already verified staged deliverable while readers use it.
 if (out/'qa.json').exists() and (out/'sync-audit.json').exists():
  from render import align_views,scene_key
  data=json.loads(src.read_text());valid=True
  for i,seg in enumerate(data['segments'],1):
   m=json.loads((audio/f'{i:03}.metrics.json').read_text());kp=out/f'scene-{i:02}.sha256'
   valid=valid and m['text']==seg['spoken_text'] and kp.exists() and kp.read_text()==scene_key(data,seg,align_views(seg,m),audio/f'{i:03}.wav')
  q=json.loads((out/'qa.json').read_text())
  if valid and q.get('full_decode_passed') and hashlib.sha256((out/'briefing.mp4').read_bytes()).hexdigest()==q['sha256']:
   print('REUSED VERIFIED FINAL',src,out,flush=True);return
 run(sys.executable,R/'render.py',src,audio,out)
 run(sys.executable,R/'check_video.py',out,'--input',src,'--audio',audio)
 run(sys.executable,R/'audit_sync.py',src,audio,out)
 print('TECHNICAL PASS',src,out,flush=True)
with ThreadPoolExecutor(max_workers=a.render_workers) as executor:list(executor.map(render,zip(a.inputs,names)))
