"""Direct Drive and GitHub APIs. No connector/session cookies."""
import base64
import hashlib
import json
import os
import re
import subprocess
import time
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
from credential_files import read_credential

DRIVE = "https://www.googleapis.com/drive/v3"
UPLOAD = "https://www.googleapis.com/upload/drive/v3"
GITHUB = "https://api.github.com"
ID = re.compile(r"[A-Za-z0-9_-]+\Z")

class Failure(RuntimeError):
    pass

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def call(url, method="GET", token=None, headers=None, data=None, allowed=(200,)):
    h = {"Accept": "application/json", **(headers or {})}
    if token:
        h["Authorization"] = "Bearer " + token
    if isinstance(data, dict):
        data = json.dumps(data).encode()
        h["Content-Type"] = "application/json"
    try:
        response = build_opener(NoRedirect()).open(Request(url, data=data, headers=h, method=method), timeout=90)
    except HTTPError as exc:
        response = exc
    with response:
        if response.code not in allowed:
            raise Failure(f"{method} {urlsplit(url).hostname}: HTTP {response.code}; verify/reconcile before retrying")
        return response.code, response.headers, response.read()

def api(url, **kw):
    raw = call(url, **kw)[2]
    return json.loads(raw) if raw else {}

def required(name):
    val = os.environ.get(name)
    if not val:
        raise Failure("Missing injected secret/config: " + name)
    return val

def secret(name, env):
    if os.environ.get("PAPER_CREDENTIAL_DIR"):
        return read_credential(name).decode().strip()
    return required(env)

def drive_token():
    body = urlencode({"grant_type": "refresh_token", "client_id": secret("google_client_id","PAPER_GOOGLE_CLIENT_ID"),
                      "client_secret": secret("google_client_secret","PAPER_GOOGLE_CLIENT_SECRET"),
                      "refresh_token": secret("google_refresh_token","PAPER_GOOGLE_REFRESH_TOKEN")}).encode()
    return api("https://oauth2.googleapis.com/token", method="POST", data=body,
               headers={"Content-Type": "application/x-www-form-urlencoded"})["access_token"]

def google(url, token, **kw):
    return api(url, token=token, **kw)

def file_digest(path, algorithm="sha256"):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, algorithm).hexdigest()

def require_file_id(val):
    if not isinstance(val, str) or not ID.fullmatch(val):
        raise Failure("Invalid provider identifier")
    return val

