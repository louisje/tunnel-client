"""Fail-closed observational audit of executor-only strace records."""
import re,json,sys
PROC={"/proc/"+p for p in ("version_signature","cpuinfo","meminfo","stat","self/cgroup","self/maps","self/mountinfo","self/stat","sys/vm/overcommit_memory")}
FILES={"/closure/go/go.env","/closure/ui/project/package.json","/closure/ui/corepack/package.json","/closure/ui/corepack/dist/corepack.js","/closure/ui/corepack/dist/lib/corepack.cjs","/closure/ui/cache/v1/pnpm","/policy/go/telemetry/mode","/dev/null"}|{"/closure/ui/lib/"+p for p in ("libc.so.6","libdl.so.2","libgcc_s.so.1","libm.so.6","libpthread.so.0","libstdc++.so.6")}
PNPM="/closure/ui/cache/v1/pnpm/12.14.0/"
FILES|={PNPM+p for p in (".corepack","bin/pnpm.mjs","native-binary.mjs","package.json")}
EXE={"/closure/go/bin/go","/closure/ui/bin/node",PNPM+"pnpm-native"}
def audit(raw):
    count=0;violations=[];pending={};events=[];parents={};states={};sealed=set();dead=set();nested=set()
    for i,original in enumerate(raw.splitlines()):
        m=re.fullmatch(r"(\d+)\s+(.*)",original)
        if not m:violations.append(original);continue
        pid,line=m.groups()
        if line.endswith("<unfinished ...>"):
            if pid in pending:violations.append(original)
            pending[pid]=(i,line[:-len("<unfinished ...>")]);continue
        resumed=re.match(r"<\.\.\. (\w+) resumed>\s*(.*)",line)
        if resumed:
            prior=pending.pop(pid,None)
            if prior is None or not prior[1].startswith(resumed[1]+"("):violations.append(original);continue
            i,line=prior[0],prior[1]+resumed[2]
        elif pid in pending and not line.startswith("---"):violations.append(original);continue
        events.append((i,pid,line))
    violations.extend("unfinished PID "+pid for pid in pending)
    for _,pid,line in sorted(events):
        if not states:
            if not line.startswith('execve("/usr/bin/bwrap",'):violations.append("missing launcher root")
            states[pid]=False
        if pid not in states or pid in dead:
            violations.append("unknown or retired PID "+pid+": "+line);continue
        active=states[pid]
        birth=re.match(r"(?:clone3?|fork|vfork)\(.*\)\s+= (\d+)(?: /\* (\d+) in strace's PID NS \*/)?$",line)
        if birth:
            if pid in nested and birth[2] is None:
                violations.append("missing namespace translation "+pid+": "+line);continue
            child=birth[2] or birth[1]
            if child=="0" or child in states:violations.append("invalid child identity "+child)
            else:
                states[child]=active;parents[child]=pid
                if pid in nested or "CLONE_NEWPID" in line or birth[2] is not None:nested.add(child)
        if line.startswith("+++ "):dead.add(pid);continue
        exe=re.match(r'execve\("([^"\\]+)",',line)
        if re.match(r"execve(?:at)?\(",line) and line.endswith(" = 0"):
            if exe and exe[1] in EXE:states[pid]=True;sealed.add(pid)
            elif active or not exe or exe[1]!="/usr/bin/bwrap":violations.append(line)
        if not states[pid]:continue
        if re.search(r'AF_INET6?\b',line):violations.append(line)
        if not re.match(r'openat2?\(',line) or not re.search(r' = [0-9]+$',line):continue
        count+=1
        m=re.match(r'openat2?\(AT_FDCWD, "([^"\\]+)"',line)
        if not m or m[1] not in FILES|PROC:violations.append(line);continue
        if m[1]!="/dev/null" and re.search(r'O_WRONLY|O_RDWR|O_CREAT|O_TRUNC',line):violations.append(line)
    if not sealed:violations.append("missing sealed exec")
    return {"successfulOpens":count,"observedPids":sorted(states),"parents":parents,"sealedPids":sorted(sealed),"violations":violations}
if __name__=="__main__":
    from pathlib import Path
    results={p:audit(Path(p).read_text()) for p in sys.argv[1:]}
    print(json.dumps(results,indent=2));sys.exit(any(x["violations"] for x in results.values()))
