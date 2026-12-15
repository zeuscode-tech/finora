"""Release-verifier self-tests, not synthetic browser journey acceptance."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import check_stage_06_actions as core
from check_stage_08_actions import STAGE_08 as P, verify_release
import test_stage_06_actions as old


class AssistantReleaseProof(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        old.write_json(self.root / "pull.json", old.PULL)
        self.images, self.rows = {}, []
        for i, state in enumerate(sorted(P.states)):
            for w in sorted(core.WIDTHS):
                name = f"assistant-{state}-{w}.png"
                b = old.png(w, i)
                self.images[name] = b
                self.rows.append(dict(state=state, file=name, width=w, height=320, bytes=len(b),
                                      sha256=hashlib.sha256(b).hexdigest()))
        for main in (False, True):
            self.populate(main)

    def populate(self, main):
        import zipfile
        d = self.root / ("main" if main else "pr")
        d.mkdir()
        run,jobs,a,m = old.mk_inputs(main)
        m["tested_checkout_sha"]=old.MAIN if main else old.HEAD
        m.update(job=P.job, steps=dict.fromkeys(P.steps, "success"), screenshots=self.rows,
                 journeys=sorted(P.journeys))
        a["name"] = P.artifact
        for i,n in enumerate(sorted(P.jobs - core.STAGE_06.jobs)):
            job = copy.deepcopy(jobs["jobs"][0])
            job.update(id=9000+i,name=n,steps=[dict(name=step,status="completed",conclusion="success")
                                                for step in sorted(P.critical_steps[n])])
            jobs["jobs"].append(job)
        jobs["total_count"] = len(jobs["jobs"])
        path = d / "archive.zip"
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr(P.status_file,json.dumps(m))
            for k,v in self.images.items():
                z.writestr(k,v)
        a.update(size_in_bytes=path.stat().st_size, digest="sha256:"+hashlib.sha256(path.read_bytes()).hexdigest())
        sha = old.MAIN if main else old.HEAD
        rec = {"run":run, "jobs":jobs, "artifacts":{"total_count":1,"artifacts":[a]},
               "head":old.git(sha, old.BASE, old.HEAD) if main else old.git(sha, old.BASE),
               "checkout":old.git(old.MAIN,old.BASE,old.HEAD) if main else old.git(old.HEAD,old.BASE)}
        for k,v in rec.items():
            old.write_json(d/(k+".json"),v)

    def test_both_actual_events_and_seventeen_families(self):
        result = verify_release(self.root,old.HEAD,old.MAIN)
        self.assertEqual((result["main"]["jobs"],result["pr"]["journeys"],result["main"]["screenshots"]),
                         (17,20,52))

    def test_assistant_benchmark_is_mandatory(self):
        p = self.root/"pr/jobs.json"
        v = core.read_json(p)
        j = next(x for x in v["jobs"] if x["name"]=="assistant-migration")
        j["steps"] = [x for x in j["steps"] if x["name"] != "Measure assistant over 20000 postings and concurrent tenants"]
        old.write_json(p,v)
        with self.assertRaisesRegex(ValueError,"missing named release step"):
            verify_release(self.root,old.HEAD)

    def test_old_jobs_do_not_satisfy_assistant(self):
        p = self.root/"pr/jobs.json"
        v = core.read_json(p)
        v["jobs"] = [x for x in v["jobs"] if x["name"] in core.STAGE_06.jobs]
        v["total_count"] = len(v["jobs"])
        old.write_json(p,v)
        with self.assertRaisesRegex(ValueError,"set of named CI jobs"):
            verify_release(self.root,old.HEAD)


    def test_identical_tree_virtual_pr_merge_is_not_exact_feature_checkout(self):
        import zipfile
        d=self.root/"pr"; archive=d/"archive.zip"
        with zipfile.ZipFile(archive) as source:
            entries={n:source.read(n) for n in source.namelist()}
        manifest=json.loads(entries[P.status_file]);manifest["tested_checkout_sha"]=old.CHECKOUT
        entries[P.status_file]=json.dumps(manifest).encode()
        with zipfile.ZipFile(archive,"w",compression=zipfile.ZIP_DEFLATED) as target:
            for n,b in entries.items():target.writestr(n,b)
        artifacts=core.read_json(d/"artifacts.json")
        artifacts["artifacts"][0].update(size_in_bytes=archive.stat().st_size,digest="sha256:"+hashlib.sha256(archive.read_bytes()).hexdigest())
        old.write_json(d/"artifacts.json",artifacts)
        old.write_json(d/"checkout.json",old.git(old.CHECKOUT,old.BASE,old.HEAD))
        with self.assertRaisesRegex(ValueError,"exact feature HEAD"):
            verify_release(self.root,old.HEAD)

    def test_wrong_attempt_after_green_jobs_rejected(self):
        p=self.root/"pr/jobs.json"; j=core.read_json(p)
        j["jobs"][-1]["run_attempt"]+=1
        old.write_json(p,j)
        with self.assertRaisesRegex(ValueError,"attempt mismatch"):
            verify_release(self.root,old.HEAD)

    def test_original_zip_bytes_not_repackaged(self):
        p=self.root/"main/archive.zip"
        p.write_bytes(p.read_bytes()+b"x")
        with self.assertRaisesRegex(ValueError,"size mismatch"):
            verify_release(self.root,old.HEAD,old.MAIN)


class CheckedOutStage08Workflow(unittest.TestCase):
    def test_each_actual_job_pins_event_head_and_preserves_required_commands(self):
        import yaml
        jobs=yaml.safe_load((Path(__file__).resolve().parents[2]/".github/workflows/foundation.yml").read_bytes())["jobs"]
        # Stage 09 extends the accepted 17 families with exactly two dedicated
        # checks; preserve every Stage 08 command and exact checkout pin.
        carried = P.jobs | {"billing-migration", "billing-browser"}
        self.assertLessEqual(carried, set(jobs))
        self.assertIn(set(jobs) - carried, (
            set(), {"release-e2e", "release-restore", "release-hardening"},
        ))
        required_billing = {
            'billing-migration': {'Preserve populated Stage 08 organization and subscription through Stage 09 upgrade',
                                  'Exercise billing quota races and provider lifecycle on PostgreSQL'},
            'billing-browser': {'Start isolated PostgreSQL Redis Celery and private MinIO',
                                'Migrate and verify private MinIO roundtrip and unsigned denial',
                                'Exercise synthetic billing UI'},
        }
        for name,job in jobs.items():
            with self.subTest(job=name):
                actions=[step for step in job["steps"] if step.get("uses","").startswith("actions/checkout@")]
                self.assertEqual(len(actions),1)
                self.assertRegex(actions[0]["uses"],r"^actions/checkout@[0-9a-f]{40}$")
                self.assertEqual(actions[0]["with"]["ref"],"${{ github.event.pull_request.head.sha || github.sha }}")
                self.assertIs(actions[0]["with"]["persist-credentials"],False)
                self.assertTrue(P.critical_steps.get(name,set())<={step.get("name") for step in job["steps"]})
                self.assertTrue(required_billing.get(name,set())<={step.get("name") for step in job["steps"]})


if __name__ == "__main__":
    unittest.main()
