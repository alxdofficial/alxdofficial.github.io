#!/usr/bin/env python3
"""One-time, offline credential handoff. Upload the encrypted CMS file only."""
import argparse
import base64
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

FILES = ("google_client_id","google_client_secret","google_refresh_token","github_app_id",
         "github_installation_id","github_private_key.pem")
LIMIT = 16384

def openssl(*args, data=None):
    p=subprocess.run(["openssl",*map(str,args)],input=data,capture_output=True,timeout=60)
    if p.returncode:
        raise ValueError("OpenSSL operation failed; OpenSSL 3 and the correct recipient are required.")
    return p.stdout

def fresh(path,data,mode):
    fd=os.open(path,os.O_WRONLY|os.O_NOFOLLOW|os.O_CREAT|os.O_EXCL,mode)
    with os.fdopen(fd,"wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())

def expect_private(path):
    if path.is_symlink() or not path.is_dir():
        raise ValueError("Recipient directory is missing or unsafe")
    f=path.stat()
    if f.st_uid!=os.geteuid() or stat.S_IMODE(f.st_mode)!=0o700:
        raise ValueError("Recipient directory must be owner-only (0700)")

def init(root,cert):
    if cert.exists():
        raise ValueError("Public certificate output already exists")
    root.mkdir(mode=0o700)
    expect_private(root)
    key=root/"handoff-private.pem"
    openssl("req","-x509","-newkey","rsa:3072","-nodes","-sha256","-days","14",
            "-subj","/CN=Paper Channel One-Time Credential Handoff",
            "-keyout",key,"-out",cert)
    key.chmod(0o600)
    print(openssl("x509","-noout","-fingerprint","-sha256","-in",cert).decode().strip())

def seal(source,cert,out):
    docs={}
    for name in FILES:
        path=source/name
        if not path.is_file() or path.is_symlink() or not 0<path.stat().st_size<=LIMIT:
            raise ValueError("Missing, unsafe, or oversized expected credential file: "+name)
        docs[name]=base64.b64encode(path.read_bytes()).decode()
    payload=json.dumps({"version":1,"files":docs},separators=(",",":")).encode()
    blob=openssl("cms","-encrypt","-binary","-aes-256-gcm","-outform","DER",cert,data=payload)
    fresh(out,blob,0o600)
    print("Encrypted bundle created. Share only the encrypted bundle, never the source files.")

def install(root,blob,slot):
    expect_private(root)
    if not re.fullmatch(r"credentials-[a-z0-9-]{1,35}",slot):
        raise ValueError("Invalid private credential slot")
    if blob.is_symlink() or not blob.is_file() or not 0<blob.stat().st_size<150000:
        raise ValueError("Unexpected encrypted file")
    key=root/"handoff-private.pem"
    key_state=key.lstat()
    if not stat.S_ISREG(key_state.st_mode) or key_state.st_uid!=os.geteuid() or stat.S_IMODE(key_state.st_mode)!=0o600:
        raise ValueError("Unknown or unsafe recipient key")
    out=openssl("cms","-decrypt","-binary","-inform","DER","-inkey",key,data=blob.read_bytes())
    def unique(pairs):
        d=dict(pairs)
        if len(d)!=len(pairs):
            raise ValueError("Duplicate field in sealed envelope")
        return d
    pkg=json.loads(out,object_pairs_hook=unique)
    if pkg.get("version")!=1 or set(pkg.get("files",{}))!=set(FILES):
        raise ValueError("Sealed bundle schema mismatch")
    contents={k:base64.b64decode(v,validate=True) for k,v in pkg["files"].items()}
    if any(not 0<len(x)<=LIMIT or not x.strip() or b"\x00" in x for x in contents.values()):
        raise ValueError("Invalid credential-file contents")
    if any(not contents[k].strip().isdigit() for k in ("github_app_id","github_installation_id")):
        raise ValueError("GitHub App and installation IDs must be numeric")
    if b"PRIVATE KEY-----" not in contents["github_private_key.pem"]:
        raise ValueError("Expected the GitHub App's private PEM")
    # Validate the whole bundle before any write. A collision never overwrites a slot.
    destination=root/slot
    destination.mkdir(mode=0o700)
    for k,v in contents.items():
        fresh(destination/k,v,0o600)
    print("Installed six files in a new private slot; no provider calls made.")

def main():
    os.umask(0o077)
    p=argparse.ArgumentParser()
    p.add_argument("action",choices=("init","seal","install"))
    for x in ("root","cert","source","bundle"):
        p.add_argument("--"+x,type=Path)
    p.add_argument("--slot",default="credentials-current")
    a=p.parse_args()
    if a.action=="init" and a.root and a.cert:
        init(a.root,a.cert)
    elif a.action=="seal" and a.source and a.cert and a.bundle:
        seal(a.source,a.cert,a.bundle)
    elif a.action=="install" and a.root and a.bundle:
        install(a.root,a.bundle,a.slot)
    else:
        p.error("init: --root --cert; seal: --source --cert --bundle; install: --root --bundle [--slot]")

if __name__=="__main__":
    try:
        main()
    except ValueError as exc:
        # Do not echo JSON parse errors or provider contents.
        message=str(exc) if type(exc) is ValueError else "Unexpected sealed bundle"
        print(message,file=sys.stderr); sys.exit(1)
    except (OSError,KeyError,TypeError,AttributeError,subprocess.TimeoutExpired):
        print("Credential handoff stopped; nothing was sent to a provider.",file=sys.stderr);sys.exit(1)
