"""Exercise memory.max in a disposable user service; never allocate outside the limit."""
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from authority_host_policy import inspect


def inside():
    report = inspect()
    if report['memory'] != str(64 << 20) or report['swap'] != '0' or report['noNewPrivs'] != 1:
        raise ValueError('memory isolation not effective')
    print('MEMORY_LIMIT_CONFIRMED', json.dumps(report), flush=True)
    blocks = []
    for _ in range(96):
        block = bytearray(1 << 20)
        for page in range(0, len(block), 4096):
            block[page] = 1
        blocks.append(block)
    raise ValueError('memory limit did not terminate the isolated process')


def main():
    proc = subprocess.run(['systemd-run', '--user', '--wait', '--pipe', '--collect',
        '-p', 'MemoryMax=64M', '-p', 'MemorySwapMax=0', '-p', 'TasksMax=8',
        '-p', 'NoNewPrivileges=yes', '/usr/bin/python3.11', '-I', '-B',
        str(Path(__file__).resolve()), 'inside'], capture_output=True, text=True)
    print(proc.stdout, end='')
    print(proc.stderr, end='')
    if proc.returncode == 0 or 'MEMORY_LIMIT_CONFIRMED' not in proc.stdout or 'oom-kill' not in proc.stderr:
        raise ValueError('kernel memory OOM enforcement not demonstrated')
    print('PASS isolated kernel memory OOM enforcement')


if __name__ == '__main__':
    inside() if len(sys.argv) > 1 and sys.argv[1] == 'inside' else main()
