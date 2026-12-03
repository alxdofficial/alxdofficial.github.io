# Paper Channel operating runbook

Start here for a new session. The existing public GitHub Pages site is the only publishing target. Use the Dot cloud computer, these scripts, and direct Drive/GitHub APIs. No ChatGPT connectors, Mac dependencies, Codex/Work sessions, or new site. Paper-video production and the daily schedule are **paused until Alex explicitly resumes them**. A one-off upload of existing videos does not resume them.

## 1. Establish scope and state

1. Check Alex's latest direction and the private state for unfinished work. Use one publisher at a time. Do not replay the legacy connector queue.
2. Use a clean checkout of the current approved branch as the publication base for **each** episode, and a reviewed copy of the tools. Verify the remote head rather than trusting an older checkout. Make one non-force update per episode.
3. Use a durable owner-only directory outside Git for inputs, renders, archives, state, and evidence. Keep credentials separate. Never copy credentials, command dumps, source PDFs, private notes, or intermediate artifacts into the public repository, public Drive folder, message attachments, or logs. The public Drive destination contains only finished videos and public transcripts. Follow the [setup reference](README.md) for the one-time scoped Google and GitHub setup.
4. Set `PAPER_CONFIG` to the approved private config and `PAPER_CREDENTIAL_DIR` to the provisioned private credentials. Start with `pipeline.py preflight`. It checks Drive placement eligibility and the repository/active Pages workflow with no writes. Routine mode has remote writes off. For a one-off release, use a separate private config with writes enabled and only the approved `permitted_release_slugs`. Do not make that config a default.

## 2. Prepare and verify the episode

- **Existing backlog:** use the exact previously approved render, accompanying QA receipts and source metadata. Do not regenerate it unless separately asked. Confirm the video hash, transcript title, public rights/credits, no duplicate canonical paper, correct video creation date, and no existing matching slug.
- **New daily batches, after explicit resumption:** select up to four unique papers: two embodied AI, one LLM memory or continual learning, one trending in any area. Do not pad. Read primary full texts, record evidence and rights, write source-grounded narration, and use original/correctly licensed graphics. Follow [production](../PRODUCTION.md) and [thumbnails](../THUMBNAILS.md). Use the existing layouts and Anna voice; do not substitute a voice.
- Use `daily.py plan/render/stage` for a new private manifest, or `pipeline.py render` for one storyboard. The examples next to the tools show field names. Keep actual assets and manifest data out of Git. Use dated creation metadata, not the publication-to-site date.
- Give the exact final MP4 an independent desktop/phone visual, factual, and rights review. Attach the correct SHA-256 to a real `visual-qa.json`; the example is not evidence. Technical decode, audio presence, and subtitle sync are separate checks. Do not claim speech-content QA.

Example commands below assume `REPO` points at the current clean site checkout, `JOB` at the durable private episode directory, `TOOLS` at the reviewed tools directory, and `RENDERED` at the actual final-render directory. For a new storyboard at `$JOB/input/episode.json`, run `python "$TOOLS/pipeline.py" render --storyboard "$JOB/input/episode.json" --render-root "$JOB/renders"`; that renders to `$JOB/renders/input`. Use an existing render directory as-is for a backlog release.

```sh
BASE=(--rendered "$RENDERED" --meta "$JOB/catalog.json")
STATE=(--state "$JOB/publish-state.json")
python "$TOOLS/pipeline.py" preflight
python "$TOOLS/pipeline.py" verify --rendered "$RENDERED"
python "$TOOLS/pipeline.py" stage "${BASE[@]}" --repo "$REPO" --out "$JOB/stage-preview"
# Archive new or unarchived approved outputs privately, not in public Drive:
python "$TOOLS/pipeline.py" archive --storyboard "$JOB/input/episode.json" \
  --rendered "$RENDERED" --out "$JOB/private-archive"
```

Local staging uses a deliberately unusable Drive ID. A successful local build is not a release. Inspect the actual staged pages. Preserve all files needed to retry before the first provider write.

## 3. Release one episode at a time

```sh
python "$TOOLS/pipeline.py" upload --apply "${BASE[@]}" "${STATE[@]}"
# Record signed-out playback on the exact Drive file and video hash before writing the site.
python "$TOOLS/pipeline.py" publish --apply "${BASE[@]}" "${STATE[@]}" \
  --repo "$REPO" --out "$JOB/site-release-01" --playback-report "$JOB/playback.json"
python "$TOOLS/pipeline.py" verify-live "${BASE[@]}" "${STATE[@]}"
```

The uploader reserves Drive IDs before sending bytes and verifies the parent, sizes and checksums. Obtain a genuine `playback.json` with `file_id`, `media_sha256`, `signed_out_playback: true`, and an `evidence_reference` for playback that actually advanced. A preview URL or an HTTP 200 is not playback.

If Alex explicitly authorizes a **specific** release despite unverified playback, set only its allowed slugs in the private release config, and use `--accept-verified-download` instead of `--playback-report`. The tool verifies both anonymous downloads byte-for-byte and records that embedded playback is unverified. Never invent playback evidence or carry this exception forward to future batches.

After `verify-live` succeeds, independently check the exact public watch URL, thumbnail, transcript bytes, primary-paper link, Drive embed target and download fallback. Check that the episode appears once in the public catalog and that the live page works on desktop and phone. Verify actual play when possible and report any difference between a working download and unverified streaming. Share only verified public links.

## 4. Recover instead of duplicating

| Symptom | Action |
| --- | --- |
| Missing credential, expired Drive grant, wrong repo/folder | Stop before writing. Re-run preflight; confirm the narrow existing scope. Never broaden a scope or put secrets in the repo. |
| Timeout or 5xx during upload | Inspect the saved state. Retry with the same config, files, and state so the reserved IDs are reused. Never delete state to make a retry work. |
| File visible but embed won't play | Verify the public download and check Drive processing. Do not claim streaming or publish by default. Use a one-off exception only if authorized for this release. |
| Branch moved before publishing | Reconcile the saved commit with the remote. If nothing was committed, refresh the clean checkout and use a fresh staging path with the same upload state. Never force-push. |
| Ref update response was lost | Read the remote head and compare it with the saved intended commit. Resume the exact transaction only; do not blindly republish. |
| Pages queued, timeout, or CI failure | Read the workflow status for the exact commit. Re-run `verify-live`, not `upload`. Inspect failed checks before deciding whether a reviewed fix or narrow reversion is needed. |
| Wrong episode went live | Identify the exact change. Revert only it on top of the current branch, preserving newer changes; verify the rollback deploy. Never reset history or automatically delete Drive files. |

Close the release by recording the exact site URL/commit, public visibility evidence, and any unverified step. Keep the scoped config inactive after the release. A successful backlog release does not change the schedule.
