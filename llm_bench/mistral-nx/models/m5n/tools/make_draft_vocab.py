#!/usr/bin/env python3
"""Generate an FR-Spec reduced draft vocabulary for Mistral 5 Nano (Tekken 262,144 vocab).
Includes all special/control/single-byte tokens (0..1279), all Japanese/CJK/fullwidth tokens (~17.3K),
and the top frequency-ordered ASCII/Latin/code tokens up to TARGET_SIZE (default 49152).
Usage: python3 make_draft_vocab.py <model.gguf> [target_size] > mtp-draft-vocab-nemochonk-48k.txt
"""
import struct, sys

path = sys.argv[1]
target = int(sys.argv[2]) if len(sys.argv) > 2 else 49152

with open(path, "rb") as f:
    u32 = lambda: struct.unpack("<I", f.read(4))[0]
    u64 = lambda: struct.unpack("<Q", f.read(8))[0]
    def s(): return f.read(u64()).decode("utf-8", "replace")
    SZ = {0:1,1:1,2:2,3:2,4:4,5:4,6:4,7:1,10:8,11:8,12:8}
    def skip(t):
        if t in SZ: f.read(SZ[t])
        elif t == 8: s()
        elif t == 9:
            at = u32(); n = u64()
            if at in SZ: f.read(SZ[at] * n)
            else:
                for _ in range(n): skip(at)
    assert f.read(4) == b"GGUF"; u32(); nt = u64(); nkv = u64()
    tokens = None; ttypes = None
    for _ in range(nkv):
        k = s(); t = u32()
        if k == "tokenizer.ggml.tokens":
            at = u32(); n = u64(); tokens = [s() for _ in range(n)]
        elif k == "tokenizer.ggml.token_type":
            at = u32(); n = u64(); ttypes = [u32() for _ in range(n)]
        else:
            skip(t)

bs = list(range(ord("!"), ord("~")+1)) + list(range(ord("¡"), ord("¬")+1)) + list(range(ord("®"), ord("ÿ")+1))
cs = bs[:]; n = 0
for b in range(256):
    if b not in bs: bs.append(b); cs.append(256+n); n += 1
dec = {chr(c): b for b, c in zip(bs, cs)}
def decode_tok(t):
    try: return bytes(dec[ch] for ch in t).decode("utf-8", "replace")
    except KeyError: return t

selected = set()
for i, t in enumerate(tokens):
    if i < 1280 or (ttypes and ttypes[i] in (3, 4, 5, 6)):
        selected.add(i)
for i, t in enumerate(tokens):
    dt = decode_tok(t)
    if any(('\u3000' <= c <= '\u30ff') or ('\u4e00' <= c <= '\u9fff') or ('\uff00' <= c <= '\uffef') for c in dt):
        selected.add(i)
for i, t in enumerate(tokens):
    if len(selected) >= target:
        break
    if i in selected:
        continue
    dt = decode_tok(t)
    if dt and all(ord(c) < 256 for c in dt):
        selected.add(i)

for i in sorted(selected):
    print(i)
