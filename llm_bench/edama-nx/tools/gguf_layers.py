#!/usr/bin/env python3
"""gguf_layers.py <gguf header file> <total file size>: per-layer byte sizes (works on a partial download of the header)."""
import struct, sys, re, collections, json
f = open(sys.argv[1], "rb"); total = int(sys.argv[2])
u32 = lambda: struct.unpack("<I", f.read(4))[0]; u64 = lambda: struct.unpack("<Q", f.read(8))[0]
def s(): return f.read(u64()).decode("utf-8", "replace")
SZ = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}
meta = {}
def val(t):
    if t in SZ:
        b = f.read(SZ[t]); return int.from_bytes(b, "little") if t != 6 else struct.unpack("<f", b)[0]
    if t == 8: return s()
    if t == 9:
        at = u32(); n = u64(); out = [val(at) for _ in range(n)]
        return out if n < 200 else f"<array {n}>"
assert f.read(4) == b"GGUF"; v = u32(); nt = u64(); nkv = u64()
for _ in range(nkv): k = s(); meta[k] = val(u32())
align = meta.get("general.alignment", 32)
ts = []
for _ in range(nt):
    name = s(); nd = u32(); dims = [u64() for _ in range(nd)]; ty = u32(); off = u64(); ts.append((name, dims, ty, off))
start = (f.tell() + align - 1) // align * align; end = total - start
offs = sorted(t[3] for t in ts) + [end]; nxt = {o: offs[i + 1] for i, o in enumerate(offs[:-1])}
layer = collections.Counter(); other = collections.Counter(); types = collections.Counter()
for name, dims, ty, off in ts:
    b = nxt[off] - off; m = re.match(r"blk\.(\d+)\.", name)
    if m: layer[int(m.group(1))] += b
    else: other[name] += b
    types[ty] += b
arch = meta.get("general.architecture")
print(json.dumps({k: v for k, v in meta.items() if not k.startswith("tokenizer.ggml.") and "chat_template" not in k}, default=str)[:3000])
print("arch", arch, "tensors", nt, "layers", len(layer))
for k, b in other.most_common(): print(f"  {k:40s} {b/2**20:8.1f} MiB")
print("layers MiB:", " ".join(f"{i}:{layer[i]/2**20:.0f}" for i in sorted(layer)))
print("types MiB:", {k: round(b / 2**20) for k, b in types.most_common()})
print("total GiB %.2f  layers GiB %.2f" % (total / 2**30, sum(layer.values()) / 2**30))
json.dump({"layers": [layer[i] for i in sorted(layer)], "other": dict(other)}, open(sys.argv[1] + ".layers.json", "w"))
