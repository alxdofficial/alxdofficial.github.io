#!/usr/bin/env python3
"""Coordinate local Paper Channel work from a private, Dot-authored v1 manifest.

This command never selects papers or invokes an upload, publisher or scheduler.
A plan is not evidence review, a render is not release QA, and a stage is not publication.
"""
import argparse
from collections import Counter
from datetime import date
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unicodedata
from urllib.parse import unquote, urlsplit, urlunsplit

import pipeline

HERE = Path(__file__).resolve().parent
LANES = {"embodied-ai": 2, "llm-memory-or-continual-learning": 1, "trending": 1}
TECH = ("qa.json", "audio-qa.json", "sync-audit.json")
ARXIV = re.compile(r"(\d{4}\.\d{4,5}|[a-z.-]+/\d{7})(?:v\d+)?(?:\.pdf)?", re.I)
DOI = re.compile(r"10\.\d{4,9}/\S+", re.I)


class Invalid(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise Invalid(message)


def iso(value):
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise Invalid("Expected a valid YYYY-MM-DD date") from None
    require(parsed.isoformat() == value, "Expected a valid YYYY-MM-DD date")
    return parsed


def identity(raw):
    require(isinstance(raw, str) and raw.strip(), "Invalid work identifier")
    value = raw.strip()
    if value.lower().startswith("arxiv:") or ARXIV.fullmatch(value):
        match = ARXIV.fullmatch(value.lower().removeprefix("arxiv:"))
        require(match, "Invalid arXiv identifier")
        return "arxiv:" + match[1].lower()
    if value.lower().startswith("doi:") or DOI.fullmatch(value):
        d = value.lower().removeprefix("doi:")
        require(DOI.fullmatch(d), "Invalid DOI")
        return "doi:" + d
    u = urlsplit(value)
    require(u.scheme == "https" and u.hostname and not u.username and not u.password,
            "Expected a canonical HTTPS source, arXiv ID, or DOI")
    host = u.hostname.lower().removeprefix("www.")
    path = unquote(u.path)
    if host in ("arxiv.org", "export.arxiv.org") and path.startswith(("/abs/", "/pdf/", "/html/")):
        return identity("arxiv:" + path.split("/", 2)[2])
    if host in ("doi.org", "dx.doi.org"):
        return identity("doi:" + path.lstrip("/"))
    return urlunsplit(("https", host, u.path.rstrip("/") or "/", u.query, ""))


def title_key(title):
    return "title:" + "".join(c for c in unicodedata.normalize("NFKC", title).casefold() if c.isalnum())


def aliases(values):
    require(isinstance(values, list), "Work aliases must be an array")
    return {identity(value) for value in values}


def private_path(base, raw, *, absolute=False):
    require(isinstance(raw, str) and raw, "Missing private input path")
    path = Path(raw)
    require(not absolute or path.is_absolute(), "Figure paths must be absolute")
    path = (base / path).resolve()
    require(path.is_relative_to(base) and path.is_file(), "Input must be a regular file inside the manifest folder")
    return path


def inside(path, base):
    return path.is_relative_to(base)


def no_links(path):
    require(not path.is_symlink(), "Unexpected symlink in generated state")
    if path.is_dir():
        for entry in path.rglob("*"):
            require(not entry.is_symlink(), "Unexpected symlink in generated state")


def digests(base, names):
    result = {}
    for name in names:
        path = base / name
        require(path.resolve().is_relative_to(base) and path.is_file() and path.stat().st_size,
                "Missing or unsafe artifact: " + name)
        result[name] = pipeline.p.file_digest(path)
    return result


def input_key(base, inputs):
    return hashlib.sha256(json.dumps(
        [(str(path.relative_to(base)), pipeline.p.file_digest(path)) for path in sorted(inputs)]
    ).encode()).hexdigest()


def validate(manifest, checkout):
    base = manifest.parent
    require(not inside(base, checkout), "Keep the manifest and source inputs outside the public checkout")
    data = pipeline.read(manifest)
    require(isinstance(data, dict) and type(data.get("version")) is int and data["version"] == 1,
            "Expected a version 1 manifest")
    day = iso(data.get("briefing_date"))
    records = data.get("episodes")
    require(isinstance(records, list) and len(records) <= 4, "At most four unique episodes")
    known = aliases(data.get("known_works"))
    top = pipeline.run("git", "rev-parse", "--show-toplevel", cwd=checkout, capture=True)
    require(Path(top).resolve() == checkout, "--repo must name the checkout root")
    head = pipeline.run("git", "rev-parse", "HEAD", cwd=checkout, capture=True)
    catalog = json.loads(pipeline.run("git", "show", head + ":papers/episodes.json", cwd=checkout, capture=True))
    catalog_works, catalog_slugs, seen_slugs = set(), {}, set()
    for published in catalog["episodes"]:
        for key in ("paper_url", "verified_source_url", "doi"):
            if published.get(key):
                catalog_works.add(identity(published[key]))
        catalog_works.add(title_key(published["title"]))
        catalog_slugs[published["id"]] = published
    counts, episodes = Counter(), []
    for record in records:
        require(isinstance(record, dict), "Episode must be an object")
        lane = record.get("lane")
        require(isinstance(lane, str) and lane in LANES, "Unknown editorial lane")
        counts[lane] += 1
        require(counts[lane] <= LANES[lane], "Too many episodes for lane " + lane)
        board = private_path(base, record.get("storyboard"))
        meta = private_path(base, record.get("metadata"))
        require(board != meta and board.suffix == meta.suffix == ".json", "Expected separate JSON inputs")
        st, rec = pipeline.read(board), pipeline.read(meta)
        slug = rec.get("id")
        render_name = board.parent.name if board.stem == "episode" else board.stem
        require(isinstance(slug, str) and pipeline.SLUG.fullmatch(slug) and render_name == slug,
                "Stable catalog ID must match storyboard stem or episode.json directory")
        require(slug not in seen_slugs, "Duplicate episode ID: " + slug)
        require(iso(st.get("briefingDate")) == iso(rec.get("published")) == day,
                "Storyboard/catalog production dates must match manifest")
        require(iso(st.get("firstSubmitted")) <= day, "Paper submission cannot follow production")
        pd = rec.get("paper_date")
        require(pd == "unknown" or iso(pd) <= day, "Paper date cannot follow production")
        require(isinstance(rec.get("title"), str) and rec["title"].strip() and st.get("title") == rec["title"],
                "Storyboard/catalog titles must match")
        require(st.get("sourceStatus") == rec.get("publication_status") and rec.get("publication_status")
                in ("preprint", "published", "unknown"), "Storyboard/catalog publication status must match")
        ids = aliases(record.get("aliases", []))
        url = rec.get("paper_url")
        require(isinstance(url, str) and url.startswith("https://")
                and st.get("sourceUrl") == rec.get("verified_source_url") == url,
                "Storyboard/catalog must use the same canonical HTTPS source")
        primary = identity(url)
        ids.add(primary)
        ids.add(title_key(rec["title"]))
        if rec.get("doi"):
            ids.add(identity(rec["doi"]))
        old = catalog_slugs.get(slug)
        already = bool(old and old["title"] == rec["title"] and identity(old["paper_url"]) == primary)
        require(not old or already, "Catalog slug refers to a different episode: " + slug)
        require(not known.intersection(ids) and (already or not catalog_works.intersection(ids)),
                "Previously selected or duplicate work: " + slug)
        known.update(ids)
        seen_slugs.add(slug)
        require(isinstance(st.get("segments"), list) and st["segments"], "Storyboard needs scenes")
        inputs = {board, meta}
        for seg in st["segments"]:
            fig = seg["figure"]
            # Base figure may supply defaults even when all timed views use alternatives.
            inputs.add(private_path(base, fig["path"], absolute=True))
            for view in fig.get("views", []):
                if "path" in view:
                    inputs.add(private_path(base, view["path"], absolute=True))
        episodes.append({"id": slug, "lane": lane, "input_sha256": input_key(base, inputs),
                         "input_base": base, "inputs": inputs, "storyboard": board, "metadata": meta,
                         "already_in_catalog": already})
    return day.isoformat(), head, counts, episodes


def tech_receipt(render):
    hashes = digests(render, (*pipeline.FILE_SET, *TECH))
    video = hashes["briefing.mp4"]
    q, a, s = (pipeline.read(render / name) for name in TECH)
    duration = q.get("duration_seconds")
    require(type(duration) in (float, int) and 0 < duration <= 300
            and q.get("sha256") == video and q.get("full_decode_passed") is True
            and a.get("media_sha256") == video and a.get("passed") is True
            and s.get("video_sha256") == video and s.get("phrase_timing_passed") is True,
            "Technical gates must pass for the exact video")
    return hashes


def exact_render(render, item):
    path = render / "daily-render.json"
    if not path.is_file():
        return None
    try:
        receipt = pipeline.read(path)
        if receipt.get("input_sha256") != item["input_sha256"]:
            return None
        hashes = tech_receipt(render)
    except (Invalid, OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return hashes if hashes == receipt.get("artifacts") else None


def inputs_unchanged(item):
    require(input_key(item["input_base"], item["inputs"]) == item["input_sha256"],
            "Episode inputs changed; freeze them and rerun")


def run_render(item, root):
    render = root / item["id"]
    no_links(render)
    no_links(root / (item["id"] + ".lock"))
    board = item["storyboard"]
    no_links(board.with_name(board.stem + "-audio"))
    if (hashes := exact_render(render, item)) is not None:
        return "render-reused", hashes["briefing.mp4"]
    pipeline.run(sys.executable, HERE / "pipeline.py", "render",
                 "--storyboard", board, "--render-root", root)
    hashes = tech_receipt(render)
    inputs_unchanged(item)
    pipeline.save(render / "daily-render.json", {"input_sha256": item["input_sha256"], "artifacts": hashes})
    return "rendered", hashes["briefing.mp4"]


def run_stage(item, render_root, preview, checkout, head):
    render = render_root / item["id"]
    no_links(render)
    hashes = exact_render(render, item)
    if hashes is None:
        return "pending-render", None
    v = render / "visual-qa.json"
    if not v.is_file():
        return "pending-independent-qa", hashes["briefing.mp4"]
    confirmed = pipeline.checked(render)
    key = {"base_commit": head, "render": hashes, "visual_qa": pipeline.p.file_digest(v),
           "input_sha256": item["input_sha256"]}
    dest = preview / item["id"]
    if dest.exists() or dest.is_symlink():
        require(not dest.is_symlink(), "Unsafe preview directory")
        require((dest / "daily-stage.json").is_file(), "Untracked preview; use a different work directory")
        receipt = pipeline.read(dest / "daily-stage.json")
        require(receipt.get("key") == key, "Existing preview differs; use a different work directory")
        recorded = receipt.get("files", {})
        require(recorded and digests(dest, recorded) == recorded, "Existing preview artifacts changed")
        return "stage-reused", hashes["briefing.mp4"]
    with tempfile.TemporaryDirectory(prefix=".stage-", dir=preview) as scratch:
        destination = Path(scratch) / "preview"
        rec = pipeline.episode(item["metadata"], render, confirmed, pipeline.FAKE)
        paths = pipeline.stage(checkout, destination, rec, render)
        require(pipeline.run("git", "rev-parse", "HEAD", cwd=destination, capture=True) == head,
                "Catalog HEAD changed during staging; retry")
        inputs_unchanged(item)
        require(exact_render(render, item) == hashes and pipeline.p.file_digest(v) == key["visual_qa"],
                "Render or independent QA changed during staging; retry")
        results = digests(destination, paths)
        pipeline.save(destination / "daily-stage.json", {"key": key, "files": results})
        destination.rename(dest)
    return "staged-local-only", hashes["briefing.mp4"]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("plan", "render", "stage"))
    for name in ("manifest", "repo", "work-dir"):
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args(argv)
    manifest, checkout, work = (path.resolve() for path in (args.manifest, args.repo, args.work_dir))
    require(not inside(work, checkout) and not inside(manifest, work),
            "Keep work output outside the public checkout and separate from manifest inputs")
    day, head, counts, episodes = validate(manifest, checkout)
    for e in episodes:
        require(not any(inside(path, work) for path in e["inputs"]),
                "Keep work output separate from episode inputs")
    work.mkdir(parents=True, exist_ok=True)
    roots = [work / "rendered", work / "preview", work / "daily.lock", work / "report.json"]
    for path in roots:
        require(not path.is_symlink(), "Unsafe work-state path")
    rendered, preview, lock, reportpath = roots
    report = {"version": 1, "mode": "local-only", "command": args.command,
              "briefing_date": day, "catalog_commit": head, "lanes": dict(counts),
              "unfilled": {lane: cap - counts[lane] for lane, cap in LANES.items()},
              "episodes": []}
    failed = pending = False
    with lock.open("a") as gate:
        fcntl.flock(gate, fcntl.LOCK_EX | fcntl.LOCK_NB)
        # Reconcile interruptions by rerunning; atomic receipts only describe verified files.
        pipeline.save(reportpath, report)
        if args.command == "render":
            rendered.mkdir(exist_ok=True)
        elif args.command == "stage":
            preview.mkdir(exist_ok=True)
        for item in episodes:
            row = {key: item[key] for key in ("id", "lane", "input_sha256")}
            report["episodes"].append(row)
            try:
                if item["already_in_catalog"]:
                    row["status"] = "already-in-catalog"
                    continue
                if args.command == "plan":
                    row["status"] = "planned"
                    continue
                inputs_unchanged(item)
                action = (run_render(item, rendered) if args.command == "render"
                          else run_stage(item, rendered, preview, checkout, head))
                row["status"], row["media_sha256"] = action
                pending |= row["status"].startswith("pending-")
            except (Invalid, pipeline.p.Failure, OSError, ValueError, KeyError, TypeError,
                    AttributeError, subprocess.CalledProcessError) as exc:
                failed = True
                row.update(status="failed", reason=str(exc) if isinstance(exc, Invalid) else type(exc).__name__)
            finally:
                pipeline.save(reportpath, report)
        report["status"] = "failed" if failed else "pending" if pending else "complete"
        pipeline.save(reportpath, report)
    print(json.dumps(report, indent=2))
    return 1 if failed else 2 if pending else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (Invalid, OSError, ValueError, TypeError, AttributeError, KeyError, subprocess.CalledProcessError) as exc:
        print(str(exc) if isinstance(exc, Invalid) else "Daily stopped: " + type(exc).__name__, file=sys.stderr)
        sys.exit(1)
