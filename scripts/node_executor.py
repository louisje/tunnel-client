"""Scoped sealed Node probe executor; diagnostic override is explicit."""
import subprocess
from node_provenance import enforce_pin

def config_policy(raw):
    for line in raw.decode("utf-8").splitlines():
        active=line.split("#",1)[0].strip()
        if active.startswith(".") or "$" in active or "\\" in active or active.lower().startswith("module"):
            raise ValueError("unsupported OpenSSL external input")

def command(record,mount,args,diagnostic=False):
    enforce_pin(record,diagnostic)
    config_policy((__import__("pathlib").Path(mount)/"data/openssl.cnf").read_bytes())
    return ["/usr/bin/bwrap","--unshare-all","--die-with-parent","--cap-drop","ALL","--clearenv","--ro-bind",str(mount),"/closure","--proc","/proc","--dev","/dev","--tmpfs","/tmp","--setenv","TZ","UTC","--setenv","TZDIR","/closure/data","--setenv","OPENSSL_CONF","/closure/data/openssl.cnf","--setenv","LC_ALL","C","/closure/lib/ld-linux-aarch64.so.1","--inhibit-cache","--library-path","/closure/lib","/closure/bin/node",*args]
