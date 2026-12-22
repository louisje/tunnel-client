import sqlite3
import tempfile
import unittest
from pathlib import Path
from pnpm_index_provenance import selected_keys, decode_record, verify_file, verify_transformation, verify_launcher, verify_coverage, InstalledMismatch
from source_provenance import canonical,verify_manifest

class IndexTest(unittest.TestCase):
    def test_mapping_and_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); lock=root/"lock.yaml"; db=root/"index.db"
            p=root/"node_modules/.pnpm/a@1.0.0/node_modules/a"
            p.mkdir(parents=True)
            (p/"package.json").write_text('{"name":"a","version":"1.0.0"}')
            lock.write_text("packages:\n  a@1.0.0:\n    resolution: {integrity: sha512-test}\n")
            with sqlite3.connect(db) as c:
                c.execute("create table package_index(key text primary key,data blob)")
                c.execute("insert into package_index values (?,?)",("sha512-test\ta@1.0.0",b"original"))
            def capture(): return selected_keys(lock,root/"node_modules",db)
            original=canonical(capture())
            verify_manifest(original,capture())
            with sqlite3.connect(db) as c:
                c.execute("update package_index set data=?",(b"tampered",))
            with self.assertRaises(ValueError): verify_manifest(original,capture())
            lock.write_text(lock.read_text().replace("sha512-test","sha512-other"))
            with self.assertRaises(ValueError): capture()

    def test_record_decoder(self):
        self.assertEqual(decode_record(bytes.fromhex("d4724091a161a178")),{"a":"x"})
        for raw in (b"\xd4x@",bytes.fromhex("d4724092a161a161"),b"\x80\x80"):
            with self.assertRaises((ValueError,StopIteration)):
                decode_record(raw)

    def test_cross_package_blob(self):
        import hashlib
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); package=root/"package";package.mkdir()
            store=root/"store";store.mkdir()
            h=hashlib.sha512(b"original").hexdigest()
            blob=store/h[:2]/h[2:];blob.parent.mkdir();blob.write_bytes(b"original")
            p=package/"a";p.write_bytes(b"original")
            record={"digest":h,"mode":420,"size":8}
            verify_file(package,"a",record,store)
            p.write_bytes(b"another package")
            with self.assertRaises(ValueError):verify_file(package,"a",record,store)
            with self.assertRaises(ValueError):verify_file(package,"../a",record,store)
            blob.write_bytes(b"tampered")
            with self.assertRaises(ValueError):verify_file(package,"a",record,store)

    def test_transformation_and_shim(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); a=root/"a"; b=root/"b"; a.write_bytes(b"same");b.write_bytes(b"same");a.chmod(0o755)
            self.assertEqual(verify_transformation("lz-string@1.5.0","bin/bin.js",a,b),"bin-executable")
            with self.assertRaises(ValueError):verify_transformation("other","bin/bin.js",a,b)
            b.write_bytes(b"changed")
            with self.assertRaises(ValueError):verify_transformation("lz-string@1.5.0","bin/bin.js",a,b)
            shim=root/"shim";shim.write_text("#!/bin/sh\nexec \"$basedir_abs/a\" \"$@\"\n# cmd-shim-target=a\n");shim.chmod(0o755)
            self.assertEqual(verify_launcher(shim,root,{"a"}),"a")
            with self.assertRaises(ValueError):verify_launcher(shim,root,{"b"})
            shim.write_text("#!/bin/sh\n# cmd-shim-target=/etc/passwd\n")
            with self.assertRaises(ValueError):verify_launcher(shim,root,{"a"})

    def test_error_precedence(self):
        import hashlib
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);p=root/"package";p.mkdir();store=root/"store";store.mkdir()
            h=hashlib.sha512(b"original").hexdigest()
            blob=store/h[:2]/h[2:];blob.parent.mkdir();blob.write_bytes(b"original")
            (p/"a").write_bytes(b"replacement")
            r={"digest":h,"size":8,"mode":420}
            with self.assertRaises(InstalledMismatch):verify_file(p,"a",r,store)
            blob.write_bytes(b"corrupt")
            with self.assertRaises(ValueError) as e:verify_file(p,"a",r,store)
            self.assertNotIsInstance(e.exception,InstalledMismatch)

    def test_coverage_and_marker_spoof(self):
        verify_coverage({"a":{"sha256":"x"}},{"a"},set())
        with self.assertRaises(ValueError):verify_coverage({"a":{"sha256":"x"},"extra":{"sha256":"y"}},{"a"},set())
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/"a").touch();(root/"b").touch()
            shim=root/"shim";shim.write_text('#!/bin/sh\nexec "$basedir_abs/b" "$@"\n# cmd-shim-target=a\n');shim.chmod(0o755)
            with self.assertRaises(ValueError):verify_launcher(shim,root,{"a","b"})

if __name__=="__main__": unittest.main()
