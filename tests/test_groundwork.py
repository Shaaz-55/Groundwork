import base64
import contextlib
import io
import unittest
from unittest.mock import Mock, patch

from groundwork.__main__ import run_pr
from groundwork.demo import BUG, fixture_model, inputs
from groundwork.review import Incomplete, index_patch, render, review
from groundwork.services import GitHub, openai_model


class ReviewTests(unittest.TestCase):
    def test_gate_and_check(self):
        report = review(*inputs(BUG), fixture_model("known defect"))
        self.assertEqual((report["proposed"], report["anchored"], len(report["findings"])), (2, 1, 1))
        self.assertEqual(report["checks"][-1]["observed"], "valid")
        self.assertFalse(report["checks"][-1]["passed"])
        self.assertIn("/blob/abcdef/session.py#L3", render(report, "org/repo", 1, "abcdef"))

    def test_exact_quote_and_changed_line(self):
        def model(stage, data):
            items = fixture_model("known defect")(stage, data)
            return [dict(items[0], quote='return "valid"'), dict(items[0], line=4)]
        with self.assertRaisesRegex(Incomplete, "targeted check failed"):
            review(*inputs(BUG), model)

    def test_multiple_hunks_and_deletions(self):
        rows = index_patch(dict(patch="@@ -1 +1 @@\n-old\n+new\n@@ -18 +18,0 @@\n-gone\n"
                                      r"\ No newline at end of file", additions=1, deletions=2))
        self.assertEqual([(r["side"], r["line"]) for r in rows], [("L", 1), ("R", 1), ("L", 18)])

    def test_truncation_is_incomplete(self):
        for patch_text in ["@@ -1,2 +1 @@\n-old\n+new", None]:
            with self.assertRaises(Incomplete):
                index_patch(dict(patch=patch_text, additions=1, deletions=2))

    @patch.dict("os.environ", {"OPENAI_API_KEY": "test"})
    @patch("groundwork.services.api")
    def test_model_refusal_and_success(self, api):
        api.return_value = {"status": "completed", "output": [{"content": [{"type": "refusal"}]}]}
        with self.assertRaises(Incomplete):
            openai_model("propose", {})
        api.return_value["output"][0]["content"] = [{"type": "output_text", "text": '{"items": []}'}]
        self.assertEqual(openai_model("propose", {}), [])


class GitHubTests(unittest.TestCase):
    def setUp(self):
        self.client = GitHub("org/repo", 3, "test")
        self.pr = dict(head=dict(sha="abc", repo=dict(full_name="org/fork")), base=dict(sha="def"),
                       state="open", changed_files=1)
        self.files, paths, read = inputs(BUG)
        self.tree = [dict(path=p, sha=str(i), size=len(read(p)), mode="100644") for i, p in enumerate(paths)]
        self.responses = {
            self.client.pr: self.pr,
            self.client.pr + "/files?per_page=100&page=1": self.files,
            "/repos/org/fork/git/trees/abc?recursive=1": {"tree": self.tree, "truncated": False},
            self.client.comments + "?per_page=100&page=1": [],
        }
        for i, p in enumerate(paths):
            self.responses["/repos/org/fork/git/blobs/" + str(i)] = dict(
                encoding="base64", content=base64.b64encode(read(p).encode()).decode())
        self.writes = []

        def call(path, **kwargs):
            if kwargs:
                self.writes.append((path, kwargs))
                return {}
            return self.responses[path]
        self.client.call = Mock(side_effect=call)

    def run_review(self, model):
        with contextlib.redirect_stdout(io.StringIO()):
            return run_pr(self.client, model)

    def test_pipeline_and_retry_update(self):
        self.assertEqual(self.run_review(fixture_model("known defect")), 0)
        path, kw = self.writes.pop()
        self.assertEqual(path, self.client.comments)
        comment = kw["body"]["body"]
        self.assertIn("expired session returns valid", comment)
        self.responses[self.client.comments + "?per_page=100&page=1"] = [
            {"id": 1, "user": {"login": "contributor"}, "body": comment},
            {"id": 2, "user": {"login": "github-actions[bot]"}, "body": comment}]
        self.assertEqual(self.run_review(fixture_model("tool failure")), 1)
        path, kw = self.writes.pop()
        self.assertTrue(path.endswith("comments/2"))
        self.assertEqual(kw["method"], "PATCH")
        self.assertIn("incomplete", kw["body"]["body"])
        self.assertNotIn("No evidence-backed defect", kw["body"]["body"])

    def test_incomplete_snapshot(self):
        self.pr["changed_files"] = 2
        self.assertEqual(self.run_review(Mock()), 1)
        self.assertIn("incomplete", self.writes[0][1]["body"]["body"])

    def test_stale_result_discarded(self):
        def model(stage, data):
            if stage == "verify":
                self.responses[self.client.pr] = dict(self.pr, head=dict(sha="other"))
            return fixture_model("known defect")(stage, data)
        with self.assertRaisesRegex(Incomplete, "changed during"):
            self.run_review(model)
        self.assertFalse(self.writes)


if __name__ == "__main__":
    unittest.main()
