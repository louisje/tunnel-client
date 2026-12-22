"""Supplemental real ledger flavor, grant CAS and unavailable-store checks."""
from dataclasses import replace
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import archive_provenance as ap
import external_artifact_authority as ea
from external_authority_fixture import A,C,RID2,historical,pins,new_evidence
from integrated_artifact_fixture import check,reject,save


def main():
    if len(sys.argv)!=5: raise ValueError("usage: fixture out helper helper-pin grant-signer")
    out=Path(sys.argv[1]).resolve(strict=True);helper=Path(sys.argv[2]).resolve(strict=True)
    pin=sys.argv[3];signer=Path(sys.argv[4]).resolve(strict=True)
    root=subprocess.check_output([str(signer),"root","public"])
    a=pins(A,"7fd3da48d432cf6b104721e3935df9c9df8de7525e1205b1addc1b09519f4c38")
    c=pins(C,"0e2f6e4cca47df942d72c70a2d8fd45f154928c63eaa9be97b3982c7afd95a42")
    private=out/"registry";private.mkdir(mode=0o700);db=private/"authority.sqlite"
    ea.provision(db,RID2,root,pin)
    def v(path=db): return ea.Ledger(path,RID2,root,helper,pin)
    def grant(e,label):
        raw=ea.grant_bytes(RID2,e,pin);p=out/(label+".grant.json");p.write_bytes(raw)
        sig=subprocess.check_output([str(signer),"root",str(p)])
        (out/(label+".grant.sig")).write_bytes(sig)
        return raw,sig
    data={f:historical(f,a,c) for f in ap.BINARIES}
    for f,(e,i) in data.items():
        raw,sig=grant(e,f)
        check(v().register(raw,sig)==e.challenge,f+" independently authorized")
        for other,(_,oi) in data.items():
            if f!=other:
                reject(lambda:v().accept(e.challenge,oi),"independent digest",f+" rejects "+other+" evidence")
        record=v().accept(e.challenge,i);save(out,f,e,record)
        reject(lambda:v().accept(e.challenge,i),"durable exchange replay",f+" durable replay")
    e,i=data["runtime"]
    fresh,fi,signed=new_evidence(out,e,i,"cas-replacement")
    raw,sig=grant(fresh,"cas")
    v().register(raw,sig)
    alt,altsig=grant(replace(fresh,license_report_sha256="1"*64),"cas-alternate")
    worker=Path(__file__).resolve().with_name("external_authority_fixture.py")
    cmd=[sys.executable,"-B",str(worker),"--worker",str(db),RID2,root.hex(),str(helper),pin,
         fresh.challenge,str(signed),"race"]
    p=subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
    prefix=""
    try:
        for line in iter(p.stdout.readline,""):
            prefix+=line
            if line=="BARRIER\n": break
        check(prefix.endswith("BARRIER\n"),"actual post-verification barrier before grant replacement")
        # Deliberate privileged fixture mutation; not a supported operator API.
        # Even a differently root-signed row must not commit the old verdict.
        with sqlite3.connect(db) as conn:
            conn.execute("UPDATE grants SET grant=?,signature=? WHERE challenge=?",(alt,altsig,fresh.challenge))
        p.stdin.write("go\n");p.stdin.flush();rest,_=p.communicate()
        (out/"cas-worker.log").write_text(prefix+rest)
        check(p.returncode==2 and "grant replacement" in rest,"exact grant CAS rejects stale verified authority")
    finally:
        if p.poll() is None:p.kill();p.wait()
    with sqlite3.connect(db) as conn:
        state=conn.execute("SELECT accepted_sha256 FROM grants WHERE challenge=?",(fresh.challenge,)).fetchone()
        check(state==(None,),"no acceptance published after grant replacement")
        conn.execute("UPDATE grants SET grant=?,signature=? WHERE challenge=?",(raw,sig,fresh.challenge))
    check(bool(v().accept(fresh.challenge,fi)),"controlled restore allows valid unconsumed exchange")
    corrupt=private/"corrupt.sqlite";corrupt.write_bytes(b"not a database");corrupt.chmod(0o600)
    reject(lambda:v(corrupt),"unavailable","corrupt registry fail closed")
    check(corrupt.read_bytes()==b"not a database","corrupt registry not recreated")
    hard=private/"hard";os.link(db,hard)
    reject(lambda:v(),"private regular registry","hard-linked registry rejected")
    hard.unlink()
    db.chmod(0o644)
    reject(lambda:v(),"private regular registry","overbroad registry permissions rejected")
    db.chmod(0o600)
    with sqlite3.connect(db) as conn:
        rows=conn.execute("SELECT challenge,accepted_sha256 FROM grants ORDER BY challenge").fetchall()
        check(len(rows)==4 and all(d is not None for _,d in rows),"supplemental registry final states consumed")
    print("PASS L6.5b supplemental authority acceptance",flush=True)


if __name__=="__main__":
    main()
