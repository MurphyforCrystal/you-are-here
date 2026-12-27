"""Tag identities must not depend on Git's ambiguity-aware ref abbreviation."""
import json
import os
import tempfile
import unittest

from test_regressions import Repo, sh


class TagNames(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.r = Repo(tmp.name)
        self.r.commit("src/core.py", "x = 1\n", "init")

    def git(self, *args):
        return sh("git", "-C", self.r.dir, *args, env=self.r.env)

    def status(self):
        return json.loads(self.r.pmap("status", "--json").stdout)

    def names(self):
        return sorted(row["name"] for row in self.r.facts()["git"]["tags"])

    def test_creating_and_removing_same_named_branch_does_not_add_tags(self):
        self.git("tag", "v1")
        self.git("tag", "-am", "nested release", "release/v2")
        self.r.cycle()
        self.assertEqual(self.names(), ["release/v2", "v1"])
        self.git("branch", "v1")
        self.git("branch", "release/v2")
        with self.subTest("same-named branches added"):
            status = self.status()
            self.r.pmap("collect", "--no-gh")
            facts = self.r.facts()
            self.assertEqual((status["status"], status["new_tags"], facts["delta"]["new_tags"], self.names()),
                             ("fresh", [], [], ["release/v2", "v1"]))
        self.r.cycle()
        self.git("branch", "-D", "v1", "release/v2")
        with self.subTest("same-named branches removed"):
            status = self.status()
            self.r.pmap("collect", "--no-gh")
            self.assertEqual((status["status"], status["new_tags"], self.r.facts()["delta"]["new_tags"], self.names()),
                             ("fresh", [], [], ["release/v2", "v1"]))

    def test_real_new_tags_keep_exact_names_when_branches_already_exist(self):
        self.r.cycle()
        for name in ("release/v3", "tags/v4", "v5"):
            self.git("branch", name)
            self.git("tag", name)
        # Control: a real new tag without ambiguity is still reported.
        self.git("tag", "plain")
        expected = ["plain", "release/v3", "tags/v4", "v5"]
        status = self.status()
        self.r.pmap("collect", "--no-gh")
        self.assertEqual((status["status"], status["new_tags"], self.r.facts()["delta"]["new_tags"], self.names()),
                         ("stale", expected, expected, expected))
        self.r.cycle()
        self.assertEqual((self.status()["status"], self.status()["new_tags"]), ("fresh", []))

    def test_legacy_date_fallback_reports_exact_new_tag_names(self):
        self.r.cycle()
        baseline = os.path.join(self.r.out, "baseline.json")
        state = os.path.join(self.r.out, "state.json")
        with open(baseline, encoding="utf-8") as f:
            prior = json.load(f)
        prior.pop("tags")
        with open(baseline, "w", encoding="utf-8") as f:
            json.dump(prior, f)
        with open(state, encoding="utf-8") as f:
            prior = json.load(f)
        prior["last_render"] = "2000-01-01T00:00:00+00:00"
        with open(state, "w", encoding="utf-8") as f:
            json.dump(prior, f)
        self.git("branch", "v6")
        self.git("tag", "v6")
        status = self.status()
        self.assertEqual((status["status"], status["new_tags"]), ("stale", ["v6"]))

if __name__ == "__main__":
    unittest.main()
