"""Local L6.5b actual-process replay and external grant acceptance fixtures."""
from dataclasses import replace
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import archive_provenance as ap
import external_artifact_authority as ea
import integrated_artifact_provenance as ip
from integrated_artifact_fixture import A,C,check,historical,manifest,reject,save
from source_provenance import canonical

ROOT=Path(__file__).resolve().parent.parent
OLD=Path("/tmp/tunnel-l65.m6pv7p69")
RID=ap.digest(b"L6.5b local registry A")
RID2=ap.digest(b"L6.5b local registry B")


def pins(path, expected):
    raw=(path/"SHA256SUMS").read_bytes()
    if ap.digest(raw)!=expected: raise ValueError("historical manifest pin mismatch")
    return {p.removeprefix("./"):h for h,p in (row.split("  ",1) for row in raw.decode().splitlines())}


def actual():
    return historical("runtime",pins(A,"7fd3da48d432cf6b104721e3935df9c9df8de7525e1205b1addc1b09519f4c38"),
                      pins(C,"0e2f6e4cca47df942d72c70a2d8fd45f154928c63eaa9be97b3982c7afd95a42"))


def signer_path():
    p=OLD/"fixture-signer"
    if ap.digest(p.read_bytes())!=pins(OLD,"8908ba0871dd243a3733d75948e85c63b47654435243d4d4f7f0b1ab756bafc4")["fixture-signer"]:
        raise ValueError("historical signer pin mismatch")
    return p


def new_evidence(out,e,i,label):
    p=out/label;p.mkdir()
    nonce=ap.digest(("L6.5b "+label).encode())
    subprocess.run([str(signer_path()),str(A/"source.json"),str(A/"runtime.build.json"),str(A/"runtime"),nonce,str(p)],check=True)
    check((p/"artifact-record.json").read_bytes()==i.artifact,label+" stable artifact identity")
    signed=p/"signed-config.json"
    return replace(e,challenge=nonce),replace(i,signed_config=signed.read_bytes()),signed


def worker(args):
    db,rid,key,helper,pin,challenge,signed,mode=args
    ledger=ea.Ledger(Path(db),rid,bytes.fromhex(key),Path(helper),pin)
    _,i=actual()
    if signed!="-": i=replace(i,signed_config=Path(signed).read_bytes())
    if mode=="race":
        orig=ledger._consume
        def barrier(*args):
            print("BARRIER",flush=True)
            if sys.stdin.readline()!="go\n": raise ValueError("barrier cancelled")
            return orig(*args)
        ledger._consume=barrier
    if mode in ("before-commit","after-commit"):
        real=ledger._connect
        class Connection:
            def __init__(self,c): self.c=c
            def execute(self,sql,*args):
                if sql=="COMMIT" and mode=="before-commit": os._exit(72)
                result=self.c.execute(sql,*args)
                if sql=="COMMIT" and mode=="after-commit": os._exit(73)
                return result
            def close(self): self.c.close()
        ledger._connect=lambda:Connection(real())
    try:
        record=ledger.accept(challenge,i)
        print("ACCEPT "+ap.digest(record),flush=True)
    except ValueError as exc:
        print("REJECT "+str(exc),flush=True)
        sys.exit(2)


