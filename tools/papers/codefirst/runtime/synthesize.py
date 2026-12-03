from pathlib import Path
import re,json,os,argparse
ROOT=Path(__file__).resolve().parent

def chunks_for(s):
 text=s['spoken_text']; boundaries={0,len(text)}
 for v in s['figure'].get('views',[]):
  anchor=v.get('startText')
  assert anchor is not None,'Every view needs startText'
  if anchor:
   assert text.count(anchor)==1,anchor
   boundaries.add(text.index(anchor))
 for m in re.finditer(r'(?<=[.!?;:])\s+',text):boundaries.add(m.end())
 result=[];b=sorted(boundaries)
 for x,y in zip(b,b[1:]):
  remaining=text[x:y].strip()
  while len(remaining)>112:
   opts=[m.end() for m in re.finditer(r'[,;:]\s+',remaining[:113]) if m.end()>40]
   cut=opts[-1] if opts else remaining.rfind(' ',0,113)
   assert cut>0
   result.append(remaining[:cut].strip());remaining=remaining[cut:].strip()
  if remaining:result.append(remaining)
 assert ' '.join(result).split()==text.split()
 return result

if __name__=='__main__':
 ap=argparse.ArgumentParser();ap.add_argument('inputs',nargs='+',type=Path);ap.add_argument('--pocket-root',type=Path,default=ROOT.parent/'pocket-tts-production-anna');a=ap.parse_args()
 os.environ.update(HF_HOME=str(a.pocket_root/'cache/huggingface'),HF_HUB_OFFLINE='1',HF_HUB_DISABLE_IMPLICIT_TOKEN='1')
 import numpy as np,torch
 from scipy.io import wavfile
 from pocket_tts import TTSModel
 from pocket_tts.utils.utils import get_predefined_voice
 torch.set_num_threads(2);torch.set_num_interop_threads(1);torch.manual_seed(1729)
 model=TTSModel.load_model(config=a.pocket_root/'english-public-presets.yaml');model.has_voice_cloning=False
 state=model.get_state_for_audio_prompt(get_predefined_voice('english','anna'))
 for src in a.inputs:
  data=json.loads(src.read_text());out=src.with_name(src.stem+'-audio');out.mkdir(exist_ok=True);metrics=[]
  for i,s in enumerate(data['segments'],1):
   arrays=[];timings=[];offset=0
   for j,text in enumerate(chunks_for(s),1):
    p=out/f'{i:03}-{j:03}.wav';mp=p.with_suffix('.metrics.json')
    if p.exists() and mp.exists() and json.loads(mp.read_text())['text']==text:sr,pcm=wavfile.read(p)
    else:
     torch.manual_seed(1729+i*100+j);audio=torch.cat(list(model.generate_audio_stream(state,text,copy_state=True))).detach().cpu().numpy().reshape(-1)
     assert np.isfinite(audio).all();peak=float(np.abs(audio).max());gain=min(1.,.98/peak) if peak else 1
     pcm=np.rint(np.clip(audio*gain,-1,1)*32767).astype(np.int16);sr=model.sample_rate;wavfile.write(p,sr,pcm)
     mp.write_text(json.dumps({'text':text,'sampleRate':sr,'samples':len(pcm)}))
    end=offset+len(pcm)/sr;timings.append({'text':text,'start':offset,'end':end,'timingMethod':'separately synthesized phrase, measured PCM samples'});offset=end;arrays.append(pcm)
   pcm=np.concatenate(arrays);p=out/f'{i:03}.wav';wavfile.write(p,sr,pcm)
   m={'text':s['spoken_text'],'voice':'Anna','sampleRate':sr,'durationSeconds':len(pcm)/sr,'finite':True,'clippedSamples':int(np.count_nonzero(np.abs(pcm.astype(np.int32))>=32767)),'subtitleChunks':timings}
   p.with_suffix('.metrics.json').write_text(json.dumps(m,indent=2));metrics.append(m);print(src.stem,i,offset,flush=True)
  (out/'batch-metrics.json').write_text(json.dumps({'cues':metrics,'seconds':sum(x['durationSeconds'] for x in metrics)},indent=2))
