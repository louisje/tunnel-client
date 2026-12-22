import tempfile
from pathlib import Path
import unittest
from adminui_provenance import ASSETS, asset_manifest, stage, verify, tree_inventory, store_inventory, verify_lock, version_policy
from build_provenance import digest
from source_provenance import canonical


class AdminUIProvenanceTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name)
        self.root=self.base/"source"
        self.root.mkdir()
        self.assets=self.base/"assets"
        self.assets.mkdir()
        for name in ASSETS:
            (self.assets/name).write_text(name)

    def manifest(self):
        return asset_manifest(self.assets,b"source",{},{"node":"22.23.5"})

    def test_assets(self):
        a=self.manifest()
        verify(canonical(a),self.manifest())
        (self.assets/"app.js").write_text("changed")
        with self.assertRaises(ValueError):
            verify(canonical(a),self.manifest())

    def test_extra_missing_symlink(self):
        p=self.assets/"extra"
        p.touch()
        with self.assertRaises(ValueError):
            self.manifest()
        p.unlink()
        p=self.assets/"app.js"
        p.unlink()
        with self.assertRaises(ValueError):
            self.manifest()
        p.symlink_to(self.assets/"styles.css")
        with self.assertRaises(ValueError):
            self.manifest()

    def test_stage(self):
        (self.root/"adminui").mkdir()
        (self.root/"adminui/a").write_text("a")
        (self.root/"adminui/node_modules").mkdir()
        entries={"adminui/a":digest(b"a")}
        dest=self.base/"stage"
        stage(self.root,dest,entries)
        self.assertEqual((dest/"adminui/a").read_text(),"a")
        self.assertFalse((dest/"adminui/node_modules").exists())
        with self.assertRaises(ValueError):
            stage(self.root,self.root/"bad",entries)
        with self.assertRaises(ValueError):
            stage(self.root,self.base/"bad",{"adminui/../a":digest(b"a")})

    def test_tree_tamper_and_external_symlink(self):
        p=self.root/"file"
        p.write_text("original")
        a=tree_inventory(self.root)
        p.write_text("changed")
        with self.assertRaises(ValueError):
            verify(canonical(a),tree_inventory(self.root))
        (self.root/"external").symlink_to(self.assets/"app.js")
        with self.assertRaises(ValueError):
            tree_inventory(self.root)

    def test_store_integrity(self):
        import hashlib
        h=hashlib.sha512(b"original").hexdigest()
        p=self.root/h[:2]/h[2:]
        p.parent.mkdir()
        p.write_bytes(b"original")
        self.assertEqual(len(store_inventory(self.root)),1)
        p.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            store_inventory(self.root)

    def test_lock_and_version(self):
        verify_lock(b"same",b"same")
        with self.assertRaises(ValueError):
            verify_lock(b"old",b"new")
        with self.assertRaises(ValueError):
            version_policy("22.23.3","22.23.5")
        self.assertFalse(version_policy("22.23.3","22.23.5",True)["matches"])

if __name__=="__main__":
    unittest.main()
