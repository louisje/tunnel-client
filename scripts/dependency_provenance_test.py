import copy
import json
from pathlib import Path
import tempfile
import unittest
import zipfile
from dependency_provenance import inventory, verify, hash1, verify_modules, bind_build, zip_hash
from source_provenance import canonical
from build_provenance import digest


class DependencyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cache = self.root/"cache"
        self.std = self.root/"go"
        self.mod = self.cache/"example.org/m@v1.0.0"
        self.mod.mkdir(parents=True)
        (self.mod/"m.go").write_text("package m")
        (self.root/"cmd/client-runtime").mkdir(parents=True)
        (self.root/"cmd/client-runtime/main.go").write_text("package main")
        (self.root/"go.sum").write_text("example.org/m v1.0.0 h1:one\nexample.org/m v1.0.0/go.mod h1:two\n")
        self.source = canonical({"files":[{"path":"cmd/client-runtime/main.go","sha256":digest((self.root/"cmd/client-runtime/main.go").read_bytes())}]})
        self.pkgs = [
            {"ImportPath":"github.com/openai/tunnel-client/cmd/client-runtime","Dir":str(self.root/"cmd/client-runtime"),"Module":{"Main":True},"GoFiles":["main.go"],"Imports":["example.org/m"]},
            {"ImportPath":"example.org/m","Dir":str(self.mod),"Module":{"Path":"example.org/m","Version":"v1.0.0","Dir":str(self.mod),"Sum":"h1:one","GoModSum":"h1:two"},"GoFiles":["m.go"]}]

    def capture(self):
        return inventory("\n".join(map(json.dumps,self.pkgs)),self.root,self.std,self.cache,"runtime",self.source)

    def test_reproducible_and_changed_cache(self):
        a=self.capture()
        verify(canonical(a),self.capture())
        (self.mod/"m.go").write_text("changed")
        with self.assertRaises(ValueError):
            verify(canonical(a),self.capture())

    def test_replacement_and_checksum(self):
        self.pkgs[1]["Module"]["Replace"]={"Path":"../other"}
        with self.assertRaises(ValueError):
            self.capture()
        del self.pkgs[1]["Module"]["Replace"]
        self.pkgs[1]["Module"]["Sum"]="h1:wrong"
        with self.assertRaises(ValueError):
            self.capture()

    def test_missing_and_unbound_input(self):
        (self.mod/"m.go").unlink()
        with self.assertRaises(ValueError):
            self.capture()
        (self.mod/"m.go").write_text("package m")
        (self.root/"cmd/client-runtime/main.go").write_text("changed")
        with self.assertRaises(ValueError):
            self.capture()

    def test_duplicate_and_target(self):
        self.pkgs.append(copy.deepcopy(self.pkgs[0]))
        with self.assertRaises(ValueError):
            self.capture()
        self.pkgs.pop()
        self.pkgs.pop(0)
        with self.assertRaises(ValueError):
            self.capture()

    def test_independent_module_integrity(self):
        origin = "example.org/m@v1.0.0"
        gomod = self.cache/"cache/download/example.org/m/@v/v1.0.0.mod"
        gomod.parent.mkdir(parents=True)
        gomod.write_text("module example.org/m")
        modules = {origin:{"Path":"example.org/m","Version":"v1.0.0",
                           "Sum":hash1({origin+"/m.go":digest((self.mod/"m.go").read_bytes())}),
                           "GoModSum":hash1({"go.mod":digest(gomod.read_bytes())})}}
        archive=gomod.with_suffix(".zip")
        with zipfile.ZipFile(archive,"w") as z:
            z.writestr(origin+"/m.go","package m")
        self.assertEqual(len(verify_modules(modules,self.cache)),1)
        with zipfile.ZipFile(archive,"w") as z:
            z.writestr(origin+"/m.go","tampered")
        with self.assertRaises(ValueError):
            verify_modules(modules,self.cache)
        with zipfile.ZipFile(archive,"w") as z:
            z.writestr(origin+"/m.go","package m")
        (self.mod/"m.go").write_text("tampered")
        with self.assertRaises(ValueError):
            verify_modules(modules,self.cache)
        (self.mod/"m.go").write_text("package m")
        gomod.write_text("tampered")
        with self.assertRaises(ValueError):
            verify_modules(modules,self.cache)

    def test_build_binding_and_graph(self):
        closure=self.capture()
        record={"flavor":"runtime","sourceSHA256":closure["sourceSHA256"],
                "effective":{"GOOS":"linux","GOARCH":"arm64","CGO_ENABLED":"0"}}
        bound=bind_build(closure,record)
        record["effective"]["GOARCH"]="amd64"
        with self.assertRaises(ValueError):
            verify(canonical(bound),bind_build(closure,record))
        record["flavor"]="full"
        with self.assertRaises(ValueError):
            bind_build(closure,record)
        self.pkgs[0]["Imports"]=["missing/package"]
        with self.assertRaises(ValueError):
            self.capture()

    def test_unreachable_and_cross_module(self):
        self.pkgs[0]["Imports"]=[]
        with self.assertRaisesRegex(ValueError,"unreachable"):
            self.capture()
        self.pkgs[0]["Imports"]=["example.org/m"]
        self.pkgs[1]["ImportPath"]="example.org/other"
        with self.assertRaisesRegex(ValueError,"namespace"):
            self.capture()

    def test_illegal_zip_entries(self):
        archive=self.root/"bad.zip"
        origin="example.org/m@v1.0.0"
        for name in [origin+"/../evil", "/absolute", "other/m.go", origin+"/a//b"]:
            with zipfile.ZipFile(archive,"w") as z:
                z.writestr(name,"bad")
            with self.assertRaises(ValueError):
                zip_hash(archive,origin)


if __name__ == "__main__":
    unittest.main()
