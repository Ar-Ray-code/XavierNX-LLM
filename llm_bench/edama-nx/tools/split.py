#!/usr/bin/env python3
"""split.py <layers.json> <n_devices> [server_extra_mib]: contiguous layer counts per device (server last)
minimising the largest per-device bytes; the server also holds output.weight (+ extra MiB for logits/compute).
Prints counts for --tensor-split (llama.cpp layer split assigns layer i by cumulative count, output -> last device)."""
import json, sys, itertools
d = json.load(open(sys.argv[1])); L = d["layers"]; n = int(sys.argv[2]); extra = float(sys.argv[3]) if len(sys.argv) > 3 else 300
out = d["other"].get("output.weight", 0) + extra * 2**20
best = None
def rec(i, k, acc, counts):
    global best
    if k == 1:
        loads = acc + [sum(L[i:]) + out]; m = max(loads)
        if best is None or m < best[0]: best = (m, counts + [len(L) - i + 1], loads)
        return
    s = 0
    for j in range(i, len(L)):
        s += L[j]
        if best and s > best[0]: break
        rec(j + 1, k - 1, acc + [s], counts + [j + 1 - i])
rec(0, n, [], [])
print("tensor-split", ",".join(map(str, best[1])), "  (last count includes the output layer)")
print("GiB per device:", " ".join(f"{x/2**30:.2f}" for x in best[2]))
