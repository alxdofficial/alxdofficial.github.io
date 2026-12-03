import io
import json
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from unittest.mock import patch
import pipeline as cli
import providers as p

class TestCodeFirst(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)/"briefing.mp4"
        self.path.write_bytes(b"test fixture")
        self.sha = p.file_digest(self.path)
        self.info = {"id":"reserved123","size":str(self.path.stat().st_size),"sha256Checksum":self.sha,"parents":["folder"]}
    def test_retry_reuses_verified_drive_id(self):
        with patch.object(p,"drive_info",return_value=self.info), patch.object(p,"call") as call:
            self.assertEqual(p.drive_upload("token","folder",self.path,"reserved123",self.sha,"slug.mp4"),self.info)
            call.assert_not_called()
    def test_ambiguous_upload_does_not_report_success(self):
        with patch.object(p,"drive_info",return_value=None), patch.object(p,"call",side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                p.drive_upload("token","folder",self.path,"reserved123",self.sha,"slug.mp4")
    def test_upload_checks_exact_reserved_id_and_uses_content_range(self):
        headers={"Location":"https://www.googleapis.com/upload/drive/v3/files?upload_id=placeholder"}
        with patch.object(p,"drive_info",side_effect=[None,self.info]) as check, patch.object(p,"call",side_effect=[(200,headers,b""),(201,{},b"")]) as c:
            self.assertEqual(p.drive_upload("token","folder",self.path,"reserved123",self.sha,"slug.mp4"),self.info)
            self.assertEqual(c.call_args_list[0].kwargs["data"]["id"],"reserved123")
            self.assertEqual(c.call_args_list[1].kwargs["headers"]["Content-Range"],"bytes 0-11/12")
            self.assertEqual(check.call_count,2)
    def test_wrong_bytes_fail(self):
        with patch.object(p,"drive_info",return_value={**self.info,"sha256Checksum":"wrong"}):
            with self.assertRaisesRegex(p.Failure,"checksum"):
                p.drive_upload("token","folder",self.path,"reserved123",self.sha,"slug.mp4")
    def test_wrong_folder_fails(self):
        with patch.object(p,"drive_info",return_value={**self.info,"parents":["other"]}):
            with self.assertRaisesRegex(p.Failure,"configured folder"):
                p.drive_upload("token","folder",self.path,"reserved123",self.sha,"slug.mp4")
    def test_untrusted_upload_host_blocked(self):
        with patch.object(p,"drive_info",return_value=None), patch.object(p,"call",return_value=(200,{"Location":"https://invalid.example/"},"")) as c:
            with self.assertRaisesRegex(p.Failure,"Unexpected Drive"):
                p.drive_upload("token","folder",self.path,"reserved123",self.sha,"slug.mp4")
            self.assertEqual(c.call_count,1)
    def test_pages_mutation_fails_if_branch_moved(self):
        with patch.object(cli,"run",return_value="local"),patch.object(p,"github",return_value={"object":{"sha":"remote"}}) as gh:
            with self.assertRaisesRegex(p.Failure,"Remote moved"):
                cli.github_publish({"owner":"example","repo":"site","branch":"main"},"token",self.path.parent,[])
            self.assertEqual(gh.call_count,1)
    def test_github_tree_batches_utf8_text_and_retains_binary_bytes(self):
        import base64
        payload={"papers/one/index.html":"é ☀\n".encode(),"papers/assets/one.jpg":b"\xff\xd8\x00"}
        with patch.object(p,"github",return_value={"sha":"image-blob"}) as gh:
            rows=cli.github_tree_entries(gh,payload)
        self.assertEqual(rows[0]["content"].encode(),payload["papers/one/index.html"])
        self.assertEqual(rows[1]["sha"],"image-blob")
        gh.assert_called_once()
        self.assertEqual(base64.b64decode(gh.call_args.kwargs["data"]["content"]),payload["papers/assets/one.jpg"])
    def test_playback_report_must_match_actual_file_and_bytes(self):
        report = self.path.parent/"receipt.json"
        cli.save(report,{"file_id":"reserved123","media_sha256":self.sha,"signed_out_playback":True,"evidence_reference":"private evidence"})
        cli.playback_receipt(report,"reserved123",{"sha256":self.sha})
        with self.assertRaises(p.Failure):
            cli.playback_receipt(report,"different",{"sha256":self.sha})
    def test_anonymous_download_requires_exact_binary_bytes_without_auth(self):
        def response(data, mime):
            fd = io.BytesIO(data)
            fd.status = 200
            fd.headers = Message()
            fd.headers["Content-Type"] = mime
            return fd
        with patch.object(p,"build_opener") as opener:
            fetch=opener.return_value.open
            fetch.side_effect = [
                response(self.path.read_bytes(),"video/mp4"),
                response(b"invalid data","video/mp4"),
                response(self.path.read_bytes(),"text/html"),
                response(b"oversized payload","video/mp4"),
            ]
            p.verify_public_download("reserved123",self.sha,12)
            self.assertEqual(fetch.call_args.args[0].header_items(),[])
            for err in ("does not match","does not return","larger"):
                with self.assertRaisesRegex(p.Failure,err):
                    p.verify_public_download("reserved123",self.sha,12)
    def test_anonymous_download_rejects_untrusted_redirect(self):
        handler=p.DriveDownloadRedirect()
        with self.assertRaisesRegex(p.Failure,"Unexpected anonymous"):
            handler.redirect_request(p.Request("https://drive.google.com/uc"),None,302,"",{},
                                     "https://drive.usercontent.google.com.example.test/file")
    def test_editorial_policy_is_four_and_still_paused(self):
        cfg=cli.read(cli.HERE/"editorial.json")
        self.assertEqual(cfg["lanes"],{"embodied-ai":2,"llm-memory-or-continual-learning":1,"trending":1})
        self.assertEqual(sum(cfg["lanes"].values()),cfg["daily_max"])
        self.assertFalse(cfg["production_enabled"])

if __name__=="__main__":
    unittest.main()
