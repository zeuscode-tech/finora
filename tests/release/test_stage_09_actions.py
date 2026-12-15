"""Independent Stage 09 release verifier self-tests, not browser acceptance."""
from pathlib import Path
import copy
import hashlib
import json
import tempfile
import unittest
import zipfile

import yaml

import check_stage_06_actions as core
from check_stage_09_actions import STAGE_09 as PROFILE, verify_release
from test_stage_06_actions import BASE, CHECKOUT, HEAD, MAIN, PULL, git, mk_inputs, png, write_json


class Stage09Evidence(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        write_json(self.root / "pull.json", PULL)
        self.images = {}
        self.rows = []
        for index, state in enumerate(sorted(PROFILE.states)):
            for width in sorted(core.WIDTHS):
                name = f"billing-{state}-{width}.png"
                content = png(width, index)
                self.images[name] = content
                self.rows.append(dict(file=name, state=state, width=width, height=320,
                                      bytes=len(content), sha256=hashlib.sha256(content).hexdigest()))
        for main in (False, True):
            self.populate(main)

    def populate(self, main, *, duplicate_journey=False, wrong_checkout=False):
        directory = self.root / ("main" if main else "pr")
        directory.mkdir(exist_ok=True)
        run, jobs, art, manifest = mk_inputs(main)
        sh = MAIN if main else HEAD
        co = CHECKOUT if wrong_checkout else sh
        manifest.update(job=PROFILE.job, tested_checkout_sha=co, steps=dict.fromkeys(PROFILE.steps,"success"),
                        journeys=sorted(PROFILE.journeys), screenshots=self.rows)
        if duplicate_journey:
            manifest["journeys"][-1] = manifest["journeys"][0]
        art["name"] = PROFILE.artifact
        for index, name in enumerate(sorted(PROFILE.jobs - core.STAGE_06.jobs)):
            job = copy.deepcopy(jobs["jobs"][0])
            job.update(id=9000+index, name=name, steps=[
                dict(name=step,status="completed",conclusion="success")
                for step in sorted(PROFILE.critical_steps[name])])
            jobs["jobs"].append(job)
        jobs["total_count"] = len(jobs["jobs"])
        archive = directory / "archive.zip"
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr(PROFILE.status_file, json.dumps(manifest))
            for name, blob in self.images.items():
                z.writestr(name, blob)
        art.update(size_in_bytes=archive.stat().st_size, digest="sha256:"+hashlib.sha256(archive.read_bytes()).hexdigest())
        inputs = {"run":run,"jobs":jobs,"artifacts":{"total_count":1,"artifacts":[art]},
                  "head":git(sh,BASE,HEAD) if main else git(sh,BASE),
                  "checkout":git(co,BASE,HEAD) if main or wrong_checkout else git(co,BASE)}
        for name, value in inputs.items():
            write_json(directory / (name+".json"), value)

    def test_exact_distinct_pr_and_main_evidence(self):
        result = verify_release(self.root, HEAD, MAIN)
        self.assertEqual((result["pr"]["jobs"],result["pr"]["journeys"],result["main"]["screenshots"]),
                         (19,25,28))

    def test_synthetic_merge_sha_is_not_exact_checkout(self):
        self.populate(False,wrong_checkout=True)
        with self.assertRaisesRegex(ValueError, "exact feature HEAD"):
            verify_release(self.root, HEAD)

    def test_duplicate_journey_rejected_even_with_valid_artifact_digest(self):
        self.populate(False,duplicate_journey=True)
        with self.assertRaisesRegex(ValueError,"duplicated named journeys"):
            verify_release(self.root,HEAD)

    def test_omitting_hosted_workload_rejected(self):
        path=self.root/"pr/jobs.json"
        data=core.read_json(path)
        entry=next(j for j in data["jobs"] if j["name"]=="billing-migration")
        entry["steps"]=[s for s in entry["steps"] if s["name"]!="Verify 20000 billing deliveries and quota events on PostgreSQL"]
        write_json(path,data)
        with self.assertRaisesRegex(ValueError,"missing named release step"):
            verify_release(self.root,HEAD)


class Stage09Workflow(unittest.TestCase):
    def test_every_named_job_and_critical_step_is_present(self):
        path = Path(__file__).resolve().parents[2] / ".github/workflows/foundation.yml"
        jobs = yaml.safe_load(path.read_bytes())["jobs"]
        # Historical artifact checks still require exactly the original 19.
        # The source workflow may add only this separately verified release set.
        self.assertIn(set(jobs) - PROFILE.jobs, (
            set(), {"release-e2e", "release-restore", "release-hardening"},
        ))
        self.assertLessEqual(PROFILE.jobs, set(jobs))
        for name, job in jobs.items():
            steps = job["steps"]
            with self.subTest(name=name):
                self.assertLessEqual(PROFILE.critical_steps.get(name,set()), {s.get("name") for s in steps})
                exact = [s["with"].get("ref") for s in steps if s.get("uses","").startswith("actions/checkout@")]
                self.assertEqual(exact, ["${{ github.event.pull_request.head.sha || github.sha }}"])


if __name__ == "__main__":
    unittest.main()
