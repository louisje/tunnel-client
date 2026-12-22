"""Load an externally provisioned policy pinned by a trusted deployment digest."""
import hashlib,json,os,stat,re
from source_provenance import canonical,unique_object

def load_policy(path,authority_digest):
    if not re.fullmatch(r"[0-9a-f]{64}",authority_digest):raise ValueError("authority digest")
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as f:
        st=os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_mode&0o222 or st.st_size>16384:raise ValueError("authority file")
        raw=f.read(16385)
    if hashlib.sha256(raw).hexdigest()!=authority_digest:raise ValueError("authority mismatch")
    v=json.loads(raw,object_pairs_hook=unique_object)
    if raw!=canonical(v) or set(v)-{"launcher_sha256"}!={"schemaVersion","expected_digest","go_version","node_pin","node_actual","pnpm_version","diagnostic","telemetry_sha256"} or type(v["schemaVersion"]) is not int or v["schemaVersion"]!=1 or type(v["diagnostic"]) is not bool:raise ValueError("authority schema")
    for k in ("node_pin","node_actual","pnpm_version"):
        if not isinstance(v[k],str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+",v[k]):raise ValueError("version policy")
    if not isinstance(v["go_version"],str) or not re.fullmatch(r"go[0-9]+\.[0-9]+\.[0-9]+",v["go_version"]):raise ValueError("Go policy")
    if not isinstance(v["expected_digest"],str) or not re.fullmatch(r"[0-9a-f]{64}",v["expected_digest"]):raise ValueError("manifest policy")
    if v["telemetry_sha256"]!=hashlib.sha256(b"off").hexdigest():raise ValueError("telemetry policy")
    if "launcher_sha256" in v and (not isinstance(v["launcher_sha256"],str) or not re.fullmatch(r"[0-9a-f]{64}",v["launcher_sha256"])):raise ValueError("launcher digest")
    return {k:x for k,x in v.items() if k!="schemaVersion"}

# Scoped historical diagnostic trust anchor, not a production deployment key.
HISTORICAL_DIGEST="516e52458f72f925cf9eb230439e8306511294908795e9fdc323fd178f48692f"
HISTORICAL_ORIGINS={"go":"fe0c63771d8d5581a469326fba11e36feafbf584ea01a6d70b78ec986f9dfa1f","ui":"7fbb421cf1a5cabba855226f06155d6a5dedad0bae01b8b57b9ae34f94e373d2"}
def historical_policy():
    return dict(expected_digest=HISTORICAL_DIGEST,go_version="go1.27.5",node_pin="22.23.3",node_actual="22.23.5",pnpm_version="12.14.0",diagnostic=True,telemetry_sha256=hashlib.sha256(b"off").hexdigest())
def verify_historical_metadata(raw):
    if hashlib.sha256(raw).hexdigest()!=HISTORICAL_DIGEST or json.loads(raw).get("origins")!=HISTORICAL_ORIGINS:
        raise ValueError("historical manifest mismatch")

PIN="ad5403e65b1373b8beaf225cbba8461a63581bb97e53dc491d464291922d0d8d"
PINS={"pnpm":{"package.json":"41d686782b9dd5373e7e22b3d3c0e0151e51cf00f28a31650ff640088e496528","pnpm-lock.yaml":"c36c70c1f989ca0df4a5c3c9b8fd9c5c0289a1907322d728044b0e67fbac4e93"},"go":{"go.mod":"96228530eba6b87139c65d24821e61c7604399e9fbcfe0d04141635df8794dac","go.sum":"0bc3ed6c0782aa9090e414e133f44c5f4cb8bc2ff942b89fc3298c52eee332fd"}}

def dependency_policy():
    return dict(historical_policy(),expected_digest=PIN)
