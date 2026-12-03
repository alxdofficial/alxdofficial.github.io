import os
import tempfile
import unittest
from pathlib import Path
from public_payload import validate_payload, scan_media
from credential_files import verify_publisher,CredentialError
from providers import Failure

class PayloadTest(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.r=Path(d.name)
        self.allowed=["papers/episodes.json","papers/demo/index.html","papers/demo/transcript.txt","papers/assets/demo.jpg","papers/old/index.html"]
        for n in self.allowed+["papers/demo/.env","papers/new-archive/index.html"]:
            x=self.r/n
            x.parent.mkdir(parents=True,exist_ok=True)
            x.write_bytes(b"fixture")
    def check(self, names, secrets=()):
        return validate_payload(self.r,names,"demo",{"papers/old/index.html"},secrets)
    def test_allowlisted_tree(self):
        self.assertEqual(set(self.check(self.allowed)),set(self.allowed))
    def test_rejects_unexpected_paths_even_below_papers(self):
        for n in ("papers/demo/.env","papers/new-archive/index.html"):
            with self.assertRaisesRegex(Failure,"Unexpected file"):
                self.check(self.allowed+[n])
    def test_rejects_exact_and_pattern_secret_bytes(self):
        f=self.r/"papers/demo/transcript.txt"
        f.write_bytes(b"example-exact-matching-secret")
        with self.assertRaisesRegex(Failure,"Possible credential"):
            self.check(self.allowed,(b"example-exact-matching-secret",))
        f.write_bytes(b"-----BEGIN " b"PRIVATE KEY-----")
        with self.assertRaisesRegex(Failure,"Possible credential"):
            self.check(self.allowed)
    def test_drive_media_scan_supports_chunk_boundaries(self):
        b=b"dummy-test-secret-for-scanner"
        f=self.r/"video"
        f.write_bytes(b"A"*(1024*1024-10)+b+b"TAIL")
        with self.assertRaisesRegex(Failure,"Possible credential"):
            scan_media(f,(b,))
    def test_shared_owner_requires_explicit_opt_in(self):
        s={"publisher_code_pinned":True,"credential_files":{"mode":"dot-owner","publisher_uid":os.geteuid(),"allow_same_owner_access":False}}
        with self.assertRaises(CredentialError):
            verify_publisher(s)
        if os.geteuid():
            s["credential_files"]["allow_same_owner_access"]=True
            verify_publisher(s)
    def test_refuses_symlinks(self):
        f=self.r/"papers/demo/transcript.txt"
        f.unlink()
        f.symlink_to(self.r/"papers/demo/.env")
        with self.assertRaisesRegex(Failure,"Symlink"):
            self.check(self.allowed)

if __name__=="__main__":
    unittest.main()
