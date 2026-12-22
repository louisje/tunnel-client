import hashlib
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from final_build_provenance import (FinalAuthorization, canonical, sha, source_binding)
from isolated_build import BuildExecutor


class FinalProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.generation = object()
        self.head = "a" * 40
        self.source = canonical(dict(head=self.head, files=[
            dict(path="go.mod", sha256=sha(b"source"), executable=False)]))
        self.views = canonical(dict(files={"src": {"go.mod": {
            "sha256": sha(b"source"), "executable": False}}}))
        self.build = dict(sourceSHA256=sha(self.source), flavor="runtime")
        self.closure = dict(sourceSHA256=sha(self.source), flavor="runtime",
                            buildSHA256=sha(canonical(self.build)))
        self.receipt = dict(schemaVersion=1, head=self.head, flavor="runtime",
            sourceSHA256=sha(self.source), viewsSHA256=sha(self.views),
            buildSHA256=sha(canonical(self.build)), closureSHA256=sha(canonical(self.closure)),
            build=self.build, closure=self.closure)
        raw = canonical(self.receipt)
        self.auth = FinalAuthorization(self.generation, self.source, self.views, raw, sha(raw))

    def test_valid_and_generation(self):
        self.auth.check(self.generation)
        with self.assertRaises(ValueError):
            self.auth.check(object())

    def test_wrong_pin_and_source(self):
        for auth in (replace(self.auth, pin="0"*64),
                     replace(self.auth, source=self.source+b" ")):
            with self.assertRaises(ValueError):
                auth.check(self.generation)

    def test_source_replacement_and_head(self):
        files = {"go.mod": {"sha256": sha(b"replacement"), "executable": False}}
        with self.assertRaises(ValueError):
            source_binding(self.source, files, self.head)
        files["go.mod"]["sha256"] = sha(b"source")
        with self.assertRaises(ValueError):
            source_binding(self.source, files, "b"*40)

    def test_record_and_closure_replacement(self):
        for key in ("build", "closure"):
            r = dict(self.receipt)
            r[key] = dict(r[key], flavor="full")
            raw = canonical(r)
            with self.assertRaises(ValueError):
                replace(self.auth, receipt=raw, pin=sha(raw)).check(self.generation)

    def test_disk_requires_authority_before_provisioning(self):
        executor = BuildExecutor.__new__(BuildExecutor)
        executor._scratch_provider = object()
        with self.assertRaisesRegex(ValueError, "provenance required"):
            executor.execute(self.generation)

    def test_output_rejects_missing_and_link(self):
        with TemporaryDirectory() as d:
            p = Path(d)/"output"
            with self.assertRaises(ValueError):
                self.auth.verify_output(p, ())
            q = Path(d)/"real"
            q.write_bytes(b"x")
            p.symlink_to(q)
            with self.assertRaises(ValueError):
                self.auth.verify_output(p, ())


if __name__ == "__main__":
    unittest.main()
