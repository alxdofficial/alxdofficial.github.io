"""Private publisher-only file loading. Does not establish OS isolation."""
import os
import stat
from pathlib import Path

class CredentialError(RuntimeError):
    pass

NAMES = frozenset({"google_client_id","google_client_secret","google_refresh_token",
                   "github_app_id","github_installation_id","github_private_key.pem"})

def read_credential(name):
    if name not in NAMES:
        raise CredentialError("Unsupported credential name")
    location = os.environ.get("PAPER_CREDENTIAL_DIR")
    if not location:
        raise CredentialError("Set PAPER_CREDENTIAL_DIR in the isolated publisher")
    directory = Path(location)
    if not directory.is_absolute() or ".." in directory.parts or directory == Path("/"):
        raise CredentialError("Use an absolute, non-shared credential directory")
    local_dot = (len(directory.parts)>=6 and directory.parts[:3]==("/", "workspace", "scratch")
                 and directory.parts[4]==".paper-publisher")
    if directory.is_relative_to("/tmp") or (directory.is_relative_to("/workspace") and not local_dot):
        raise CredentialError("Use the Dot owner-private area, never shared workspace, a checkout, or temporary scratch")
    for parent in (directory, *directory.parents):
        git=parent/".git"
        if git.is_file() or (git/"HEAD").is_file():
            raise CredentialError("Credential directory cannot be inside a Git checkout")
    return _read_protected(directory,name)

def _read_protected(directory, name):
    uid = os.geteuid()
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open(directory.anchor,flags)
    try:
        for part in directory.parts[1:]:
            child = os.open(part,flags,dir_fd=fd)
            os.close(fd)
            fd = child
            st = os.fstat(fd)
            if st.st_uid not in (0,uid) or stat.S_IMODE(st.st_mode) & 0o022:
                raise CredentialError("Credential path has an untrusted or writable ancestor")
        st = os.fstat(fd)
        if st.st_uid!=uid or stat.S_IMODE(st.st_mode)!=0o700:
            raise CredentialError("Credential directory must be publisher-owned with mode 0700")
        f = os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC,dir_fd=fd)
        with os.fdopen(f,"rb") as stream:
            st = os.fstat(stream.fileno())
            if (not stat.S_ISREG(st.st_mode) or st.st_uid!=uid or
                stat.S_IMODE(st.st_mode) not in (0o400,0o600) or st.st_nlink!=1 or
                not 0 < st.st_size <= 16384):
                raise CredentialError("Credential must be an owner-only regular file (0400 or 0600)")
            value = stream.read(16385)
            if len(value) != st.st_size or not value.strip():
                raise CredentialError("Credential changed during read or is empty")
            return value
    finally:
        os.close(fd)

def verify_publisher(config):
    credentials = config.get("credential_files")
    if not isinstance(credentials,dict):
        raise CredentialError("Credential-file policy is missing")
    mode = credentials.get("mode","dedicated-user")
    publisher,worker = credentials.get("publisher_uid"),credentials.get("worker_uid")
    if (type(publisher) is not int or publisher<=0 or publisher!=os.geteuid()
        or os.getuid()!=os.geteuid()):
        raise CredentialError("Publisher UID does not match the configured non-root owner")
    if mode=="dedicated-user":
        if type(worker) is not int or worker<=0 or publisher==worker:
            raise CredentialError("Publisher must be a distinct, non-root OS user; shared UID is not isolated")
    elif mode=="dot-owner":
        if credentials.get("allow_same_owner_access") is not True:
            raise CredentialError("Dot owner-file mode requires an explicit shared-owner choice")
    else:
        raise CredentialError("Unrecognized credential-file mode")
    if config.get("publisher_code_pinned") is not True:
        raise CredentialError("Publisher must run reviewed, pinned code")
