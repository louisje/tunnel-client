"""Opt-in checkpoint primitives. Fresh external pin is a trust prerequisite."""
import json
import sqlite3
from contextlib import closing
import archive_provenance as ap
from source_provenance import canonical
import external_artifact_authority as ea

def snapshot(ledger):
    """Consistent logical state, including consumed challenges and authority."""
    with closing(ledger._connect()) as db:
        db.execute("BEGIN")
        return snapshot_connection(db)

def verify_checkpoint(ledger, trusted_digest):
    """Caller must obtain the latest digest independently; no local fallback."""
    if not ea.ip.valid_pin(trusted_digest) or ap.digest(snapshot(ledger))!=trusted_digest:
        raise ValueError("external checkpoint mismatch")

def receipt_bytes(registry_id, challenge, record_digest, checkpoint_digest):
    """Canonical receipt payload; external signature is required separately."""
    if not all(ea.ip.valid_pin(x) for x in (registry_id,challenge,record_digest,checkpoint_digest)):
        raise ValueError("invalid receipt identity")
    return canonical(dict(schemaVersion=1,kind="external-acceptance-receipt",
                          registryID=registry_id,challenge=challenge,
                          recordSHA256=record_digest,checkpointSHA256=checkpoint_digest))

def verify_receipt(ledger, challenge, record_digest, checkpoint_digest, signature, receipt_key):
    import struct
    if type(receipt_key) is not bytes or len(receipt_key)!=32 or receipt_key==ledger._root_key:
        raise ValueError("independent receipt key required")
    if type(signature) is not bytes or len(signature)!=64:
        raise ValueError("invalid receipt signature")
    raw=receipt_bytes(ledger._registry_id,challenge,record_digest,checkpoint_digest)
    frame=b"".join(struct.pack(">I",len(p))+p for p in (receipt_key,raw,signature))
    result=ea.ip.execute_helper(ledger._helper,frame,("--verify-receipt",))
    if result.returncode or result.stdout!=b"authority-receipt-v1":
        raise ValueError("receipt signature rejected")
    verify_checkpoint(ledger,checkpoint_digest)
    with closing(ledger._connect()) as db:
        row=db.execute("SELECT accepted_sha256 FROM grants WHERE challenge=?",(challenge,)).fetchone()
    if row!=(record_digest,):
        raise ValueError("receipt acceptance mismatch")
    return raw

def guarded_rotation_bytes(registry_id, generation, old, new):
    """Bind root-rotation signatures to this operation, not a key-store rotation."""
    import json
    from authority_key_generation import rotation_bytes

    rotation = json.loads(rotation_bytes(registry_id, generation, old, new))
    rotation["kind"] = "guarded-registry-root-rotation"
    return canonical(rotation)


