#!/usr/bin/env python3
"""Dot prepares source-grounded episode inputs; this CLI renders and publishes them."""
import argparse
import base64
import datetime as dt
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import providers as p
from credential_files import CredentialError, verify_publisher
from public_payload import configured_patterns, scan_media, validate_payload

HERE = Path(__file__).resolve().parent
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
FAKE = "STAGING_ONLY_NOT_A_REAL_DRIVE_ID"
FILE_SET = ("briefing.mp4","transcript.txt","thumbnail.jpg","captions.srt")
SAFE_ENV = ("PATH","HOME","LANG","LC_ALL","TMPDIR","PAPER_ANNA_HOME","LD_LIBRARY_PATH")

def run(*args, cwd=None, capture=False):
    env = {k:os.environ[k] for k in SAFE_ENV if k in os.environ}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null")
    result = subprocess.run(list(map(str,args)),cwd=cwd,env=env,check=True,text=True,capture_output=capture)
    return result.stdout.strip() if capture else None

def read(path):
    return json.loads(path.read_text())

def save(path, content):
    with tempfile.NamedTemporaryFile("w",dir=path.parent,delete=False) as handle:
        tmp = Path(handle.name)
        json.dump(content,handle,indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    tmp.replace(path)
    fd = os.open(path.parent,os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)

def checked(render):
    for name in FILE_SET:
        if not (render/name).is_file() or not (render/name).stat().st_size:
            raise p.Failure("Missing render artifact: "+name)
    vid = p.file_digest(render/"briefing.mp4")
    q,a,s,v = [read(render/f) for f in ("qa.json","audio-qa.json","sync-audit.json","visual-qa.json")]
    gates = [(q.get("sha256")==vid and q.get("full_decode_passed") is True),
             (a.get("media_sha256")==vid and a.get("passed") is True),
             (s.get("video_sha256")==vid and s.get("phrase_timing_passed") is True),
             ((v.get("media_sha256") or v.get("sha256"))==vid and v.get("status")=="pass"),
             (0 < q.get("duration_seconds",0) <= 300)]
    if not all(gates):
        raise p.Failure("Technical or independent visual/scientific QA does not match media bytes")
    return {"sha256":vid,"duration_seconds":round(q["duration_seconds"]),
            **{name:p.file_digest(render/name) for name in FILE_SET}}

def episode(meta, render, result, drive_id):
    rec = read(meta)
    slug = rec.get("id","")
    if not SLUG.fullmatch(slug):
        raise p.Failure("Invalid stable episode slug")
    if not (render/"transcript.txt").read_text().startswith(rec["title"]+"\n"):
        raise p.Failure("Transcript title differs from catalog")
    dt.date.fromisoformat(rec["published"])
    rec.update(video_id=p.require_file_id(drive_id),transcript_path=slug+"/transcript.txt",
               thumbnail_path="assets/"+slug+".jpg",duration_seconds=result["duration_seconds"])
    return rec

def stage(repo, out, rec, render):
    if out.exists():
        raise p.Failure("Use a new staging path; existing folders are never overwritten")
    run("git","clone","--quiet","--shared","--no-hardlinks",repo,out)
    source = read(out/"papers/episodes.json")
    current = next((e for e in source["episodes"] if e["id"]==rec["id"]),None)
    def path(prop):
        return out/"papers"/rec[prop]
    if current:
        if current==rec and all(path(key).read_bytes()==(render/name).read_bytes()
                               for key,name in (("transcript_path","transcript.txt"),("thumbnail_path","thumbnail.jpg"))):
            return []
        raise p.Failure("Existing slug differs; use an explicit reviewed revision")
    arxiv = re.search(r"arxiv\.org/(?:abs|pdf)/([^?#]+?)(?:v\d+)?(?:\.pdf)?(?:[?#]|$)", rec["paper_url"])
    for old in source["episodes"]:
        prior = re.search(r"arxiv\.org/(?:abs|pdf)/([^?#]+?)(?:v\d+)?(?:\.pdf)?(?:[?#]|$)",old["paper_url"])
        if old["paper_url"]==rec["paper_url"] or (arxiv and prior and arxiv[1]==prior[1]):
            raise p.Failure("This paper is already in the catalog. Use a reviewed revision.")
    for key,name in (("transcript_path","transcript.txt"),("thumbnail_path","thumbnail.jpg")):
        dst = path(key)
        if dst.exists():
            raise p.Failure("Refusing to replace an existing asset")
        dst.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(render/name,dst)
    with tempfile.TemporaryDirectory() as tmp:
        payload = Path(tmp)/"episode.json"
        save(payload,rec)
        run("node","tools/papers/build.cjs","--add",payload,cwd=out)
    run("node","tools/papers/build.cjs","--check",cwd=out)
    run("node","tools/papers/test.cjs",cwd=out)
    run("node","tools/site/build.cjs",cwd=out)
    run("node","tools/site/test.cjs",cwd=out)
    after = read(out/"papers/episodes.json")["episodes"]
    if after[:-1] != source["episodes"] or after[-1] != rec:
        raise p.Failure("Catalog changes other than the new episode")
    paths = run("git","ls-files","-m","-o","--exclude-standard",cwd=out,capture=True).splitlines()
    if not paths or any(not x.startswith("papers/") for x in paths):
        raise p.Failure("Generated patch includes a non-paper change")
    return sorted(set(paths))

def settings():
    cfg = read(Path(p.required("PAPER_CONFIG")))
    for label in ("owner","repo","branch"):
        pattern = r"[A-Za-z0-9_][A-Za-z0-9_.-]*" if label=="repo" else r"[A-Za-z0-9_-]+"
        if not isinstance(cfg.get(label),str) or not re.fullmatch(pattern,cfg[label]):
            raise p.Failure("Invalid publish configuration: "+label)
    p.require_file_id(cfg["drive_folder"])
    scope = cfg.get("permitted_release_slugs")
    if scope is not None and (
        not isinstance(scope,list) or not scope
        or any(not isinstance(x,str) or not SLUG.fullmatch(x) for x in scope)
        or len(set(scope)) != len(scope)
    ):
        raise p.Failure("Invalid explicit release scope")
    site = urlsplit(cfg["site"])
    if site.scheme!="https" or not site.hostname or site.username or site.password or site.query or site.fragment:
        raise p.Failure("Invalid HTTPS Pages URL")
    return cfg

def github_publish(cfg, token, work, changed, slug=None):
    base = f"/repos/{cfg['owner']}/{cfg['repo']}"
    ref = "/git/ref/heads/"+cfg["branch"]
    local = run("git","rev-parse","HEAD",cwd=work,capture=True)
    gh = lambda path,**kw:p.github(base+path,token,**kw)
    if gh(ref)["object"]["sha"]!=local:
        raise p.Failure("Remote moved. Refresh the clean checkout; no site write attempted.")
    before=set(run("git","ls-tree","-r","--name-only","HEAD","--","papers",cwd=work,capture=True).splitlines())
    payload=validate_payload(work,changed,slug,before,(*configured_patterns(),token.encode()))
    old = gh("/git/commits/"+local)
    tree = github_tree_entries(gh,payload)
    new_tree = gh("/git/trees",method="POST",data={"base_tree":old["tree"]["sha"],"tree":tree},allowed=(201,))["sha"]
    commit = gh("/git/commits",method="POST",data={"message":"Publish one verified Paper Channel episode","tree":new_tree,"parents":[local]},allowed=(201,))["sha"]
    return commit, base + "/git/refs/heads/" + cfg["branch"]

def github_tree_entries(gh, payload):
    """Inline round-trip-safe text in one tree request; binary uses Git blobs."""
    rows = []
    for name,data in payload.items():
        if name.endswith((".html",".json",".xml",".txt")):
            rows.append({"path":name,"mode":"100644","type":"blob","content":data.decode("utf-8")})
        else:
            blob=gh("/git/blobs",method="POST",data={"content":base64.b64encode(data).decode(),"encoding":"base64"},allowed=(201,))
            rows.append({"path":name,"mode":"100644","type":"blob","sha":blob["sha"]})
    return rows

def playback_receipt(report, ident, result):
    rec = read(report)
    if not (rec.get("file_id")==ident and rec.get("media_sha256")==result["sha256"]
            and rec.get("signed_out_playback") is True and rec.get("evidence_reference")):
        raise p.Failure("Need the actual signed-out playback evidence for this exact Drive file and media SHA")

def verify_live(cfg, slug, ident, commit):
    token = p.app_token(cfg["owner"]+"/"+cfg["repo"],read_actions=True)
    base = f"/repos/{cfg['owner']}/{cfg['repo']}"
    q = urlencode({"head_sha":commit,"per_page":30})
    deadline = time.monotonic()+600
    while time.monotonic()<deadline:
        rows = p.github(base+"/actions/workflows/pages-deploy.yml/runs?"+q,token)["workflow_runs"]
        matching = [x for x in rows if x["head_sha"]==commit]
        if matching and matching[0].get("conclusion") not in (None,"success"):
            raise p.Failure("Pages deployment failed for this exact commit; inspect Actions")
        if matching and matching[0].get("conclusion")=="success":
            up = cfg["site"].rstrip("/")+"/papers/"+slug+"/"
            code,_,body = p.call(up+"?build="+commit,headers={"Accept":"text/html"},allowed=(200,404))
            text = body.decode(errors="replace")
            if code==200 and f"/file/d/{ident}/preview" in text and 'href="transcript.txt"' in text:
                transcript = p.call(up+"transcript.txt?build="+commit,allowed=(200,404))
                if transcript[0]==200 and b"Credits and disclosure" in transcript[2]:
                    return {"url":up,"actions_run_id":matching[0]["id"],"commit":commit}
        time.sleep(15)
    raise p.Failure("Exact Pages deploy or live record not yet verified. Re-run verify-live, not publish.")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command",choices=("render","verify","archive","stage","preflight","upload","publish","verify-live"))
    for name in ("storyboard","render-root","rendered","meta","repo","out","state","playback-report"):
        ap.add_argument("--"+name,type=Path)
    ap.add_argument("--reuse-audio",action="store_true")
    ap.add_argument("--apply",action="store_true",help="Explicitly opt into remote writes; disabled until configured")
    ap.add_argument("--accept-verified-download",action="store_true",
                    help="Only for an explicitly approved release: verify anonymous MP4 and transcript downloads instead of claiming playback")
    a = ap.parse_args()
    def need(*names):
        for name in names:
            if getattr(a,name) is None:
                ap.error("Missing --"+name.replace("_","-"))
    if a.command=="render":
        need("storyboard","render_root")
        src = a.storyboard.resolve()
        root = a.render_root.resolve()
        root.mkdir(parents=True,exist_ok=True)
        name = src.parent.name if src.stem=="episode" else src.stem
        with (root/(name+".lock")).open("a") as fd:
            fcntl.flock(fd,fcntl.LOCK_EX)
            flags = [] if a.reuse_audio else ["--synthesize"]
            run(sys.executable,HERE/"runtime/batch.py",src,"--render-workers","1","--output-root",root,*flags)
            run(sys.executable,HERE/"runtime/check_audio.py",root/name)
        return
    if a.command=="preflight":
        cfg = settings()
        if os.environ.get("PAPER_CREDENTIAL_DIR"):
            verify_publisher(cfg)
        p.drive_root(p.drive_token(),cfg["drive_folder"])
        repo=cfg["owner"]+"/"+cfg["repo"]
        tok=p.app_token(repo,read_actions=True)
        branch=p.github(f"/repos/{repo}/git/ref/heads/{cfg['branch']}",tok)["object"]["sha"]
        workflow=p.github(f"/repos/{repo}/actions/workflows/pages-deploy.yml",tok)
        if workflow.get("state")!="active":
            raise p.Failure("Pages deployment workflow is not active")
        print(json.dumps({"drive_parent_verified":True,"repo_head":branch,"pages_workflow_active":True,"remote_writes":False}))
        return
    need("rendered")
    result = checked(a.rendered)
    if a.command=="verify":
        print(json.dumps(result));return
    if a.command=="archive":
        need("storyboard","out")
        src=a.storyboard.resolve()
        out=a.out.resolve()
        render=a.rendered.resolve()
        raw=read(src)
        if raw["title"] != (render/"transcript.txt").read_text().splitlines()[0]:
            raise p.Failure("Archive storyboard and rendered title do not match")
        build_date=dt.date.fromisoformat(raw["briefingDate"]).isoformat()
        if not re.fullmatch(r"[a-zA-Z0-9.-]+",render.name) or render.name in (".",".."):
            raise p.Failure("Invalid rendered episode directory name")
        out.mkdir(mode=0o700,parents=True,exist_ok=True)
        dest=out/(render.name+"-"+build_date+"-private.zip")
        with (out/(render.name+".archive.lock")).open("a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            if not dest.exists():
                run(sys.executable,HERE/"runtime/package_release.py",src,render,out)
            with zipfile.ZipFile(dest) as z:
                member=render.name+"/deliverables/briefing.mp4"
                if z.testzip() is not None:
                    raise p.Failure("Private archive CRC check failed")
                import hashlib
                with z.open(member) as f:
                    if hashlib.file_digest(f,"sha256").hexdigest()!=result["sha256"]:
                        raise p.Failure("Existing private archive belongs to a different render")
            print(json.dumps({"private_archive_sha256":p.file_digest(dest),"bytes":dest.stat().st_size}))
        return
    need("meta")
    if a.command=="stage":
        need("repo","out")
        rec = episode(a.meta,a.rendered,result,FAKE)
        changed = stage(a.repo.resolve(),a.out.resolve(),rec,a.rendered)
        print(json.dumps({"mode":"local-only","files":changed}));return
    need("state")
    cfg = settings()
    if os.environ.get("PAPER_CREDENTIAL_DIR"):
        verify_publisher(cfg)
    rec = episode(a.meta,a.rendered,result,FAKE)
    scope = cfg.get("permitted_release_slugs")
    if scope is not None and rec["id"] not in scope:
        raise p.Failure("Episode is outside this release scope")
    statefile = a.state.resolve()
    if a.repo is not None and statefile.is_relative_to(a.repo.resolve()):
        raise p.Failure("Publication state cannot be inside the Git repo")
    statefile.parent.mkdir(parents=True,exist_ok=True)
    with statefile.with_suffix(".lock").open("a") as gate:
        fcntl.flock(gate,fcntl.LOCK_EX|fcntl.LOCK_NB)
        identity = {"slug":rec["id"],"artifacts":result,"metadata_sha256":p.file_digest(a.meta),
                    "target":cfg}
        state = read(statefile) if statefile.exists() else {"identity":identity}
        if state["identity"]!=identity:
            raise p.Failure("State belongs to different artifacts or configuration")
        def record(**kw):
            state.update(kw)
            save(statefile,state)
        if a.command in ("upload","publish") and not (a.apply and cfg.get("remote_writes_enabled") is True):
            raise p.Failure("Remote writes disabled; local staging is available")
        if a.command=="upload":
            markers=configured_patterns()
            for filename in ("briefing.mp4","transcript.txt"):
                scan_media(a.rendered/filename,markers)
            token = p.drive_token()
            p.drive_root(token,cfg["drive_folder"])
            def reserve_date(found):
                current = state.get("date_folder_id")
                if found and current and found!=current:
                    raise p.Failure("Dated folder differs from the reserved state; reconcile before retrying")
                ident = found or current
                if not ident:
                    ident=p.google(p.DRIVE+"/files/generateIds?count=1&space=drive",token)["ids"][0]
                record(date_folder_id=p.require_file_id(ident))
                return ident
            folder=p.drive_date_folder(token,cfg["drive_folder"],rec["published"],reserve_date)
            for key in ("drive_id","transcript_id"):
                if key not in state:
                    ids=p.google(p.DRIVE+"/files/generateIds?count=1&space=drive",token)
                    record(**{key:p.require_file_id(ids["ids"][0])})
            val = p.drive_upload(token,folder,a.rendered/"briefing.mp4",state["drive_id"],result["sha256"],rec["id"]+".mp4")
            txt = p.drive_upload(token,folder,a.rendered/"transcript.txt",state["transcript_id"],
                                 result["transcript.txt"],rec["id"]+".txt","text/plain")
            record(upload_verified=True)
            print(json.dumps({"file_id":val["id"],"transcript_id":txt["id"],
                              "preview":"https://drive.google.com/file/d/"+val["id"]+"/preview"}))
        elif a.command=="publish":
            need("repo","out")
            if not state.get("upload_verified"):
                raise p.Failure("No verified upload receipt")
            if a.accept_verified_download:
                if a.playback_report or not isinstance(scope,list) or rec["id"] not in scope:
                    raise p.Failure("Download-only verification requires an explicitly scoped release")
                for key, file, sha in (("drive_id","briefing.mp4",result["sha256"]),
                                       ("transcript_id","transcript.txt",result["transcript.txt"])):
                    p.verify_public_download(state[key],sha,(a.rendered/file).stat().st_size)
                record(delivery_verification="anonymous_downloads_verified_playback_unverified")
            else:
                need("playback_report")
                playback_receipt(a.playback_report,state["drive_id"],result)
                record(delivery_verification="signed_out_playback_verified")
            tok = p.app_token(cfg["owner"]+"/"+cfg["repo"],write=True)
            if state.get("commit"):
                commit,ref = state["commit"],state["ref"]
            else:
                base=f"/repos/{cfg['owner']}/{cfg['repo']}/git/ref/heads/{cfg['branch']}"
                local=run("git","rev-parse","HEAD",cwd=a.repo,capture=True)
                if p.github(base,tok)["object"]["sha"] != local:
                    raise p.Failure("Publisher checkout differs from the approved upstream branch; no build or write attempted")
                rec = episode(a.meta,a.rendered,result,state["drive_id"])
                rec["public_txt_id"]=p.require_file_id(state["transcript_id"])
                changes = stage(a.repo.resolve(),a.out.resolve(),rec,a.rendered)
                if not changes:
                    raise p.Failure("Exact episode already present; reconcile with its real deploy commit")
                commit,ref = github_publish(cfg,tok,a.out,changes,rec["id"])
                record(commit=commit,ref=ref,base=run("git","rev-parse","HEAD",cwd=a.out,capture=True))
            head = p.github(ref.replace("/git/refs/","/git/ref/"),tok)["object"]["sha"]
            if head!=commit:
                if head!=state["base"]:
                    raise p.Failure("Remote head differs. Reconcile before attempting a ref update.")
                p.github(ref,tok,method="PATCH",data={"sha":commit,"force":False})
            head = p.github(ref.replace("/git/refs/","/git/ref/"),tok)["object"]["sha"]
            if head!=commit:
                raise p.Failure("GitHub ref update not verified")
            record(ref_verified=True)
            print(commit)
        elif a.command=="verify-live":
            if not state.get("ref_verified"):
                raise p.Failure("No verified publishing receipt")
            val = verify_live(cfg,rec["id"],state["drive_id"],state["commit"])
            record(live_page_verified=val)
            print(json.dumps(val))

if __name__=="__main__":
    try:
        main()
    except (p.Failure, CredentialError, OSError, subprocess.CalledProcessError,ValueError,KeyError) as exc:
        # Do not echo exception request URLs, responses, or arbitrary values.
        print(str(exc) if isinstance(exc,(p.Failure,CredentialError)) else "Pipeline stopped: "+type(exc).__name__,file=sys.stderr)
        sys.exit(1)
