"""Fail-closed public Git tree allowlist and leak detection."""
import os
import re
from pathlib import Path
from urllib.parse import quote
import base64
from credential_files import read_credential
import providers as p

GLOBAL = frozenset({"papers/index.html","papers/catalog.json","papers/episodes.json","papers/feed.xml","papers/sitemap.xml"})
SIGNATURES = re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----|ya29\.[A-Za-z0-9_-]{15,}|1//[A-Za-z0-9_-]{15,}|(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})|(?:GOCSPX-[A-Za-z0-9_-]{12,})|(?i:refresh[_ -]?token|client[_ -]?secret|private[_ -]?key)\s*[\"']?\s*[:=]\s*[\"'][A-Za-z0-9_/-]{12,}")
HTML = re.compile(r"papers/[a-z0-9]+(?:-[a-z0-9]+)*/index\.html\Z")

def configured_patterns():
    names=(("PAPER_GOOGLE_CLIENT_SECRET","google_client_secret"),
           ("PAPER_GOOGLE_REFRESH_TOKEN","google_refresh_token"),
           ("PAPER_GITHUB_PRIVATE_KEY_FILE","github_private_key.pem"))
    secrets=[]
    for env,f in names:
        if os.environ.get("PAPER_CREDENTIAL_DIR"):
            val=read_credential(f).strip()
        elif env.endswith("_FILE") and os.environ.get(env):
            val=Path(os.environ[env]).read_bytes().strip()
        else:
            val=os.environ.get(env,"").encode().strip()
        if len(val)>=12:
            secrets.extend([val,quote(val).encode(),base64.b64encode(val)])
    return tuple(secrets)

def check_content(data, markers=()):
    if SIGNATURES.search(data) or any(isinstance(x,bytes) and len(x)>=12 and x in data for x in markers):
        raise p.Failure("Possible credential detected in public payload; nothing sent")

def scan_media(path, markers=()):
    keep=max([512,*[len(x) for x in markers]])
    with path.open("rb") as stream:
        tail=b""
        while (part:=stream.read(1024*1024)):
            data=tail+part
            check_content(data,markers)
            tail=data[-keep:]

def validate_payload(root, changed, slug, previous, extras=()):
    """Validate all selected bytes before constructing even one remote Git blob."""
    explicit={f"papers/{slug}/index.html",f"papers/{slug}/transcript.txt",f"papers/assets/{slug}.jpg"}
    if not changed or len(changed)!=len(set(changed)):
        raise p.Failure("Empty or duplicate Git publishing payload")
    if not explicit.issubset(set(changed)) or "papers/episodes.json" not in changed:
        raise p.Failure("Public payload does not include the exact new episode assets and catalog")
    marker=tuple(x for x in extras if isinstance(x,bytes) and len(x)>=12)
    payload={}
    for rel in changed:
        if not (rel in explicit or rel in GLOBAL or (rel in previous and HTML.fullmatch(rel))):
            raise p.Failure("Unexpected file in public publishing payload")
        file=root/rel
        node=file
        while node!=root:
            if node.is_symlink():
                raise p.Failure("Symlink in publishing payload")
            node=node.parent
        if not file.is_file() or file.stat().st_size>8*1024*1024:
            raise p.Failure("Missing or oversized public file")
        data=file.read_bytes()
        check_content(data, marker)
        payload[rel]=data
    return payload
