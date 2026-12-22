import tempfile,unittest,subprocess,os
from pathlib import Path
from authority_lifecycle import CheckpointLedger,snapshot
from authority_checkpoint_store import CheckpointStore
from authority_key_generation import KeyGeneration
from external_authority_fixture import actual,RID
import external_artifact_authority as ea
from archive_provenance import digest
from source_provenance import canonical
import json

class RecoveryTest(unittest.TestCase):
    def test_commit_faults(self):
        e=Path(Path('/tmp/tunnel-l65c-final.latest').read_text().strip())
        helper=e/'helper';pin=(e/'helper-pin').read_text().strip();signer=e/'signer'
        keys={k:subprocess.check_output([str(signer),k,'public']) for k in ('root','next')}
        # Collector is distinct from both authority keys; use next for receipt in this fixture.
        for fault in ('before','after','crash-before','crash-after'):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as d:
                p=Path(d); db=p/'registry'; ext=p/'external'
                def sign(k,raw,domain=None):
                    f=p/'payload';f.write_bytes(raw)
                    return subprocess.check_output([str(signer),k,str(f)]+([domain] if domain else []))
                ea.provision(db,RID,keys['root'],pin)
                legacy=ea.Ledger(db,RID,keys['root'],helper,pin)
                expected,inputs=actual()
                raw=ea.grant_bytes(RID,expected,pin);legacy.register(raw,sign('root',raw))
                def ledger():return CheckpointLedger(db,RID,keys['root'],helper,pin,receipt_key=keys['next'])
                l=ledger()
                with self.assertRaisesRegex(ValueError,'guarded'):legacy.accept(expected.challenge,inputs)
                CheckpointStore.provision(ext,RID,digest(snapshot(l)))
                def store():return CheckpointStore(ext,RID,lambda r:sign('next',r,'receipt'),lambda _:True,helper_path=helper,helper_pin=pin)
                s=store();KeyGeneration(s,helper,pin).initialize(keys['root'])
                def auth(r):return 0,sign('root',canonical(dict(schemaVersion=1,generation=0,receipt=json.loads(r))),'transition')
                class Fault:
                    require=s.require
                    def recover(self,r,**kw):
                        if fault in ('after','crash-after'):s.recover(r,**kw)
                        if fault.startswith('crash-'):os._exit(73)
                        raise RuntimeError('injected loss')
                if fault.startswith('crash-'):
                    pid=os.fork()
                    if pid==0:
                        try:l.accept_guarded(expected.challenge,inputs,Fault(),authorize_transition=auth)
                        finally:os._exit(74)
                    _,status=os.waitpid(pid,0)
                    self.assertEqual(os.waitstatus_to_exitcode(status),73)
                else:
                    with self.assertRaisesRegex(RuntimeError,'injected'):l.accept_guarded(expected.challenge,inputs,Fault(),authorize_transition=auth)
                with self.assertRaisesRegex(ValueError,'pending transition'):
                    legacy.register(raw,sign('root',raw))
                from authority_key_generation import rotation_bytes
                rotation=rotation_bytes(RID,0,keys['root'],keys['next'])
                with self.assertRaisesRegex(ValueError,'checkpoint migration'):
                    ea.rotate_root(legacy,0,keys['next'],sign('root',rotation,'rotation'),sign('next',rotation,'rotation'))
                l=ledger();s=store()
                with self.assertRaises(ValueError):l.recover_pending(s,authorize_transition=lambda r:(0,bytes(64)))
                result,receipt,sig=l.recover_pending(s,authorize_transition=auth)
                s.require(RID,digest(snapshot(l)))
                with self.assertRaisesRegex(ValueError,'no pending'):l.recover_pending(s,authorize_transition=auth)
                with self.assertRaisesRegex(ValueError,'CAS'):s.advance(receipt,generation=0,signature=auth(receipt)[1])
