import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import subprocess
import sqlite3
import authority_lifecycle as al
import external_artifact_authority as ea
from external_authority_fixture import actual,RID,new_evidence
import archive_provenance as ap

class LifecycleTest(unittest.TestCase):
    def test_capacity_and_checkpoint(self):
        old=Path('/tmp/tunnel-l65b.KzAS2cLn')
        helper=old/'verify-helper'
        pin=(old/'helper-pin').read_text().strip()
        signer=old/'grant-signer'
        root=subprocess.check_output([str(signer),'root','public'])
        with tempfile.TemporaryDirectory() as d:
            p=Path(d); db=p/'registry'
            ea.provision(db,RID,root,pin)
            ledger=ea.Ledger(db,RID,root,helper,pin)
            initial=ap.digest(al.snapshot(ledger))
            e,i=actual()
            def register(e):
                raw=ea.grant_bytes(RID,e,pin)
                f=p/'grant';f.write_bytes(raw)
                ledger.register(raw,subprocess.check_output([str(signer),'root',str(f)]))
            with patch.object(ea,'MAX_CHALLENGES',1):
                register(e)
                fresh,fi,_=new_evidence(p,e,i,'capacity')
                with self.assertRaisesRegex(ValueError,'capacity exhausted'):register(fresh)
                ledger.accept(e.challenge,i)
                with self.assertRaisesRegex(ValueError,'capacity exhausted'):register(fresh)
                current=ap.digest(al.snapshot(ledger))
                al.verify_checkpoint(ledger,current)
                with self.assertRaisesRegex(ValueError,'checkpoint mismatch'):al.verify_checkpoint(ledger,initial)
                with sqlite3.connect(db) as c:
                    c.execute('UPDATE grants SET accepted_sha256=NULL')
                with self.assertRaisesRegex(ValueError,'checkpoint mismatch'):al.verify_checkpoint(ledger,current)
