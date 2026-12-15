"""Release-verifier self-tests, not synthetic browser journey acceptance."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import check_stage_06_actions as core
from check_stage_07_actions import STAGE_07 as P, verify_release
import test_stage_06_actions as old


class BankingReleaseProof(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        old.write_json(self.root / "pull.json", old.PULL)
        self.images, self.rows = {}, []
        for i, state in enumerate(sorted(P.states)):
            for w in sorted(core.WIDTHS):
                name = f"banking-{state}-{w}.png"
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
               "checkout":old.git(old.MAIN if main else old.CHECKOUT, old.BASE, old.HEAD)}
        for k,v in rec.items():
            old.write_json(d/(k+".json"),v)

    def test_both_actual_events_and_fifteen_families(self):
        result = verify_release(self.root,old.HEAD,old.MAIN)
        self.assertEqual((result["main"]["jobs"],result["pr"]["journeys"],result["main"]["screenshots"]),
                         (15,20,48))

    def test_banking_benchmark_is_mandatory(self):
        p = self.root/"pr/jobs.json"
        v = core.read_json(p)
        j = next(x for x in v["jobs"] if x["name"]=="banking-migration")
        j["steps"] = [x for x in j["steps"] if x["name"] != "Run bounded provider ingestion benchmark"]
        old.write_json(p,v)
        with self.assertRaisesRegex(ValueError,"missing named release step"):
            verify_release(self.root,old.HEAD)

    def test_old_jobs_do_not_satisfy_banking(self):
        p = self.root/"pr/jobs.json"
        v = core.read_json(p)
        v["jobs"] = [x for x in v["jobs"] if x["name"] in core.STAGE_06.jobs]
        v["total_count"] = len(v["jobs"])
        old.write_json(p,v)
        with self.assertRaisesRegex(ValueError,"set of named CI jobs"):
            verify_release(self.root,old.HEAD)


if __name__ == "__main__":
    unittest.main()
