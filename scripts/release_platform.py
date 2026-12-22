"""Release target contracts. Linux hosts run the isolated build backend."""
from dataclasses import dataclass
import platform

PLATFORMS = tuple(os_+"/"+arch for os_ in ("linux","darwin","windows")
                  for arch in ("amd64","arm64"))
FLAVORS = ("full","runtime","runtime-cloudflared")

@dataclass(frozen=True)
class Target:
    platform: str

    def __post_init__(self):
        if self.platform not in PLATFORMS:
            raise ValueError("unsupported release target")

    @property
    def goos(self): return self.platform.split("/")[0]
    @property
    def goarch(self): return self.platform.split("/")[1]
    @property
    def extension(self): return ".exe" if self.goos == "windows" else ""
    @property
    def go_setting(self): return "GOAMD64" if self.goarch == "amd64" else "GOARM64"
    @property
    def tool_directory(self): return self.goos+"_"+self.goarch

def build_host(system=None, machine=None):
    system = platform.system() if system is None else system
    machine = platform.machine() if machine is None else machine
    arch = {"x86_64":"amd64","amd64":"amd64","aarch64":"arm64","arm64":"arm64"}.get(machine.lower())
    os_ = {"Linux":"linux","Darwin":"darwin","Windows":"windows"}.get(system)
    if not os_ or not arch: raise ValueError("unsupported build host")
    return Target(os_+"/"+arch)

def disk_host():
    host=build_host()
    if host.goos != "linux": raise ValueError("disk backend requires Linux host")
    return host

def record_target(record):
    e=record["effective"]
    return Target(e["GOOS"]+"/"+e["GOARCH"])

def verification_mode(target, host=None):
    if not isinstance(target,Target): target=Target(target)
    host=host or disk_host()
    return "native" if target == host else "cross"


def verify_executable(raw, target):
    """Check the executable format and machine without executing target bytes."""
    import struct
    t=target if isinstance(target,Target) else Target(target)
    if t.goos=="linux":
        from toolchain_provenance import elf_static
        return elf_static(raw,t.goarch)
    if t.goos=="darwin":
        if len(raw)<32: raise ValueError("short Mach-O")
        magic,cpu,subtype,kind,ncmds,size=struct.unpack_from("<IIIIII",raw)
        if (magic,cpu,kind)!=(0xfeedfacf,{"amd64":0x01000007,"arm64":0x0100000c}[t.goarch],2) or 32+size>len(raw) or not ncmds:
            raise ValueError("Mach-O target mismatch")
    else:
        if len(raw)<64 or raw[:2]!=b"MZ": raise ValueError("PE header")
        offset=struct.unpack_from("<I",raw,60)[0]
        if offset<64 or offset+26>len(raw) or raw[offset:offset+4]!=b"PE\0\0":
            raise ValueError("PE signature")
        machine=struct.unpack_from("<H",raw,offset+4)[0]
        optional=struct.unpack_from("<H",raw,offset+24)[0]
        if machine!={"amd64":0x8664,"arm64":0xaa64}[t.goarch] or optional!=0x20b:
            raise ValueError("PE target mismatch")
    return {"platform":t.platform}


def recorded_mode(record):
    """Interpret the host bound to a build record; legacy records used ARM64."""
    host=Target(record["toolchain"].get("host","linux/arm64"))
    if host.goos!="linux": raise ValueError("invalid disk build host")
    return verification_mode(record_target(record),host)
