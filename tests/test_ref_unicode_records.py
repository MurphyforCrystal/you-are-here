"""Git ref records use LF, not Python's expanded Unicode line separators."""
import json
import os
import tempfile
import unittest

from test_regressions import Repo, sh


class RefUnicodeRecords(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.r = Repo(tmp.name)
        self.r.commit("src/core.py", "x = 1\n", "init")

    def git(self, *args):
        return sh("git", "-C", self.r.dir, *args, env=self.r.env)

    def status(self):
        return json.loads(self.r.pmap("status", "--json").stdout)

    def test_collection_and_incremental_tag_identity(self):
        self.r.cycle()
        names = ["\u00a0leading", "middle\u0085name", "line\u2028name",
                 "paragraph\u2029name", "trailing\u00a0", "ordinary/v2"]
        for name in names:
            self.git("tag", name)
            self.git("branch", name + "-branch")
        self.assertEqual(self.status()["new_tags"], sorted(names))
        self.r.pmap("collect", "--no-gh")
        facts = self.r.facts()
        self.assertEqual(facts["delta"]["new_tags"], sorted(names))
        self.assertEqual(sorted(t["name"] for t in facts["git"]["tags"]), sorted(names))
        self.assertTrue(all(t.get("date") for t in facts["git"]["tags"]))
        branch_names = {b["name"] for b in facts["git"]["branches"]}
        self.assertTrue({n + "-branch" for n in names} <= branch_names)
        self.r.cycle()
        self.assertEqual((self.status()["status"], self.status()["new_tags"]), ("fresh", []))

    def test_legacy_date_fallback(self):
        self.r.cycle()
        for filename, change in (("baseline.json", lambda row: row.pop("tags")),
                                 ("state.json", lambda row: row.update(last_render="2000-01-01T00:00:00+00:00"))):
            path = os.path.join(self.r.out, filename)
            with open(path, encoding="utf-8") as f:
                row = json.load(f)
            change(row)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(row, f)
        name = "legacy\u2028tag"
        self.git("tag", name)
        self.assertEqual((self.status()["status"], self.status()["new_tags"]), ("stale", [name]))
