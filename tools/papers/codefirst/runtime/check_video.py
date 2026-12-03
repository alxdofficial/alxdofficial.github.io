from pathlib import Path
import json,subprocess,argparse,hashlib
from PIL import Image,ImageDraw
ap=argparse.ArgumentParser();ap.add_argument('output',type=Path);ap.add_argument('--input',type=Path);ap.add_argument('--audio',type=Path);a=ap.parse_args();o=a.output;v=o/'briefing.mp4';timeline=json.loads((o/'timeline.json').read_text())
# Detect source edits made by reviewers during a render, before final QA/upload.
base=Path(__file__).resolve().parents[2];mapping={}
assert a.input or not a.audio,'--audio requires --input'
src=a.input or (base/mapping[o.name] if o.name in mapping else None)
if src is not None and src.exists():
 data=json.loads(src.read_text());audio=a.audio or src.with_name(src.stem+'-audio');stale=False
 from render import align_views,run,scene_key
 for i,seg in enumerate(data['segments'],1):
  m=json.loads((audio/f'{i:03}.metrics.json').read_text());views=align_views(seg,m)
  key=scene_key(data,seg,views,audio/f'{i:03}.wav')
  kp=o/f'scene-{i:02}.sha256'
  if not kp.exists() or kp.read_text()!=key:stale=True
 if stale:
  print('Refreshing source edits before final decode',o.name,flush=True);run(src,audio,o);timeline=json.loads((o/'timeline.json').read_text())

p=json.loads(subprocess.check_output(['ffprobe','-v','error','-count_frames','-show_streams','-show_format','-of','json',str(v)]));vs=next(s for s in p['streams'] if s['codec_type']=='video');aus=next(s for s in p['streams'] if s['codec_type']=='audio')
assert int(vs['nb_read_frames'])==sum(s['frames'] for s in timeline)
assert abs(float(vs['duration'])-float(aus['duration']))<.08
subprocess.run(['ffmpeg','-v','error','-i',str(v),'-f','null','-'],check=True)
qa=o/'actual-frame-qa';qa.mkdir(exist_ok=True);tiles=[]
for s in timeline:
 for j,w in enumerate(s['views']):
  t=s['start']+(w['startSeconds']+w['endSeconds'])/2;dest=qa/f"frame-{s['segment']:02}-{j:02}.jpg"
  subprocess.run(['ffmpeg','-v','error','-y','-ss',str(t),'-i',str(v),'-frames:v','1',str(dest)],check=True)
  im=Image.open(dest).resize((390,219));im.save(dest.with_suffix('.phone.png'));tile=Image.new('RGB',(390,244),'#ffffff');tile.paste(im,(0,25));ImageDraw.Draw(tile).text((4,4),f"section {s['segment']}, view {j}, {t:.2f}s",fill='black');tiles.append(tile)
sheet=Image.new('RGB',(1170,244*((len(tiles)+2)//3)),'white')
for i,t in enumerate(tiles):sheet.paste(t,(i%3*390,i//3*244))
sheet.save(o/'actual-phone-sheet.png')
result={'sha256':hashlib.sha256(v.read_bytes()).hexdigest(),'duration_seconds':float(vs['duration']),'frame_count':int(vs['nb_read_frames']),'full_decode_passed':True,'stream_end_difference':abs(float(vs['duration'])-float(aus['duration'])),'audio_content_review':'Skipped under October 19 instruction; numerical decode is not speech-content verification','visual_review':'PENDING independent inspection of actual frames'}
(o/'qa.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
