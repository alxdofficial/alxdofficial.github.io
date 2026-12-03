from pathlib import Path
import json,math,subprocess,argparse,hashlib,wave,re
from datetime import date
from PIL import Image,ImageDraw,ImageFont
ROOT=Path(__file__).resolve().parent
FONTS=ROOT/'fonts'
W,H,FPS=1280,720,24
CONTEXT_FIELDS=['title','shortTitle','sourceLabel','briefingDate','sourceStatus']

def briefing_date(data):
 return date.fromisoformat(data.get('briefingDate','2026-10-18'))

def scene_key(data,s,views,audio_path):
 key=hashlib.sha256(json.dumps({'segment':s,'context':{k:data.get(k) for k in CONTEXT_FIELDS}},sort_keys=True).encode()+Path(__file__).read_bytes()+audio_path.read_bytes())
 for v in views:key.update(Path(v.get('path',s['figure']['path'])).read_bytes())
 return key.hexdigest()

def align_views(s,m):
 views=s['figure'].get('views') or [{'startText':''}];text=m['text'];starts=[]
 chunks=m['subtitleChunks'];positions=[];pos=0
 for c in chunks:
  found=text.find(c['text'],pos);assert found>=pos;positions.append(found);pos=found+len(c['text'])
 for i,v in enumerate(views):
  assert 'startText' in v
  a=v['startText']
  if not a:assert i==0;t=0
  else:
   assert text.count(a)==1,a;p=text.index(a);assert p in positions,('anchor not measured chunk start',a)
   t=chunks[positions.index(p)]['start']
  assert not starts or t>starts[-1];starts.append(t)
 return [dict(v,startSeconds=t,endSeconds=(starts[i+1] if i+1<len(starts) else m['durationSeconds'])) for i,(v,t) in enumerate(zip(views,starts))]

def font(n,kind='sans'):
 p=FONTS/('PlayfairDisplay.ttf' if kind=='title' else 'JetBrainsMono-Regular.ttf') if kind!='sans' else ROOT/'DejaVuSans.ttf'
 return ImageFont.truetype(str(p),n)
def lines(text,f,width):
 out=['']
 for word in text.split():
  trial=(out[-1]+' '+word).strip()
  if f.getlength(trial)>width and out[-1]:out.append(word)
  else:out[-1]=trial
 return out

