#!/usr/bin/env python3
"""Loopback-only Google Picker for authorizing the already approved video folder."""
import argparse
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import time
from urllib.parse import urlencode
from urllib.request import Request,urlopen
from urllib.error import HTTPError
import webbrowser

SCOPE="https://www.googleapis.com/auth/drive.file"
ORIGIN="http://127.0.0.1:8591"

def command():
    p=argparse.ArgumentParser()
    p.add_argument("--credential-dir",type=Path,required=True)
    p.add_argument("--folder-id",required=True,help="Use the exact approved ID from private publisher configuration.")
    a=p.parse_args()
    folder=a.folder_id
    if not re.fullmatch(r"[A-Za-z0-9_-]+",folder):
        p.error("Invalid approved folder ID")
    params={"grant_type":"refresh_token"}
    for key in ("client_id","client_secret","refresh_token"):
        path=a.credential_dir/("google_"+key)
        if path.is_symlink() or not path.is_file() or (path.stat().st_mode&0o077):
            raise RuntimeError("OAuth credentials must already be stored owner-only")
        params[key]=path.read_text().strip()
    project=params["client_id"].split("-",1)[0]
    if not project.isdigit():
        raise RuntimeError("Unable to verify Google project number")
    url="https://oauth2.googleapis.com/token"
    with urlopen(Request(url,data=urlencode(params).encode()),timeout=25) as r:
        auth=json.load(r)
    if auth.get("scope")!=SCOPE:
        raise RuntimeError("Expected exactly Drive per-file authorization")
    tok=auth["access_token"]
    nonce=secrets.token_urlsafe(24)
    route="/"+secrets.token_urlsafe(24)
    outcome={}
    js=r'''
let picker;
function start() {
 const key=document.querySelector("#key").value.trim();
 if(!/^AIza[A-Za-z0-9_-]{20,}$/.test(key)){show("Paste the restricted Google Picker key.");return;}
 document.querySelector("#key").value="";
 function result(data) {
  if(data[google.picker.Response.ACTION]===google.picker.Action.PICKED){
    const ds=data[google.picker.Response.DOCUMENTS]||[];
    const id=ds.length===1?ds[0][google.picker.Document.ID]:"";
    fetch(ROUTE,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({id})})
       .then(res=>show(res.ok?"Target selected. Return to Dot.":"Only Research Videos – Public Library is allowed."));
  } else if(data[google.picker.Response.ACTION]===google.picker.Action.CANCEL){show("Canceled. You can reopen the folder picker.");}
 }
 gapi.load("picker",()=>{
   try {
     const view=new google.picker.DocsView(google.picker.ViewId.FOLDERS)
       .setIncludeFolders(true).setSelectFolderEnabled(true).setMode(google.picker.DocsViewMode.LIST);
     picker=new google.picker.PickerBuilder()
       .addView(view).setOAuthToken(TOKEN).setDeveloperKey(key).setAppId(PROJECT)
       .setOrigin(location.origin).setTitle("Select Research Videos – Public Library only")
       .setCallback(result).build(); picker.setVisible(true);
   } catch(e) {show("Google Picker did not initialize. Check the API and key restrictions.");}
 });
}
function show(v){document.querySelector("#status").textContent=v;}
document.querySelector("#start").addEventListener("click",start);
'''
    config=f"const TOKEN={json.dumps(tok)}, PROJECT={json.dumps(project)}, ROUTE={json.dumps(route)};"
    page=f'''<!DOCTYPE html><meta charset=utf-8><title>Paper Channel — select Drive folder</title>
    <h1>Paper Channel folder authorization</h1><p>Select only Research Videos – Public Library. This does not upload or change public sharing.</p>
    <label>Temporary Google Picker key <input id=key type=password autocomplete=off></label>
    <button id=start>Open folder picker</button><p id=status role=status></p>
    <script src="https://apis.google.com/js/api.js"></script><script nonce="{nonce}">{config}{js}</script>'''.encode()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def response(self,status,content=b""):
            self.send_response(status)
            self.send_header("Content-Type","text/html; charset=utf-8")
            self.send_header("Cache-Control","no-store")
            self.send_header("Referrer-Policy","strict-origin")
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("Content-Security-Policy",
              f"default-src 'none'; script-src 'nonce-{nonce}' https://apis.google.com https://www.gstatic.com; "
              "frame-src https://docs.google.com https://accounts.google.com; "
              "connect-src 'self' https://apis.google.com https://www.googleapis.com https://docs.google.com; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(content)
        def do_GET(self):
            if self.headers.get("Host")!="127.0.0.1:8591" or self.path!=route:
                return self.response(404)
            self.response(200,page)
        def do_POST(self):
            if (self.headers.get("Origin")!=ORIGIN or self.headers.get("Host")!="127.0.0.1:8591"
                or self.path!=route or not 0<int(self.headers.get("Content-Length","0"))<500):
                return self.response(400)
            data=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if data.get("id")!=folder:
                print("Picker returned a different folder; do not use it.",flush=True)
                return self.response(400)
            outcome["selected"]=True
            self.response(200)
    with HTTPServer(("127.0.0.1",8591),Handler) as srv:
        srv.timeout=2
        webbrowser.open(ORIGIN+route)
        until=time.monotonic()+360
        while not outcome.get("selected") and time.monotonic()<until:
            srv.handle_request()
    if not outcome.get("selected"):
        raise RuntimeError("No selection was verified.")
    req=Request("https://www.googleapis.com/drive/v3/files/"+folder+"?fields=id,mimeType,capabilities(canAddChildren)",
                headers={"Authorization":"Bearer "+tok})
    for _ in range(5):
        try:
            with urlopen(req,timeout=12) as r: data=json.load(r)
            if data.get("id")==folder and data.get("mimeType")=="application/vnd.google-apps.folder" and data.get("capabilities",{}).get("canAddChildren") is True:
                print("Exact folder is now API-visible and writable. No files uploaded.")
                return
            break
        except HTTPError as e:
            if e.code!=404: break
            time.sleep(1)
    raise RuntimeError("Google did not verify write access to the selected folder.")

if __name__=="__main__":
    try:command()
    except (RuntimeError,OSError,ValueError,KeyError):
        print("Drive Picker setup stopped; no upload or sharing change was made.")
        raise SystemExit(1)
