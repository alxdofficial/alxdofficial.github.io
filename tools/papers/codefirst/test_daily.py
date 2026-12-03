"""Synthetic coordinator tests. No providers, voice synthesis, or media deployment."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import daily


DAY = "2026-12-03"


class Coordinator(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo, self.inbox, self.work = (self.base / name for name in ("repo", "inputs", "work"))
        for p in (self.repo / "papers", self.inbox):
            p.mkdir(parents=True)
        self.save(self.repo / "papers/episodes.json", {"episodes": [
            {"title": "Existing Memory", "id": "existing-memory",
             "paper_url": "https://arxiv.org/abs/2609.99999v1"}]})
        self.git("init", "-q")
        self.git("add", ".")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "Fixture")
        self.manifest = self.inbox / "daily.json"

    def git(self, *args):
        return subprocess.run(("git", *args), cwd=self.repo, check=True, capture_output=True)

    def save(self, path, value):
        path.write_text(json.dumps(value))

    def files(self, slug="alpha", lane="embodied-ai", url="https://arxiv.org/abs/2612.10001v1",
              image=None):
        board, meta = (self.inbox / name for name in (slug + ".json", slug + ".catalog.json"))
        if image is None:
            image = self.inbox / (slug + ".png")
            image.write_bytes(b"synthetic figure bytes; rendering mocked")
        self.save(board, {"title": slug, "briefingDate": DAY, "firstSubmitted": "2026-12-02",
                          "sourceUrl": url, "sourceStatus": "preprint",
                          "segments": [{"figure": {"path": str(image)}}]})
        self.save(meta, {"id": slug, "title": slug, "published": DAY, "paper_date": "2026-12-02",
                         "paper_url": url, "verified_source_url": url, "publication_status": "preprint"})
        return {"lane": lane, "storyboard": board.name, "metadata": meta.name}

    def write(self, *records, prior=None, day=DAY):
        self.save(self.manifest, {"version": 1, "briefing_date": day,
                                  "known_works": prior or [], "episodes": records})

    def args(self, command):
        return [command, "--manifest", str(self.manifest), "--repo", str(self.repo), "--work-dir", str(self.work)]

    def go(self, command):
        with contextlib.redirect_stdout(io.StringIO()):
            code = daily.main(self.args(command))
        return code, json.loads((self.work / "report.json").read_text())

    def fake_render(self, root, slug):
        product = root / slug
        product.mkdir(exist_ok=True)
        for name in daily.pipeline.FILE_SET:
            (product / name).write_text(slug + "\n" + name)
        video = self.video_sha(slug)
        self.save(product / "qa.json", {"full_decode_passed": True, "sha256": video, "duration_seconds": 4})
        self.save(product / "audio-qa.json", {"passed": True, "media_sha256": video})
        self.save(product / "sync-audit.json", {"phrase_timing_passed": True, "video_sha256": video})

    def video_sha(self, slug):
        return daily.pipeline.p.file_digest(self.work / "rendered" / slug / "briefing.mp4")

    def runner(self, *args, **opts):
        if args[0] == sys.executable and args[2] == "render":
            self.fake_render(Path(args[6]), Path(args[4]).stem)
            return None
        return self.real_run(*args, **opts)

    def test_cli_plan_reports_unfilled_slots_without_provider_secrets(self):
        self.write(self.files())
        cli = Path(daily.__file__)
        env = {k: os.environ[k] for k in ("PATH", "HOME") if k in os.environ}
        result = subprocess.run([sys.executable, cli, *self.args("plan")], capture_output=True,
                                check=True, env=env, text=True)
        obj = json.loads(result.stdout)
        self.assertEqual(obj["unfilled"], {"embodied-ai": 1, "llm-memory-or-continual-learning": 1, "trending": 1})
        self.assertEqual(obj["episodes"][0]["status"], "planned")
        self.assertFalse((self.work / "rendered").exists())

    def test_dedup_versions_aliases_prior_and_catalog(self):
        self.write(self.files(), self.files("beta", "trending", "https://arxiv.org/pdf/2612.10001v3.pdf"))
        with self.assertRaisesRegex(daily.Invalid, "duplicate work"):
            self.go("plan")
        self.write(self.files(), prior=["ARXIV:2612.10001v2"])
        with self.assertRaisesRegex(daily.Invalid, "duplicate work"):
            self.go("plan")
        self.write(self.files(url="https://arxiv.org/html/2609.99999v3"))
        with self.assertRaisesRegex(daily.Invalid, "duplicate work"):
            self.go("plan")
        alpha = self.files()
        alpha["aliases"] = ["10.1000/Foo"]
        self.write(alpha, prior=["https://doi.org/10.1000/foo"])
        with self.assertRaisesRegex(daily.Invalid, "duplicate work"):
            self.go("plan")

    def test_exact_existing_catalog_item_is_skipped_for_incremental_staging(self):
        original = self.repo / "papers/episodes.json"
        doc = json.loads(original.read_text())
        doc["episodes"].append({"title": "alpha", "id": "alpha",
                                "paper_url": "https://arxiv.org/abs/2612.10001v1"})
        self.save(original, doc)
        self.git("add", ".")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "New episode")
        self.write(self.files(), self.files("beta", "trending", "https://arxiv.org/abs/2612.10002v1"))
        code, result = self.go("stage")
        self.assertEqual(code, 2)
        self.assertEqual([i["status"] for i in result["episodes"]], ["already-in-catalog", "pending-render"])

    def test_rejects_limits_dates_and_unsafe_paths_including_symlink(self):
        self.write(self.files("alpha", "trending"), self.files("beta", "trending"))
        with self.assertRaisesRegex(daily.Invalid, "Too many"):
            self.go("plan")
        self.write(self.files(), day="2026-02-30")
        with self.assertRaisesRegex(daily.Invalid, "YYYY-MM-DD"):
            self.go("plan")
        self.write(self.files(), day="2026-12-04")
        with self.assertRaisesRegex(daily.Invalid, "dates must match"):
            self.go("plan")
        outside = self.base / "outside.png"
        outside.touch()
        link = self.inbox / "outside.png"
        link.symlink_to(outside)
        self.write(self.files(image=link))
        with self.assertRaisesRegex(daily.Invalid, "manifest folder"):
            self.go("plan")

    def test_render_reuses_exact_outputs_and_aggregates_failures(self):
        self.real_run = daily.pipeline.run
        def mixed(*a, **opts):
            if a[0] == sys.executable and Path(a[4]).stem == "beta":
                raise subprocess.CalledProcessError(1, a, stderr="ignored raw stderr")
            return self.runner(*a, **opts)
        self.write(self.files(), self.files("beta", "trending", "https://arxiv.org/abs/2612.10002v1"),
                   self.files("gamma", "embodied-ai", "https://arxiv.org/abs/2612.10003v1"))
        with patch.object(daily.pipeline, "run", side_effect=mixed):
            code, result = self.go("render")
            self.assertEqual(code, 1)
            self.assertEqual([i["status"] for i in result["episodes"]], ["rendered", "failed", "rendered"])
            self.assertNotIn("ignored raw stderr", str(result))
            code, result = self.go("render")
            self.assertEqual([i["status"] for i in result["episodes"]], ["render-reused", "failed", "render-reused"])
            (self.work / "rendered/gamma/thumbnail.jpg").write_bytes(b"changed")
            (self.inbox / "alpha.png").write_bytes(b"changed input")
            code, result = self.go("render")
            self.assertEqual([i["status"] for i in result["episodes"]], ["rendered", "failed", "rendered"])

    def test_stage_requires_exact_independent_qa_and_reuses_immutable_preview(self):
        self.real_run = daily.pipeline.run
        self.write(self.files())
        self.assertEqual(self.go("stage")[1]["episodes"][0]["status"], "pending-render")
        with patch.object(daily.pipeline, "run", side_effect=self.runner):
            self.go("render")
        code, result = self.go("stage")
        self.assertEqual(code, 2)
        self.assertEqual(result["episodes"][0]["status"], "pending-independent-qa")
        qa = self.work / "rendered/alpha/visual-qa.json"
        self.save(qa, {"status": "pass", "media_sha256": "different"})
        self.assertEqual(self.go("stage")[0], 1)
        self.save(qa, {"status": "pass", "media_sha256": self.video_sha("alpha")})
        def stage(repo, out, rec, rendered):
            self.assertEqual(rec["video_id"], daily.pipeline.FAKE)
            self.real_run("git", "clone", "-q", str(repo), str(out))
            (out / "papers/thumbnail.jpg").write_bytes(b"example thumbnail")
            return ["papers/thumbnail.jpg"]
        with patch.object(daily.pipeline, "stage", side_effect=stage) as fake:
            self.assertEqual(self.go("stage")[1]["episodes"][0]["status"], "staged-local-only")
            self.assertEqual(self.go("stage")[1]["episodes"][0]["status"], "stage-reused")
            (self.work / "preview/alpha/papers/thumbnail.jpg").write_bytes(b"tampered")
            self.assertEqual(self.go("stage")[0], 1)
            fake.assert_called_once()


if __name__ == "__main__":
    unittest.main()
