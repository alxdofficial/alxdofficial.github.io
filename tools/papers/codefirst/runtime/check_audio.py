"""Numerical audio quality/decode check; not speech recognition or script comparison."""
from pathlib import Path
import subprocess,json,argparse,wave,array,math,hashlib
p=argparse.ArgumentParser();p.add_argument('output',type=Path);a=p.parse_args();out=a.output
with wave.open(str(out/'narration.wav')) as w:
 rate=w.getframerate();assert w.getnchannels()==1 and w.getsampwidth()==2
 pcm=array.array('h',w.readframes(w.getnframes()))
assert len(pcm)>0
peak=max(abs(x) for x in pcm);rms=math.sqrt(sum(x*x for x in pcm)/len(pcm));clipped=sum(abs(x)>=32767 for x in pcm);assert peak>100 and rms>10 and clipped==0
block=rate//10;silent_run=max_silent=0
for i in range(0,len(pcm),block):
 values=pcm[i:i+block];r=math.sqrt(sum(x*x for x in values)/len(values))
 silent_run=silent_run+1 if r<33 else 0;max_silent=max(max_silent,silent_run)
# Decode the entire final AAC audio stream separately, not only its container.
subprocess.run(['ffmpeg','-v','error','-i',str(out/'briefing.mp4'),'-map','0:a:0','-f','null','-'],check=True)
report={'passed':True,'sample_rate':rate,'pcm_samples':len(pcm),'duration_seconds':len(pcm)/rate,'peak_dbfs':20*math.log10(peak/32768),'rms_dbfs':20*math.log10(rms/32768),'clipped_samples':clipped,'max_low_energy_run_seconds':max_silent*.1,'full_final_aac_decode_passed':True,'audio_present_non_silent':True,'media_sha256':hashlib.sha256((out/'briefing.mp4').read_bytes()).hexdigest(),'speech_content_verification':'Not performed, per instruction','audible_device_playback':'Not observed by this numerical check'}
assert max_silent*.1<5,report
(out/'audio-qa.json').write_text(json.dumps(report,indent=2));print(json.dumps(report))
