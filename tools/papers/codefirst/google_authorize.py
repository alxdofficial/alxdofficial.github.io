#!/usr/bin/env python3
"""Authorize an installed Google OAuth client on the owner's computer (one time)."""
import argparse
import base64
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import secrets
import sys
import time
from urllib.parse import parse_qs,urlencode,urlsplit
from urllib.request import Request,urlopen
import webbrowser

SCOPE = "https://www.googleapis.com/auth/drive.file"

def save(dest,name,data):
    fd=os.open(dest/name,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,"w") as f:
        f.write(data+"\n")

def main():
    os.umask(0o077)
    p=argparse.ArgumentParser()
    p.add_argument("--desktop-client",required=True,type=Path)
    p.add_argument("--out",required=True,type=Path)
    a=p.parse_args()
    cfg=json.loads(a.desktop_client.read_text())["installed"]
    if any((a.out/k).exists() for k in ("google_client_id","google_client_secret","google_refresh_token")):
        raise ValueError("Use a new credential output directory or a directory with no Google files.")
    a.out.mkdir(parents=False,mode=0o700,exist_ok=True)
    if a.out.is_symlink() or (os.name=="posix" and a.out.stat().st_mode & 0o077):
        raise ValueError("Credential output folder must be owner-only (0700).")
    state=secrets.token_urlsafe(32)
    verifier=secrets.token_urlsafe(64)
    result={}
    class Loopback(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass
        def do_GET(self):
            url=urlsplit(self.path)
            q=parse_qs(url.query)
            valid=url.path=="/callback" and secrets.compare_digest(q.get("state",[""])[0],state)
            if valid:
                result["code"]=q.get("code",[""])[0]
            self.send_response(200 if valid else 400)
            self.send_header("Content-Type","text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Return to the credential setup terminal. You can close this tab." if valid else b"Invalid callback.")
    with HTTPServer(("127.0.0.1",0),Loopback) as server:
        server.timeout=3
        redirect=f"http://127.0.0.1:{server.server_port}/callback"
        challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        params={"client_id":cfg["client_id"],"response_type":"code","redirect_uri":redirect,"scope":SCOPE,
                "access_type":"offline","prompt":"consent","state":state,
                "code_challenge":challenge,"code_challenge_method":"S256"}
        url="https://accounts.google.com/o/oauth2/v2/auth?"+urlencode(params)
        if not webbrowser.open(url):
            print("If no browser opened, use this local sign-in URL:",url)
        end=time.monotonic()+180
        while "code" not in result and time.monotonic()<end:
            server.handle_request()
        if not result.get("code"):
            raise ValueError("Consent did not finish or was canceled.")
    exchange={"client_id":cfg["client_id"],"client_secret":cfg["client_secret"],"code":result["code"],
              "code_verifier":verifier,"redirect_uri":redirect,"grant_type":"authorization_code"}
    req=Request("https://oauth2.googleapis.com/token",data=urlencode(exchange).encode(),
                headers={"Content-Type":"application/x-www-form-urlencoded"})
    with urlopen(req,timeout=30) as response:
        token=json.load(response).get("refresh_token")
    if not token:
        raise ValueError("Google did not return a refresh token.")
    save(a.out,"google_client_id",cfg["client_id"])
    save(a.out,"google_client_secret",cfg["client_secret"])
    save(a.out,"google_refresh_token",token)
    print("Google authorization saved to three local files. Do not share them unencrypted.")

if __name__=="__main__":
    try:
        main()
    except (OSError,KeyError,ValueError,TypeError):
        print("Google setup stopped. Check the Desktop OAuth client, consent settings, and private output folder.",file=sys.stderr)
        sys.exit(1)