def frame(data,s,m,views,t):
 im=Image.new('RGB',(W,H),'#1e2224');d=ImageDraw.Draw(im)
 d.text((48,17),'RESEARCH / '+briefing_date(data).strftime('%d %b %Y').upper(),font=font(13,'mono'),fill='#a5e4d6');d.text((930,17),('PREPRINT' if data.get('sourceStatus','preprint').lower()=='preprint' else 'PUBLISHED')+' · AUTHOR-REPORTED',font=font(12,'mono'),fill='#b7bdbe')
 title=data.get('shortTitle',data['title']);size=38
 while font(size,'title').getlength(title)>1184 and size>24:size-=1
 d.text((48,42),title,font=font(size,'title'),fill='#fcfaf5');d.text((48,98),s.get('sectionTitle',''),font=font(18,'mono'),fill='#a5e4d6')
 v=next((v for v in reversed(views) if t>=v['startSeconds']),views[0]);fig=dict(s['figure'],**v)
 pic=Image.open(fig['path']).convert('RGB');crop=fig.get('crop')
 if crop:
  if isinstance(crop,dict):crop=[crop[k] for k in ('x','y','width','height')];crop=[crop[0],crop[1],crop[0]+crop[2],crop[1]+crop[3]]
  pic=pic.crop(tuple(round(x*(pic.width if i%2==0 else pic.height)) for i,x in enumerate(crop)))
 d.rectangle((48,125,1232,560),fill='#fcfaf5')
 scale=min(1184/pic.width,435/pic.height)*(.98+.02*min(1,t/max(m['durationSeconds'],.01)))
 pic=pic.resize((max(1,round(pic.width*scale)),max(1,round(pic.height*scale))),Image.Resampling.LANCZOS);im.paste(pic,(48+(1184-pic.width)//2,125+(435-pic.height)//2))
 take=s.get('takeaway',s.get('exact_caption_text',''));sz=22
 while font(sz).getlength(take)>1184 and sz>16:sz-=1
 assert font(sz).getlength(take)<=1184,'Takeaway too long'
 d.text((48,568),take,font=font(sz),fill='#a5e4d6')
 c=next((c for c in m['subtitleChunks'] if c['start']<=t<c['end']),None)
 if c:
  ls=lines(c['text'],font(32),1184);assert len(ls)<=2,('subtitle too long',c['text'])
  for j,line in enumerate(ls):d.text((48,599+j*38),line,font=font(32),fill='#fcfaf5')
 source=data.get('sourceLabel','');paper=re.search(r'(?:arXiv:)?\d{4}\.\d{4,5}(?:v\d+)?',source)
 source=('arXiv:'+paper.group(0).removeprefix('arXiv:')) if paper else source
 credit=' · '.join(str(x) for x in [source,fig.get('label','')] if x)
 credit_size=22
 while font(credit_size,'mono').getlength(credit)>1184 and credit_size>18:credit_size-=1
 assert font(credit_size,'mono').getlength(credit)<=1184,('Compact source line too long',credit)
 d.text((48,678),credit,font=font(credit_size,'mono'),fill='#b7bdbe')
 d.rectangle((48,707,48+1184*min(1,t/m['durationSeconds']),710),fill='#a5e4d6');return im

def stamp(t):
 ms=round(t*1000);return f'{ms//3600000:02}:{ms//60000%60:02}:{ms//1000%60:02},{ms%1000:03}'
def _run(src,audio,out,preview=False):
 data=json.loads(src.read_text());out.mkdir(parents=True,exist_ok=True)
 assert not re.search(r'\bHALO\b',data['title']+' '+ ' '.join(str(i)+'. '+s.get('sectionTitle','Section')+'\n'+s['spoken_text'] for i,s in enumerate(data['segments'],1))),'Public privacy gate'
 planned_duration=sum(math.ceil(json.loads((audio/f'{i:03}.metrics.json').read_text())['durationSeconds']*FPS)/FPS for i in range(1,len(data['segments'])+1))
 assert planned_duration<=300,('Explanation exceeds the five-minute limit',planned_duration)
 timeline=[];offset=0;srt=[];pcm=[];rate=None;frames=[]
 for i,s in enumerate(data['segments'],1):
  m=json.loads((audio/f'{i:03}.metrics.json').read_text());assert m['text']==s['spoken_text'];views=align_views(s,m);n=math.ceil(m['durationSeconds']*FPS);duration=n/FPS
  with wave.open(str(audio/f'{i:03}.wav')) as w:
   assert w.getnchannels()==1 and w.getsampwidth()==2;sr=w.getframerate();raw=w.readframes(w.getnframes());assert rate in (None,sr);rate=sr
  assert abs(len(raw)/(2*sr)-m['durationSeconds'])<1/sr,('Stale audio duration',i)
  pcm.append(raw+b'\0\0'*(round(duration*sr)-len(raw)//2))
  for c in m['subtitleChunks']:srt.append(f"{len(srt)+1}\n{stamp(offset+c['start'])} --> {stamp(offset+c['end'])}\n{c['text']}\n")
  for j,v in enumerate(views):
   t=(v['startSeconds']+v['endSeconds'])/2;img=frame(data,s,m,views,t);img.save(out/f'preview-{i:02}-{j:02}.jpg');img.resize((390,219)).save(out/f'phone-{i:02}-{j:02}.png')
   if i==data.get('thumbnailSegment',min(5,len(data['segments']))) and j==0:frame(data,s,dict(m,subtitleChunks=[]),views,t).save(out/'thumbnail.jpg',quality=92)
  timeline.append({'segment':i,'start':offset,'durationSeconds':duration,'frames':n,'views':views,'subtitleChunks':m['subtitleChunks']});offset+=duration
  scene=out/f'scene-{i:02}.mp4';frames.append(scene)
  key=scene_key(data,s,views,audio/f'{i:03}.wav');kp=scene.with_suffix('.sha256')
  if not preview and not(scene.exists() and kp.exists() and kp.read_text()==key):
   p=subprocess.Popen(['ffmpeg','-v','error','-y','-f','rawvideo','-pix_fmt','rgb24','-s','1280x720','-r',str(FPS),'-i','-','-an','-c:v','libx264','-preset','veryfast','-crf','20','-threads','2','-pix_fmt','yuv420p',str(scene)],stdin=subprocess.PIPE)
   old=None;im=None
   for k in range(n):
    t=k/FPS;vk=sum(t>=v['startSeconds'] for v in views);ck=sum(t>=c['start'] for c in m['subtitleChunks']);cache=(vk,ck,int(t/duration*20))
    if old!=cache:im=frame(data,s,m,views,t);old=cache
    p.stdin.write(im.tobytes())
   p.stdin.close();assert p.wait()==0;kp.write_text(key)
  print('CUE',i,duration,flush=True)
 assert offset<=300,('Explanation exceeds the five-minute limit',offset)
 (out/'timeline.json').write_text(json.dumps(timeline,indent=2));(out/'captions.srt').write_text('\n'.join(srt))
 credits=[data.get('sourceLabel',''),data.get('sourceUrl',''),data.get('sourceStatus',''),data.get('rightsNote',''), 'First submitted: '+data.get('firstSubmitted','Date in primary source')]
 for s in data['segments']:
  for raw in [s['figure']]+s['figure'].get('views',[]):
   f=dict(s['figure'],**raw);credits.append(' · '.join(str(f[k]) for k in ['label','credit'] if f.get(k)))
 transcript=data['title']+'\n\n'+'\n\n'.join(str(i)+'. '+s.get('sectionTitle','Section')+'\n'+s['spoken_text'] for i,s in enumerate(data['segments'],1))+'\n\nCredits and disclosure (not spoken narration)\n'+'\n'.join(dict.fromkeys(credits))+'\n\n'+(ROOT/'public-voice-credit.txt').read_text()
 assert 'Include these credits' not in transcript and not re.search(r'\bHALO\b',transcript)
 (out/'transcript.txt').write_text(transcript)
 (out/'metadata.json').write_text(json.dumps({'title':data['title'],'duration_seconds':offset,'demo_duration_seconds':0,'explanation_duration_seconds':offset,'status':'Rendered candidate; visual and scientific QA required','speech_content_verification':'Skipped under October 19 instruction','sourceUrl':data.get('sourceUrl'),'demo_note':data.get('demo_note','No verified dedicated permitted demo included.')},indent=2))
 if preview:return
 with wave.open(str(out/'narration.wav'),'wb') as w:w.setnchannels(1);w.setsampwidth(2);w.setframerate(rate);w.writeframes(b''.join(pcm))
 (out/'concat.txt').write_text('\n'.join("file '"+str(p.resolve())+"'" for p in frames))
 subprocess.run(['ffmpeg','-v','error','-y','-f','concat','-safe','0','-i',str(out/'concat.txt'),'-i',str(out/'narration.wav'),'-map','0:v','-map','1:a','-c:v','copy','-c:a','aac','-b:a','128k','-ar','48000','-movflags','+faststart',str(out/'briefing.pending.mp4')],check=True)
 subprocess.run(['ffmpeg','-v','error','-i',str(out/'briefing.pending.mp4'),'-f','null','-'],check=True)
 (out/'briefing.pending.mp4').replace(out/'briefing.mp4')
def run(src,audio,out,preview=False):
 import fcntl
 out.mkdir(parents=True,exist_ok=True)
 with (out/'.render.lock').open('w') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX)
  return _run(src,audio,out,preview)

if __name__=='__main__':
 ap=argparse.ArgumentParser();ap.add_argument('input',type=Path);ap.add_argument('audio',type=Path);ap.add_argument('output',type=Path);ap.add_argument('--preview',action='store_true');a=ap.parse_args();run(a.input,a.audio,a.output,a.preview)