class DriveDownloadRedirect(HTTPRedirectHandler):
    """Anonymous downloads may redirect, but never to an arbitrary origin."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if target.scheme != "https" or target.netloc not in (
            "drive.google.com", "drive.usercontent.google.com"
        ):
            raise Failure("Unexpected anonymous Drive download origin")
        return super().redirect_request(req, fp, code, msg, headers, newurl)

def verify_public_download(ident, expected_sha, expected_size):
    """Require exact bytes without a token, cookies, or a browser login."""
    ident = require_file_id(ident)
    url = "https://drive.google.com/uc?" + urlencode({"export":"download","id":ident})
    try:
        with build_opener(DriveDownloadRedirect()).open(Request(url), timeout=60) as response:
            if response.status != 200 or response.headers.get_content_type() == "text/html":
                raise Failure("Anonymous Drive download does not return the published file")
            digest = hashlib.sha256()
            total = 0
            while (part := response.read(1024*1024)):
                total += len(part)
                if total > expected_size:
                    raise Failure("Anonymous Drive download is larger than the verified file")
                digest.update(part)
    except HTTPError as exc:
        raise Failure(f"Anonymous Drive download: HTTP {exc.code}") from None
    if total != expected_size or digest.hexdigest() != expected_sha:
        raise Failure("Anonymous Drive download does not match the verified bytes")

def drive_info(token, ident):
    ident = require_file_id(ident)
    status, _, body = call(f"{DRIVE}/files/{ident}?fields=id,name,parents,size,sha256Checksum,md5Checksum,trashed,videoMediaMetadata,webViewLink",
                           token=token, allowed=(200, 404))
    return json.loads(body) if status == 200 else None

def drive_upload(token, folder, path, ident, sha, name, mime_type="video/mp4"):
    """Server-generated target ID is saved before upload. Restart checks same ID."""
    existing = drive_info(token, ident)
    if not existing:
        _, headers, _ = call(UPLOAD + "/files?uploadType=resumable", method="POST", token=token,
                             headers={"X-Upload-Content-Type":mime_type,"X-Upload-Content-Length":str(path.stat().st_size)},
                             data={"id":ident,"name":name,"parents":[folder],"mimeType":mime_type},allowed=(200,201,409))
        location = headers.get("Location")
        if location:
            target = urlsplit(location)
            if target.scheme != "https" or target.netloc not in ("www.googleapis.com","upload.googleapis.com"):
                raise Failure("Unexpected Drive resumable upload host")
            size = path.stat().st_size
            chunk_size = 8 * 1024 * 1024
            with path.open("rb") as src:
                at = 0
                while at < size:
                    part = src.read(min(chunk_size,size-at))
                    end = at+len(part)-1
                    code, h, _ = call(location,method="PUT",token=token,data=part,allowed=(200,201,308),
                                      headers={"Content-Type":mime_type,"Content-Range":f"bytes {at}-{end}/{size}"})
                    if code == 308 and h.get("Range") != f"bytes=0-{end}":
                        raise Failure("Drive acknowledged a partial chunk; reconcile the reserved file ID before retry")
                    if (code == 308) != (end+1 < size):
                        raise Failure("Unexpected Drive upload completion state")
                    at = end+1
        existing = drive_info(token, ident)
    if not existing or existing.get("trashed") or folder not in existing.get("parents",[]):
        raise Failure("Drive could not verify the reserved ID in the configured folder")
    digest_ok = (existing.get("sha256Checksum") == sha if existing.get("sha256Checksum")
                 else existing.get("md5Checksum") == file_digest(path,"md5"))
    if not digest_ok or str(existing.get("size")) != str(path.stat().st_size):
        raise Failure("Drive checksum/size mismatch; no site update")
    return existing

def drive_root(token, folder):
    out = google(DRIVE+"/files/"+require_file_id(folder)+
                 "?fields=id,mimeType,trashed,capabilities(canAddChildren)",token)
    if out.get("id")!=folder or out.get("trashed") or out.get("mimeType")!="application/vnd.google-apps.folder":
        raise Failure("Configured Drive destination is not an accessible active folder")
    if out.get("capabilities",{}).get("canAddChildren") is not True:
        raise Failure("OAuth account cannot add files to the configured folder")
    perms = google(DRIVE+"/files/"+folder+"/permissions?fields=nextPageToken,permissions(type,role)&pageSize=100",token)
    if not any(o.get("type")=="anyone" and o.get("role")=="reader" for o in perms.get("permissions",[])):
        raise Failure("Configured video destination was not confirmed as Anyone with link / Viewer")
    return out

def drive_date_folder(token, parent, date, reserve):
    # Limit the query to a known folder ID and a strict calendar-date string.
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}",date):
        raise Failure("Invalid dated Drive folder label")
    query = f"'{require_file_id(parent)}' in parents and name = '{date}' and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
    args = urlencode({"q":query,"fields":"nextPageToken,files(id,parents,capabilities(canAddChildren))","pageSize":"20"})
    data = google(DRIVE+"/files?"+args,token)
    rows = data.get("files",[])
    if len(rows)>1 or data.get("nextPageToken"):
        raise Failure("Multiple dated folders exist; reconcile without creating another")
    if rows:
        val = rows[0]
        if val.get("capabilities",{}).get("canAddChildren") is not True:
            raise Failure("Cannot use existing dated folder")
        ident = require_file_id(val["id"])
        reserve(ident)
        return ident
    ident = reserve(None)
    url = DRIVE+"/files?fields=id,parents"
    code,_,body = call(url,token=token,method="POST",allowed=(200,201,409),
                       data={"id":ident,"name":date,"parents":[parent],"mimeType":"application/vnd.google-apps.folder"})
    if code==409:
        info = drive_info(token,ident)
    else:
        info = json.loads(body)
    if not info or info.get("id")!=ident or parent not in info.get("parents",[]) or info.get("trashed"):
        raise Failure("Dated folder creation not reconciled")
    return ident

def b64(value):
    return base64.urlsafe_b64encode(value).rstrip(b"=")

def app_token(repo, write=False, read_actions=False):
    app_id = secret("github_app_id","PAPER_GITHUB_APP_ID")
    installation = secret("github_installation_id","PAPER_GITHUB_INSTALLATION_ID")
    if not installation.isdigit() or not app_id.isdigit():
        raise Failure("GitHub App and installation IDs must be numeric")
    now = int(time.time())
    msg = b64(b'{"alg":"RS256","typ":"JWT"}') + b"." + b64(json.dumps({"iat":now-60,"exp":now+540,"iss":app_id}).encode())
    if os.environ.get("PAPER_CREDENTIAL_DIR"):
        # Pass the already-validated bytes as an anonymous descriptor, not a command argument.
        fd = os.memfd_create("paper-app-key",os.MFD_CLOEXEC)
        try:
            with os.fdopen(os.dup(fd),"wb") as stream:
                stream.write(read_credential("github_private_key.pem"))
            os.lseek(fd,0,os.SEEK_SET)
            p = subprocess.run(["openssl","dgst","-sha256","-sign",f"/proc/self/fd/{fd}"],
                               input=msg,capture_output=True,pass_fds=(fd,))
        finally:
            os.close(fd)
    else:
        key_path = required("PAPER_GITHUB_PRIVATE_KEY_FILE")
        p = subprocess.run(["openssl","dgst","-sha256","-sign",key_path],input=msg,capture_output=True)
    if p.returncode:
        raise Failure("GitHub App signing failed; check the mounted key")
    jwt = (msg + b"." + b64(p.stdout)).decode()
    rights = {"contents":"write" if write else "read"}
    if read_actions:
        rights["actions"] = "read"
    return github(f"/app/installations/{installation}/access_tokens",jwt,method="POST",
                  data={"repositories":[repo.split("/")[1]],"permissions":rights},allowed=(201,))["token"]

def github(path, token, **kw):
    return api(GITHUB+path,token=token,headers={"X-GitHub-Api-Version":"2022-11-28"},**kw)
