"""Run inside an isolated systemd system service with CPUQuota=50%.

The administrator launches this as the unprivileged test UID. No service is
installed and no production process is contacted.
"""
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from authority_host_policy import enforce


def main():
    report = enforce(memory=64 << 20, pids=8, cpu_percent=50, nofile=64)
    root = Path('/sys/fs/cgroup') / report['cgroup'].lstrip('/')
    def stats():
        return dict(line.split() for line in (root / 'cpu.stat').read_text().splitlines())
    before = stats()
    start_cpu, start_wall = time.process_time(), time.monotonic()
    value = 1
    while time.process_time() - start_cpu < 1:
        for _ in range(4096):
            value = (value * 1664525 + 1013904223) & 0xffffffff
    after = stats()
    delta = int(after['nr_throttled']) - int(before['nr_throttled'])
    if delta <= 0:
        raise ValueError('kernel CPU throttling was not observed')
    print('PASS system CPU quota', json.dumps(dict(policy=report, throttledPeriods=delta,
          cpuSeconds=time.process_time()-start_cpu, wallSeconds=time.monotonic()-start_wall)), flush=True)


if __name__ == '__main__':
    main()