class CheckpointLedger(ea.Ledger):
    """Opt-in guarded acceptance; external checkpoint service must serialize
    transitions and durably advance its independent state before delivery.
    No claim of protection against bypass through the legacy Ledger API.
    """
    def __init__(self, path, registry_id, root_key, trusted_helper, helper_sha256, *, receipt_key):
        super().__init__(path, registry_id, root_key, trusted_helper, helper_sha256)
        if type(receipt_key) is not bytes or len(receipt_key)!=32 or receipt_key in (bytes(32),root_key):
            raise ValueError("independent pinned receipt key required")
        self._receipt_key=receipt_key
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS pending_transition (singleton INTEGER PRIMARY KEY CHECK(singleton=1), receipt BLOB NOT NULL, result BLOB NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS completed_delivery (challenge TEXT PRIMARY KEY, receipt BLOB NOT NULL, result BLOB NOT NULL, signature BLOB NOT NULL)")
            db.execute("COMMIT")

    def accept(self, challenge, inputs):
        raise ValueError("guarded acceptance required")

    def accept_guarded(self, challenge, inputs, authority, *, authorize_transition=None):
        expected, raw, sig = self._load(challenge)
        if expected.public_key == self._receipt_key:
            raise ValueError("receipt and collector keys must differ")
        result = ea.ip.Verifier(expected,self._helper_path,self._helper_sha256).capture(inputs)
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            self._require_current_root(db)
            db.execute("CREATE TABLE IF NOT EXISTS pending_transition (singleton INTEGER PRIMARY KEY CHECK(singleton=1), receipt BLOB NOT NULL, result BLOB NOT NULL)")
            if db.execute("SELECT 1 FROM pending_transition").fetchone():
                raise ValueError("pending transition recovery required")
            self._require_delivery_capacity(db)
            before = snapshot_connection(db)
            authority.require(self._registry_id, ap.digest(before))
            cursor = db.execute("UPDATE grants SET accepted_sha256=? WHERE challenge=? AND grant=? AND signature=? AND accepted_sha256 IS NULL",
                                (ap.digest(result),challenge,raw,sig))
            if cursor.rowcount != 1:
                raise ValueError("durable exchange replay or grant replacement")
            after = snapshot_connection(db)
            receipt = canonical(dict(schemaVersion=1,registryID=self._registry_id,
                challenge=challenge,recordSHA256=ap.digest(result),
                beforeSHA256=ap.digest(before),afterSHA256=ap.digest(after)))
            db.execute("INSERT INTO pending_transition VALUES (1,?,?)",(receipt,result))
            db.execute("COMMIT")
            # External failure after local commit deliberately burns the challenge.
            # The service must independently authenticate the transition.
            return self.recover_pending(authority,authorize_transition=authorize_transition)

    def stage_root_rotation(self, authority, generation, new_key, old_signature, new_signature):
        """Commit root and checkpoint migration journal together.

        Resume with the independently authorized new root via recover_pending.
        The checkpoint authority authorizes the exact journaled transition.
        """
        from authority_key_generation import verify

        old = self._root_key
        if new_key == self._receipt_key:
            raise ValueError("root and receipt keys must differ")
        rotation = guarded_rotation_bytes(self._registry_id, generation, old, new_key)
        verify(self._helper, old, rotation, old_signature, "rotation")
        verify(self._helper, new_key, rotation, new_signature, "rotation")
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            self._require_current_root(db)
            if db.execute("SELECT 1 FROM pending_transition").fetchone():
                raise ValueError("pending transition recovery required")
            self._require_delivery_capacity(db)
            before = ap.digest(snapshot_connection(db))
            authority.require(self._registry_id, before)
            ea.apply_root_rotation(db, generation, old, new_key)
            after = ap.digest(snapshot_connection(db))
            transition = canonical(dict(
                schemaVersion=1, registryID=self._registry_id,
                challenge=ap.digest(b"guarded-root-rotation-v1\x00" + rotation),
                recordSHA256=ap.digest(rotation), beforeSHA256=before,
                afterSHA256=after,
            ))
            db.execute("INSERT INTO pending_transition VALUES (1,?,?)", (transition, rotation))
            db.execute("COMMIT")
        return transition

    def _require_current_root(self, db):
        root = db.execute("SELECT root_sha256 FROM meta WHERE singleton=1").fetchone()
        if root != (ap.digest(self._root_key),):
            raise ValueError("authority root changed")

    def recover_pending(self,authority,*,authorize_transition=None):
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            self._require_current_root(db)
            row=db.execute("SELECT receipt,result FROM pending_transition WHERE singleton=1").fetchone()
            if row is None: raise ValueError("no pending transition")
            receipt,result=row
            import json
            r=json.loads(receipt)
            if ap.digest(snapshot_connection(db))!=r["afterSHA256"] or ap.digest(result)!=r["recordSHA256"]:
                raise ValueError("pending transition state mismatch")
            kwargs={}
            if authorize_transition is not None:
                generation,signature=authorize_transition(receipt)
                kwargs=dict(generation=generation,signature=signature)
            signed = authority.recover(receipt,**kwargs)
            import struct
            if type(signed) is not bytes or len(signed)!=64:
                raise ValueError("invalid external receipt signature")
            frame=b"".join(struct.pack(">I",len(p))+p for p in (self._receipt_key,receipt,signed))
            verified=ea.ip.execute_helper(self._helper,frame,("--verify-receipt",))
            if verified.returncode or verified.stdout!=b"authority-receipt-v1":
                raise ValueError("external receipt signature rejected")
            self._require_delivery_capacity(db)
            db.execute("INSERT INTO completed_delivery VALUES (?,?,?,?)",
                       (r["challenge"], receipt, result, signed))
            db.execute("DELETE FROM pending_transition WHERE singleton=1")
            db.execute("COMMIT")
            return result,receipt,signed

    @staticmethod
    def _require_delivery_capacity(db):
        if db.execute("SELECT COUNT(*) FROM completed_delivery").fetchone()[0] >= 8192:
            raise ValueError("receipt delivery capacity exhausted")

    def recover_delivery(self, challenge, expected_record_sha256, authority):
        """Return the committed response to an already authorized caller.

        The caller supplies its independently known record digest and trusted
        checkpoint authority. This is read-only and can return the same receipt
        repeatedly. Caller authentication belongs at the transport boundary.
        """
        from authority_key_generation import verify

        if not all(ea.ip.valid_pin(value) for value in (challenge, expected_record_sha256)):
            raise ValueError("invalid delivery identity")
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            self._require_current_root(db)
            if db.execute("SELECT 1 FROM pending_transition").fetchone():
                raise ValueError("pending transition recovery required")
            row = db.execute(
                "SELECT receipt,result,signature FROM completed_delivery WHERE challenge=?",
                (challenge,),
            ).fetchone()
            if row is None:
                raise ValueError("no committed delivery")
            receipt, result, signature = row
            verify(self._helper, self._receipt_key, receipt, signature, "receipt")
            record = json.loads(receipt)
            if (record["registryID"], record["challenge"], record["recordSHA256"],
                    ap.digest(result)) != (self._registry_id, challenge, expected_record_sha256,
                                           expected_record_sha256):
                raise ValueError("receipt delivery identity mismatch")
            authority.require(self._registry_id, ap.digest(snapshot_connection(db)))
            return result, receipt, signature


def snapshot_connection(db):
    meta=db.execute("SELECT version,registry_id,root_sha256,helper_sha256 FROM meta").fetchone()
    rows=db.execute("SELECT challenge,grant,signature,accepted_sha256 FROM grants ORDER BY challenge LIMIT ?",(ea.MAX_CHALLENGES+1,)).fetchall()
    if len(rows)>ea.MAX_CHALLENGES:
        raise ValueError("registry capacity exceeded")
    state = dict(schemaVersion=1,meta=list(meta),grants=[
        [challenge,ap.digest(grant),ap.digest(sig),accepted]
        for challenge,grant,sig,accepted in rows])
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='root_generation' AND type='table'").fetchone():
        state["rootGeneration"] = db.execute("SELECT generation FROM root_generation WHERE singleton=1").fetchone()[0]
        state["rootHistory"] = [key for (key,) in db.execute("SELECT key_sha256 FROM root_history ORDER BY key_sha256")]
    return canonical(state)
