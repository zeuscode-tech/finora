"""Self-tests for offline release verification, not application screenshots or acceptance journeys."""
import copy
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest
import zipfile
import zlib

import check_stage_06_actions as v

HEAD = "a" * 40
CHECKOUT = "b" * 40
MAIN = "c" * 40
TREE = "d" * 40
BASE = "e" * 40
BRANCH = "feature/sample"
REPO = {"id": 123, "full_name": v.REPO}
PULL = {"number": 10, "head": {"repo": REPO, "sha": HEAD, "ref": BRANCH},
        "base": {"repo": REPO, "ref": "main"}, "merged": True, "state": "closed",
        "merge_commit_sha": MAIN}


def git(sha, *parents):
    return dict(sha=sha, tree={"sha": TREE}, parents=[{"sha": p} for p in parents])


def write_json(path, obj):
    path.write_text(json.dumps(obj), encoding="utf-8")


def chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))


def png(w, idx):
    height = 320
    pixels = (bytes([0]) + bytes([idx, 100, 70]) * w) * height
    header = struct.pack(">IIBBBBB", w, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(pixels))
            + chunk(b"IEND", b""))


def mk_inputs(main=False):
    rid, aid, event, sha, branch = ((1002, 202, "push", MAIN, "main") if main else
                                    (1001, 201, "pull_request", HEAD, BRANCH))
    run = dict(id=rid, repository=REPO, head_sha=sha, head_branch=branch, path=v.WORKFLOW,
               event=event, status="completed", conclusion="success", run_attempt=1)
    jobs = [dict(id=10000+i, name=name, run_id=rid, run_attempt=1, head_sha=sha,
                 status="completed", conclusion="success", steps=[
                     dict(name=n, status="completed", conclusion="success")
                     for n in sorted(v.CRITICAL_STEPS.get(name, {"Verify fixture"}))
                 ]) for i, name in enumerate(sorted(v.JOBS))]
    artifact = dict(id=aid, name=v.ARTIFACT, expired=False,
                    workflow_run=dict(id=rid, repository_id=REPO["id"], head_repository_id=REPO["id"],
                                      head_branch=branch, head_sha=sha))
    manifest = dict(job="reporting-browser", event=event, tested_checkout_sha=(MAIN if main else CHECKOUT),
                    head_sha=sha, tree_sha=TREE, run_id=str(rid), attempt="1",
                    steps=dict.fromkeys(v.STEPS, "success"), journeys=sorted(v.JOURNEYS))
    return run, dict(total_count=len(jobs), jobs=jobs), artifact, manifest


def write_archive(path, manifest, images, art, extras=()):
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(v.STATUS_FILE, json.dumps(manifest))
        for file, data in images.items():
            archive.writestr(file, data)
        for file in extras:
            archive.writestr(file, "{}")
    data = path.read_bytes()
    art.update(size_in_bytes=len(data), digest="sha256:" + hashlib.sha256(data).hexdigest())


class ReleaseEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.images = {}
        cls.rows = []
        for idx, state in enumerate(sorted(v.STATES)):
            for w in sorted(v.WIDTHS):
                fname = f"reporting-{state}-{w}.png"
                data = png(w, idx)
                cls.images[fname] = data
                cls.rows.append(dict(file=fname, state=state, width=w, height=320, bytes=len(data),
                                     sha256=hashlib.sha256(data).hexdigest()))

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.f = self.root / "pr.zip"
        self.run, self.jobs, self.art, self.man = mk_inputs()
        self.man["screenshots"] = copy.deepcopy(self.rows)

    def archive(self, extras=(), images=None):
        write_archive(self.f, self.man, self.images if images is None else images, self.art, extras)

    def verify_zip(self, checkout=None):
        return v.check_archive(self.f, self.art, self.run, git(HEAD, BASE),
                               checkout or git(CHECKOUT, BASE, HEAD))

    def inspect(self):
        return v.inspect_run(self.run, self.jobs, dict(total_count=1, artifacts=[self.art]),
                             PULL, HEAD, "pull_request")

    def test_independent_pr_then_merged_main(self):
        write_json(self.root / "pull.json", PULL)
        for event, folder in ((False, "pr"), (True, "main")):
            d = self.root / folder
            d.mkdir()
            run, jobs, art, man = mk_inputs(event)
            man["screenshots"] = self.rows
            write_archive(d / "archive.zip", man, self.images, art)
            for name, data in {"run": run, "jobs": jobs, "artifacts": dict(total_count=1, artifacts=[art]),
                               "head": git(MAIN, BASE, HEAD) if event else git(HEAD, BASE),
                               "checkout": git(MAIN if event else CHECKOUT, BASE, HEAD)}.items():
                write_json(d / (name + ".json"), data)
        self.assertEqual(set(v.verify_release(self.root, HEAD)), {"pr"})
        result = v.verify_release(self.root, HEAD, MAIN)
        self.assertEqual((result["main"]["jobs"], result["main"]["journeys"],
                          result["main"]["screenshots"]), (13, 18, 60))
        write_json(self.root / "main/head.json", git(MAIN, BASE, "0"*40))
        with self.assertRaisesRegex(ValueError, "not the reviewed"):
            v.verify_release(self.root, HEAD, MAIN)

    def test_pull_merged_into_different_commit(self):
        with self.assertRaisesRegex(ValueError, "distinct expected main"):
            v.check_pull(PULL, HEAD, "f"*40)

    def test_wrong_event_or_checkout(self):
        self.run["event"] = "push"
        with self.assertRaisesRegex(ValueError, "workflow or event"):
            self.inspect()
        self.run["event"] = "pull_request"
        self.archive()
        with self.assertRaisesRegex(ValueError, "not the feature"):
            self.verify_zip(git(CHECKOUT, BASE, "f"*40))

    def test_tested_tree_must_equal_reviewed_tree(self):
        self.archive()
        other = git(CHECKOUT, BASE, HEAD)
        other["tree"]["sha"] = "f"*40
        with self.assertRaisesRegex(ValueError, "tree mismatch"):
            self.verify_zip(other)

    def test_missing_job_wrong_attempt_skipped_step(self):
        self.jobs["total_count"] -= 1
        with self.assertRaisesRegex(ValueError, "truncated"):
            self.inspect()
        self.jobs["total_count"] += 1
        name = next(x for x in self.jobs["jobs"] if x["name"] == "reporting-migration")
        name["run_attempt"] = 2
        with self.assertRaisesRegex(ValueError, "job identity"):
            self.inspect()
        name["run_attempt"] = 1
        name["steps"].append(dict(name="Populated migration", status="completed", conclusion="skipped"))
        with self.assertRaisesRegex(ValueError, "skipped"):
            self.inspect()

    def test_skips_apply_only_to_actual_post_action_housekeeping(self):
        frontend = next(x for x in self.jobs["jobs"] if x["name"] == "frontend")
        post = dict(name=sorted(v.POST_HOUSEKEEPING)[0], status="completed", conclusion="skipped")
        frontend["steps"].append(post)
        self.inspect()
        post["name"] = "Run npm lint and tests"
        with self.assertRaisesRegex(ValueError, "skipped"):
            self.inspect()
        post.update(name=sorted(v.POST_HOUSEKEEPING)[0], conclusion="failure")
        with self.assertRaisesRegex(ValueError, "unsuccessful step"):
            self.inspect()

    def test_deleted_benchmark_cannot_be_reported_as_a_green_job(self):
        backend = next(x for x in self.jobs["jobs"] if x["name"] == "backend")
        backend["steps"].pop()
        with self.assertRaisesRegex(ValueError, "missing named release step"):
            self.inspect()

    def test_archive_binding(self):
        self.archive()
        self.art["digest"] = "sha256:" + "0"*64
        with self.assertRaisesRegex(ValueError, "published digest"):
            self.verify_zip()
        self.art["workflow_run"]["id"] += 1
        with self.assertRaisesRegex(ValueError, "artifact identity"):
            self.inspect()

    def test_success_manifest_rejects_diagnostics(self):
        self.archive(extras=["reporting-failure.json"])
        with self.assertRaisesRegex(ValueError, "artifact member"):
            self.verify_zip()

    def test_incomplete_matrix_duplicate_journey_and_missing_step(self):
        self.man["screenshots"].pop()
        self.archive()
        with self.assertRaisesRegex(ValueError, "screenshot matrix"):
            self.verify_zip()
        self.man["screenshots"] = self.rows
        self.man["journeys"][0] = self.man["journeys"][1]
        self.archive()
        with self.assertRaisesRegex(ValueError, "named journeys"):
            self.verify_zip()
        self.man["journeys"] = sorted(v.JOURNEYS)
        self.man["steps"]["storage"] = "skipped"
        self.archive()
        with self.assertRaisesRegex(ValueError, "evidence steps"):
            self.verify_zip()

    def test_public_metadata_is_allowlisted(self):
        self.man["note"] = "unexpected optional field"
        self.archive()
        with self.assertRaisesRegex(ValueError, "public manifest fields"):
            self.verify_zip()
        del self.man["note"]
        self.man["screenshots"][0]["note"] = "unexpected optional field"
        self.archive()
        with self.assertRaisesRegex(ValueError, "public screenshot fields"):
            self.verify_zip()
        r = self.man["screenshots"][0]
        del r["note"]
        key = r["file"]
        data = self.images[key][:-12] + chunk(b"tEXt", b"note\x00not a permitted screenshot field") + self.images[key][-12:]
        r.update(sha256=hashlib.sha256(data).hexdigest(), bytes=len(data))
        self.archive(images={**self.images, key: data})
        with self.assertRaisesRegex(ValueError, "PNG metadata"):
            self.verify_zip()

    def test_checksum_and_content_validation(self):
        key = self.man["screenshots"][0]["file"]
        self.man["screenshots"][0]["sha256"] = "0"*64
        self.archive()
        with self.assertRaisesRegex(ValueError, "contents or identity"):
            self.verify_zip()
        data = bytearray(self.images[key])
        data[50] ^= 1
        self.man["screenshots"][0]["sha256"] = hashlib.sha256(data).hexdigest()
        self.archive(images={**self.images, key: data})
        with self.assertRaisesRegex(ValueError, "PNG chunk checksum"):
            self.verify_zip()

    def test_duplicate_state_image_is_not_accepted(self):
        first = self.man["screenshots"][0]
        second = next(r for r in self.man["screenshots"] if r["width"] == first["width"]
                      and r["state"] != first["state"])
        data = self.images[first["file"]]
        second.update(sha256=first["sha256"], bytes=len(data))
        self.archive(images={**self.images, second["file"]: data})
        with self.assertRaisesRegex(ValueError, "duplicate image"):
            self.verify_zip()


if __name__ == "__main__":
    unittest.main()
