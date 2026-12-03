import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import credential_files as s
import providers as p

class IsolationTests(unittest.TestCase):
    def test_same_uid_is_rejected(self):
        cfg={"credential_files":{"publisher_uid":os.geteuid(),"worker_uid":os.geteuid()},"publisher_code_pinned":True}
        with self.assertRaisesRegex(s.CredentialError,"distinct"):
            s.verify_publisher(cfg)

    def test_workspace_and_tmp_secret_files_are_rejected(self):
        for location in ("/workspace/shared/private","/tmp/secrets"):
            with patch.dict(os.environ,{"PAPER_CREDENTIAL_DIR":location}):
                with self.assertRaisesRegex(s.CredentialError,"never shared workspace"):
                    s.read_credential("google_refresh_token")

    def test_no_arbitrary_names(self):
        with self.assertRaisesRegex(s.CredentialError,"Unsupported"):
            s.read_credential("../other-file")

    def test_file_guard_at_os_boundary(self):
        with tempfile.TemporaryDirectory() as root:
            root=Path(root)
            exact=root/"key"
            exact.write_text("dummy value")
            exact.chmod(0o600)
            (root/"symlink").symlink_to(exact)
            # Exercise fd and inode validation in a harmless dummy directory, not a real secret mount.
            directory_fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY)
            open_real=os.open
            def open_first(name,flags,mode=0o777,*,dir_fd=None):
                if name=="/" and dir_fd is None:
                    return os.dup(directory_fd)
                return open_real(name,flags,mode,dir_fd=dir_fd)
            try:
                with patch.object(s.os,"open",side_effect=open_first):
                    self.assertEqual(b"dummy value",s._read_protected(Path("/"),"key"))
                    with self.assertRaises(OSError):
                        s._read_protected(Path("/"),"symlink")
                    exact.chmod(0o644)
                    with self.assertRaisesRegex(s.CredentialError,"owner-only"):
                        s._read_protected(Path("/"),"key")
            finally:
                os.close(directory_fd)

    def test_dated_folder_reuses_existing_without_mutation(self):
        fake={"files":[{"id":"day123","capabilities":{"canAddChildren":True}}]}
        with patch.object(p,"google",return_value=fake), patch.object(p,"call") as call:
            seen=[]
            result=p.drive_date_folder("dummy","parent123","2026-12-03",lambda x:seen.append(x))
            self.assertEqual(result,"day123")
            self.assertEqual(seen,["day123"])
            call.assert_not_called()

    def test_dated_folder_conflict_recovers_exact_id(self):
        with patch.object(p,"google",return_value={"files":[]}), patch.object(p,"drive_info",return_value={"id":"day123","parents":["parent123"]}), patch.object(p,"call",return_value=(409,{},b"")):
            self.assertEqual("day123",p.drive_date_folder("dummy","parent123","2026-12-03",lambda x:"day123"))

    def test_dated_folder_rejects_duplicate_matches(self):
        with patch.object(p,"google",return_value={"files":[{},{}]}), patch.object(p,"call") as call:
            with self.assertRaisesRegex(p.Failure,"Multiple"):
                p.drive_date_folder("dummy","parent123","2026-12-03",lambda x:"day123")
            call.assert_not_called()

if __name__=="__main__":
    unittest.main()