def main():
    if len(sys.argv)!=5: raise ValueError("usage: fixture out helper helper-pin grant-signer")
    out=Path(sys.argv[1]).resolve(strict=True);helper=Path(sys.argv[2]).resolve(strict=True)
    pin=sys.argv[3];signer=Path(sys.argv[4]).resolve(strict=True)
    a=manifest(A,"SHA256SUMS","7fd3da48d432cf6b104721e3935df9c9df8de7525e1205b1addc1b09519f4c38")
    c=manifest(C,"SHA256SUMS","0e2f6e4cca47df942d72c70a2d8fd45f154928c63eaa9be97b3982c7afd95a42")
    root=subprocess.check_output([str(signer),"root","public"])
    e,i=historical("runtime",a,c)
    check(root!=e.public_key and len(root)==32,"independent external root versus collector")
    # Persist registry grant/consumption evidence outside the repository.
    private=out/"registry";private.mkdir(mode=0o700)
    db=private/"authority.sqlite"
    ea.provision(db,RID,root,pin)
    def ledger(path=db,rid=RID,key=root,hpin=pin):
        return ea.Ledger(path,rid,key,helper,hpin)
    x=ledger()
    grants=out/"grants";grants.mkdir()
    def sign(raw,label,who="root"):
        p=grants/(label+".json");p.write_bytes(raw)
        sig=subprocess.check_output([str(signer),who,str(p)])
        (grants/(label+".sig")).write_bytes(sig)
        return sig
    def register(ex,label,registry=x,rid=RID):
        raw=ea.grant_bytes(rid,ex,pin);sig=sign(raw,label)
        check(registry.register(raw,sig)==ex.challenge,label+" registered external grant")
        return raw,sig
    def cmd(challenge,signed="-",mode="normal"):
        return [sys.executable,"-B",str(Path(__file__).resolve()),"--worker",str(db),RID,root.hex(),str(helper),pin,challenge,str(signed),mode]
    def run(label,challenge,signed="-",mode="normal",rc=0,marker=None):
        result=subprocess.run(cmd(challenge,signed,mode),stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,check=False)
        (out/(label+".log")).write_text(result.stdout)
        check(result.returncode==rc and (marker is None or marker in result.stdout),label+" actual worker exit "+str(result.returncode))
        return result
    reject(lambda:x.accept(e.challenge,i),"unknown authority challenge","unregistered valid collector evidence")
    raw,sig=register(e,"original")
    reject(lambda:x.register(raw,sig),"already registered","duplicate grant before use")
    bad=replace(i,signed_config=i.signed_config+b" ")
    reject(lambda:x.accept(e.challenge,bad),"upstream artifact authority rejected","invalid signature does not consume")
    full_e,full_i=historical("full",a,c)
    reject(lambda:x.accept(e.challenge,full_i),"independent digest","cross-flavor evidence cannot choose expectation")
    record=x.accept(e.challenge,i);save(out,"original",e,record)
    reject(lambda:ledger().accept(e.challenge,i),"durable exchange replay","new verifier instance replay")
    run("restart-replay",e.challenge,rc=2,marker="durable exchange replay")
    reject(lambda:x.register(raw,sig),"already registered","duplicate grant after consumption")
    # Root authority cannot be substituted by collector or caller-provided pins.
    f,fi,fs=new_evidence(out,e,i,"authority-negative")
    fr=ea.grant_bytes(RID,f,pin)
    fsig=sign(fr,"valid-unregistered")
    reject(lambda:x.register(fr,sign(fr,"collector-forgery","collector")),"signature rejected","collector cannot issue external grant")
    reject(lambda:x.register(fr,fsig[:-1]+bytes([fsig[-1]^1])),"signature rejected","tampered root signature")
    altered=ea.grant_bytes(RID,replace(f,license_report_sha256="1"*64),pin)
    reject(lambda:x.register(altered,fsig),"signature rejected","replacement expectation not authorized")
    reject(lambda:x.register(fr+b" ",fsig),"noncanonical","noncanonical authorization")
    same=ea.grant_bytes(RID,replace(f,public_key=root),pin)
    reject(lambda:x.register(same,sign(same,"same-role")),"keys must differ","root cannot be collector")
    wronghelper=ea.grant_bytes(RID,f,"1"*64)
    reject(lambda:x.register(wronghelper,sign(wronghelper,"wrong-helper")),"identity mismatch","grant helper mismatch")
    reject(lambda:x.accept(f.challenge,fi),"unknown authority challenge","forged grants never registered")
    try: ea.provision(db,RID,root,pin)
    except FileExistsError: check(True,"existing registry cannot be reprovisioned")
    else: raise AssertionError("registry recreated")
    reject(lambda:ledger(rid=RID2),"identity mismatch","wrong registry ID")
    reject(lambda:ledger(key=e.public_key),"identity mismatch","wrong external root")
    reject(lambda:ledger(path=private/"missing"),"unavailable","missing registry not created")
    check(not (private/"missing").exists(),"missing registry remains absent")
    link=private/"link";link.symlink_to(db)
    reject(lambda:ledger(path=link),"private regular registry","registry symlink rejected")
    link.unlink()
    # Same root, distinct registry identity; old grant is not portable.
    db2=private/"other.sqlite";ea.provision(db2,RID2,root,pin)
    other=ledger(db2,RID2)
    reject(lambda:other.register(raw,sig),"identity mismatch","cross-registry grant replay")
    reject(lambda:other.accept(e.challenge,i),"unknown authority challenge","cross-registry evidence replay")

    # Real processes verify independently, wait at the final CAS, then compete.
    re,ri,rs=new_evidence(out,e,i,"race")
    register(re,"race")
    workers=[subprocess.Popen(cmd(re.challenge,rs,"race"),stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True) for _ in range(2)]
    prefixes=[]
    try:
        for p in workers:
            prefix=""
            for line in iter(p.stdout.readline,""):
                prefix+=line
                if line=="BARRIER\n": break
            check(prefix.endswith("BARRIER\n"),"worker reached actual post-verification barrier")
            prefixes.append(prefix)
        for p in workers:
            p.stdin.write("go\n");p.stdin.flush()
        outcomes=[]
        for n,p in enumerate(workers):
            rest,_=p.communicate()
            (out/f"race-worker-{n}.log").write_text(prefixes[n]+rest)
            outcomes.append((p.returncode,rest))
        check(sorted(n for n,_ in outcomes)==[0,2] and
              any("ACCEPT " in s for _,s in outcomes) and any("durable exchange replay" in s for _,s in outcomes),
              "two-process atomic single acceptance")
    finally:
        for p in workers:
            if p.poll() is None: p.kill();p.wait()
    run("race-restart",re.challenge,rs,rc=2,marker="durable exchange replay")

    # Kill at the actual transaction COMMIT boundary, no sleeps.
    pre,pi,ps=new_evidence(out,e,i,"before")
    register(pre,"before")
    run("crash-before-commit",pre.challenge,ps,"before-commit",72)
    run("restart-before-commit",pre.challenge,ps,rc=0,marker="ACCEPT ")
    run("restart-after-retry",pre.challenge,ps,rc=2,marker="durable exchange replay")
    post,poi,pos=new_evidence(out,e,i,"after")
    register(post,"after")
    run("crash-after-commit",post.challenge,pos,"after-commit",73)
    run("restart-after-commit",post.challenge,pos,rc=2,marker="durable exchange replay")
    # Verify state and persisted digests (not just exit codes).
    with sqlite3.connect(db) as cdb:
        rows=cdb.execute("SELECT challenge,accepted_sha256 FROM grants ORDER BY challenge").fetchall()
        check(len(rows)==4 and all(ip.valid_pin(d) for _,d in rows),"four durable consumed challenges")
        check(dict(rows)[e.challenge]==ap.digest(record),"persisted exact accepted record digest")
        check(cdb.execute("PRAGMA integrity_check").fetchone()==("ok",),"registry integrity")
    (out/"registry-state.json").write_bytes(canonical(dict(rows)))
    print("PASS L6.5b external authority acceptance",flush=True)


if __name__=="__main__":
    if len(sys.argv)>1 and sys.argv[1]=="--worker": worker(sys.argv[2:])
    else: main()
