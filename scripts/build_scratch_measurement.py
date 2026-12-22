"""Summarize sampled df -k usage from an isolated build rehearsal."""
import json
import sys

def peaks(lines):
    result = {}
    for line in lines:
        fields = line.split()
        if len(fields) != 6 or fields[-1] not in ("/scratch", "/work"):
            raise ValueError("invalid usage sample")
        used = int(fields[2])
        if used < 0:
            raise ValueError("negative usage")
        result[fields[-1]] = max(result.get(fields[-1], 0), used)
    if set(result) != {"/scratch", "/work"}:
        raise ValueError("missing mount samples")
    return result

if __name__ == "__main__":
    with open(sys.argv[1]) as stream:
        print(json.dumps(peaks(stream), sort_keys=True))
