from pathlib import Path
import json,argparse,re,hashlib
from render import align_views
ap=argparse.ArgumentParser();ap.add_argument('input',type=Path);ap.add_argument('audio',type=Path);ap.add_argument('output',type=Path);a=ap.parse_args();data=json.loads(a.input.read_text());timeline=json.loads((a.output/'timeline.json').read_text());transitions=[]
for i,s in enumerate(data['segments'],1):
 m=json.loads((a.audio/f'{i:03}.metrics.json').read_text());assert m['text']==s['spoken_text'];chunks=m['subtitleChunks'];assert ' '.join(c['text'] for c in chunks).split()==s['spoken_text'].split();end=0
 for c in chunks:assert abs(c['start']-end)<1e-7;assert c['end']>c['start'];end=c['end']
 assert abs(end-m['durationSeconds'])<1e-7
 for v in align_views(s,m):transitions.append({'section':i,'global_seconds':timeline[i-1]['start']+v['startSeconds'],'anchor':v['startText'],'label':v.get('label')})
t=(a.output/'transcript.txt').read_text();assert t.startswith(data['title']+'\n');assert 'Credits and disclosure (not spoken narration)' in t;assert not re.search(r'\bHALO\b',t)
for s in data['segments']:assert s['spoken_text'] in t
r={'phrase_timing_passed':True,'transcript_passed':True,'transitions':transitions,'speech_content_qa':'Skipped under October 19 instruction','video_sha256':hashlib.sha256((a.output/'briefing.mp4').read_bytes()).hexdigest()};(a.output/'sync-audit.json').write_text(json.dumps(r,indent=2));print('SYNC PASS; speech-content verification skipped by instruction')
