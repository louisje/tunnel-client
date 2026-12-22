import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from rollback_transaction import Transaction, digest

class TestTransaction(unittest.TestCase):
    def test_faults(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            signer = tempfile.TemporaryDirectory()
            self.addCleanup(signer.cleanup)
            key = Path(signer.name) / "private.pem"
            pub = root / "public.pem"
            def run(*args):
                subprocess.run(args, check=True, capture_output=True)
            run("openssl","genpkey","-algorithm","ED25519","-out",str(key))
            run("openssl","pkey","-in",str(key),"-pubout","-out",str(pub))
            for target, env in (("current","L7_CURRENT"),("previous","L7_PREVIOUS")):
                shutil.copy2(os.environ[env],root/target)
                manifest=root/(target+".json")
                manifest.write_text(json.dumps({"target":target,"sha256":digest(root/target)}))
                run("openssl","pkeyutl","-sign","-inkey",str(key),"-rawin","-in",str(manifest),"-out",str(manifest)+".sig")
            key.unlink()
            def health(binary):
                p=subprocess.run([str(binary),"--version"],capture_output=True)
                return p.returncode==0 and b"flavor=runtime" in p.stdout+p.stderr
            t=Transaction(root,pub,health,key_sha256=digest(pub))
            ident=t.switch("current")
            t.save(dict(active="current",object=ident,generation=0,pending=None))
            for fault, code in (("journal",71),("switch",72),("commit",73)):
                pid=os.fork()
                if pid==0:
                    t.activate("previous",0,fault)
                    os._exit(99)
                self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid,0)[1]),code)
                state=t.recover()
                self.assertEqual(state["active"],"previous" if fault=="commit" else "current")
                self.assertEqual(os.readlink(root/"active"),"objects/"+state["object"]+"/binary")
            with self.assertRaisesRegex(ValueError,"stale generation"):
                t.activate("current",0)
            t.health=lambda p: digest(p)!=digest(root/"current") and health(p)
            with self.assertRaisesRegex(ValueError,"target health failed"):
                t.activate("current",1)
            self.assertEqual(os.readlink(root/"active"),"objects/"+t.state()["object"]+"/binary")
            t.health=health
            self.assertEqual(t.activate("current",1)["generation"],2)
            (root/"previous.json.sig").write_bytes(b"x"*64)
            with self.assertRaises(subprocess.CalledProcessError):
                t.activate("previous",2)


            # Both independent writers queue against the same held writer lock.
            children = []
            with t.lock() as held:
                for _ in range(2):
                    read, write = os.pipe()
                    pid = os.fork()
                    if pid == 0:
                        os.close(read)
                        # Close inherited lock description before opening our own.
                        os.close(held.fileno())
                        os.write(write, b"R")
                        os.close(write)
                        try:
                            t.activate("current", 2)
                        except ValueError as exc:
                            os._exit(2 if str(exc) == "stale generation" else 99)
                        os._exit(0)
                    os.close(write)
                    self.assertEqual(os.read(read, 1), b"R")
                    os.close(read)
                    children.append(pid)
            self.assertEqual(sorted(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
                                    for pid in children), [0, 2])
            self.assertEqual(t.state()["generation"], 3)

            # Existing verifier uses the captured public key and the probe
            # sees the signed bytes even if a staging pathname is replaced.
            original = root / "current"
            saved = root / "current.saved"
            expected = digest(original)
            pub.write_bytes(b"not the pinned key")

            def inspect_sealed(binary):
                original.rename(saved)
                try:
                    original.write_bytes(b"replacement")
                    self.assertEqual(digest(binary), expected)
                    with self.assertRaises(OSError):
                        with binary.open("r+b") as stream:
                            stream.write(b"change")
                    return health(binary)
                finally:
                    saved.replace(original)

            t.health = inspect_sealed
            self.assertTrue(t.probe("current"))

    def test_integrated_fx(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            signer=tempfile.TemporaryDirectory()
            self.addCleanup(signer.cleanup)
            key=Path(signer.name)/"key.pem"
            pub=root/"public.pem"
            def run(*args):
                subprocess.run(args,check=True,capture_output=True)
            run("openssl","genpkey","-algorithm","ED25519","-out",str(key))
            run("openssl","pkey","-in",str(key),"-pubout","-out",str(pub))
            for target, env in (("current","L7_CURRENT"),("previous","L7_PREVIOUS")):
                shutil.copy2(os.environ[env],root/target)
                manifest=root/(target+".json")
                manifest.write_text(json.dumps({"target":target,"sha256":digest(root/target)}))
                run("openssl","pkeyutl","-sign","-inkey",str(key),"-rawin","-in",str(manifest),"-out",str(manifest)+".sig")
            key.unlink()
            pin=digest(pub)
            seen=[]
            def health(binary):
                seen.append(digest(binary))
                env=dict(os.environ,L7_PROBE_BINARY=str(binary))
                p=subprocess.run([os.environ["L7_FX_PROBE"],"-test.run=^TestRollbackExistingRuntimeReadiness$","-test.v"],env=env,capture_output=True)
                print(p.stdout.decode(),flush=True)
                return p.returncode==0
            with self.assertRaisesRegex(ValueError,"key pin"):
                Transaction(root,pub,health,key_sha256="0"*64)
            t=Transaction(root,pub,health,key_sha256=pin)
            ident=t.switch("current")
            t.save(dict(active="current",object=ident,generation=0,pending=None))
            self.assertEqual(t.activate("previous",0)["generation"],1)
            self.assertEqual(seen[-1],digest(root/"previous"))
            # Exercise an actual failed Runtime start through the Fx harness.
            def startup_failure(binary):
                if digest(binary) != digest(root/"current"):
                    return health(binary)
                env=dict(os.environ,L7_PROBE_BINARY=str(binary),L7_FAIL_START="1")
                p=subprocess.run([os.environ["L7_FX_PROBE"],"-test.run=^TestRollbackExistingRuntimeReadiness$","-test.v"],env=env,capture_output=True)
                print(p.stdout.decode(),flush=True)
                self.assertNotEqual(p.returncode,0)
                return False
            t.health=startup_failure
            with self.assertRaisesRegex(ValueError,"target health failed"):
                t.activate("current",1)
            self.assertIsNone(t.state()["pending"])
            self.assertEqual(t.state()["active"],"previous")
            # A replaced advisory symlink cannot influence the launched object.
            (root/"active").unlink()
            (root/"active").symlink_to("current")
            t.health=health
            self.assertTrue(t.probe_active())
            self.assertEqual(seen[-1],digest(root/"previous"))
            obj=root/"objects"/t.state()["object"]/"binary"
            obj.chmod(0o600)
            original=obj.read_bytes()
            try:
                obj.write_bytes(b"replacement")
                with self.assertRaisesRegex(ValueError,"admission mismatch"):
                    t.probe_active()
            finally:
                obj.write_bytes(original)
                obj.chmod(0o400)
            def failed(binary):
                return False
            t.health=failed
            with self.assertRaisesRegex(ValueError,"recovery health failed"):
                t.activate("current",1)
            self.assertEqual(t.state()["pending"],"current")
            t.health=health
            self.assertEqual(t.recover()["active"],"previous")
            self.assertIsNone(t.state()["pending"])
