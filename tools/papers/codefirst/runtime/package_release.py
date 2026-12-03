"""Private self-contained episode archive with hash/relocation verification."""
from pathlib import Path
import argparse,json,hashlib,zipfile,shutil,tempfile,sys
from render import frame,align_views
p=argparse.ArgumentParser();p.add_argument('input',type=Path);p.add_argument('output',type=Path);p.add_argument('archive_dir',type=Path);a=p.parse_args();src=a.input;out=a.output;audio=src.with_name(src.stem+'-audio');name=out.name;data=json.loads(src.read_text());a.archive_dir.mkdir(parents=True,exist_ok=True)
with tempfile.TemporaryDirectory(prefix='paper-relocate-') as tmp:
 root=Path(tmp)/name;root.mkdir();(root/'assets').mkdir();rd=json.loads(json.dumps(data))
 for s in rd['segments']:
  for f in [s['figure']]+s['figure'].get('views',[]):
   if 'path' in f:
    original=Path(f['path']);dest=hashlib.sha256(original.read_bytes()).hexdigest()[:12]+'-'+original.name;shutil.copy2(original,root/'assets'/dest);f['path']='assets/'+dest
 (root/'source.json').write_text(json.dumps(rd,indent=2));shutil.copytree(audio,root/'audio')
 for s in rd['segments']:
  for f in [s['figure']]+s['figure'].get('views',[]):
   if 'path' in f:f['path']=str(root/f['path'])
 views_checked=0
 for i,(s,rs) in enumerate(zip(data['segments'],rd['segments']),1):
  m=json.loads((audio/f'{i:03}.metrics.json').read_text());assert (audio/f'{i:03}.wav').read_bytes()==(root/'audio'/f'{i:03}.wav').read_bytes();views=align_views(s,m);rv=align_views(rs,m)
  for v in views:
   t=(v['startSeconds']+v['endSeconds'])/2;assert frame(data,s,m,views,t).tobytes()==frame(rd,rs,m,rv,t).tobytes();views_checked+=1
 report={'passed':True,'measured_audio_byte_identical':True,'all_view_frames_pixel_identical':True,'views_checked':views_checked,'media_sha256':hashlib.sha256((out/'briefing.mp4').read_bytes()).hexdigest(),'speech_content_verification':'Skipped per instruction'};(out/'portable-restore-qa.json').write_text(json.dumps(report,indent=2))
 (root/'deliverables').mkdir()
 for f in out.iterdir():
  if f.is_file() and f.name not in ['narration.wav','concat.txt'] and not f.name.startswith(('scene-','.','briefing.pending')):shutil.copy2(f,root/'deliverables'/f.name)
 for folder in ['actual-frame-qa']:
  if (out/folder).exists():shutil.copytree(out/folder,root/'deliverables'/folder)
 (root/'restore.py').write_text('from pathlib import Path\nimport json,hashlib\nr=Path(__file__).resolve().parent\nm=json.loads((r/"manifest.json").read_text())\nfor p,h in m["files"].items():assert hashlib.sha256((r/p).read_bytes()).hexdigest()==h,p\nd=json.loads((r/"source.json").read_text())\nfor s in d["segments"]:\n for f in [s["figure"]]+s["figure"].get("views",[]):\n  if "path" in f:f["path"]=str(r/f["path"])\n(r/"input.json").write_text(json.dumps(d,indent=2))\n')
 files={str(f.relative_to(root)):hashlib.sha256(f.read_bytes()).hexdigest() for f in root.rglob('*') if f.is_file()};(root/'manifest.json').write_text(json.dumps({'production_date':data['briefingDate'],'private':True,'files':files},indent=2))
 zpath=a.archive_dir/(name+'-'+data['briefingDate']+'-private.zip')
 assert not zpath.exists(),'Final package is immutable; choose a new versioned destination'
 pending=zpath.with_suffix('.pending')
 with zipfile.ZipFile(pending,'w',zipfile.ZIP_DEFLATED) as z:
  for f in root.rglob('*'):
   if f.is_file():z.write(f,str(f.relative_to(root.parent)))
 with zipfile.ZipFile(pending) as z:assert z.testzip() is None
 pending.replace(zpath)
 print(json.dumps({'path':str(zpath.resolve()),'bytes':zpath.stat().st_size,'sha256':hashlib.sha256(zpath.read_bytes()).hexdigest(),'portability_passed':True}))

extra=[f for folder in out.iterdir() if folder.is_dir() and 'qa' in folder.name and folder.name!='actual-frame-qa' for f in folder.rglob('*') if f.is_file()]
if extra:
 zp=a.archive_dir/(name+'-independent-frame-evidence.zip')
 assert not zp.exists(),'Supplement is immutable'
 pending=zp.with_suffix('.pending')
 with zipfile.ZipFile(pending,'w',zipfile.ZIP_DEFLATED) as z:
  for f in extra:z.write(f,str(f.relative_to(out)))
  if (out/'visual-qa.json').exists():z.write(out/'visual-qa.json','visual-qa.json')
 with zipfile.ZipFile(pending) as z:assert z.testzip() is None
 pending.replace(zp)
 print(json.dumps({'supplement':str(zp.resolve()),'bytes':zp.stat().st_size,'sha256':hashlib.sha256(zp.read_bytes()).hexdigest()}))
