"""Minimal AES-128-CBC with PKCS#7 padding, in pure Python.

Some router web interfaces (for example Fiberhome ONTs) wrap their JSON API in
AES-CBC using a key derived from a session token that the router hands out in
clear text. This is protocol compatibility, not a security boundary, so a small
dependency-free implementation is enough. It is checked against the FIPS-197
and NIST SP 800-38A test vectors in tests/test_router.py.
"""
from __future__ import annotations


def _xtime(a):
    a <<= 1
    return (a ^ 0x11B) & 0xFF if a & 0x100 else a


def _mul(a, b):
    result = 0
    while b:
        if b & 1:
            result ^= a
        a, b = _xtime(a), b >> 1
    return result


def _build_sbox():
    # Multiplicative inverses via exp/log tables over generator 3.
    exp, log, x = [0] * 255, [0] * 256, 1
    for i in range(255):
        exp[i], log[x] = x, i
        x = _mul(x, 3)
    sbox = [0] * 256
    for x in range(256):
        inverse = 0 if x == 0 else exp[(255 - log[x]) % 255]
        s = inverse
        for shift in range(1, 5):
            s ^= ((inverse << shift) | (inverse >> (8 - shift))) & 0xFF
        sbox[x] = s ^ 0x63
    return sbox


SBOX = _build_sbox()
INV_SBOX = [0] * 256
for _i, _v in enumerate(SBOX):
    INV_SBOX[_v] = _i
RCON = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36]


def _expand_key(key):
    if len(key) != 16:
        raise ValueError("AES-128 needs a 16-byte key.")
    words = [list(key[i:i + 4]) for i in range(0, 16, 4)]
    for i in range(4, 44):
        word = list(words[i - 1])
        if i % 4 == 0:
            word = word[1:] + word[:1]
            word = [SBOX[b] for b in word]
            word[0] ^= RCON[i // 4 - 1]
        words.append([a ^ b for a, b in zip(words[i - 4], word)])
    return [sum(words[r * 4:r * 4 + 4], []) for r in range(11)]


def _add(state, round_key):
    return [a ^ b for a, b in zip(state, round_key)]


def _shift_rows(s):
    return [s[(i + 4 * (i % 4)) % 16] for i in range(16)]


def _inv_shift_rows(s):
    return [s[(i - 4 * (i % 4)) % 16] for i in range(16)]


MUL = {m: [_mul(m, x) for x in range(256)] for m in (1, 2, 3, 9, 11, 13, 14)}


def _mix(s, m):
    rows = [[MUL[v] for v in row] for row in m]
    out = []
    for c in range(4):
        a, b, d, e = s[c * 4:c * 4 + 4]
        for r in rows:
            out.append(r[0][a] ^ r[1][b] ^ r[2][d] ^ r[3][e])
    return out


MIX = [[2, 3, 1, 1], [1, 2, 3, 1], [1, 1, 2, 3], [3, 1, 1, 2]]
INV_MIX = [[14, 11, 13, 9], [9, 14, 11, 13], [13, 9, 14, 11], [11, 13, 9, 14]]


def encrypt_block(block, keys):
    s = _add(list(block), keys[0])
    for r in range(1, 10):
        s = _add(_mix(_shift_rows([SBOX[b] for b in s]), MIX), keys[r])
    return bytes(_add(_shift_rows([SBOX[b] for b in s]), keys[10]))


def decrypt_block(block, keys):
    s = _add(list(block), keys[10])
    for r in range(9, 0, -1):
        s = _mix(_add([INV_SBOX[b] for b in _inv_shift_rows(s)], keys[r]), INV_MIX)
    return bytes(_add([INV_SBOX[b] for b in _inv_shift_rows(s)], keys[0]))


def cbc_encrypt(plaintext, key, iv):
    keys = _expand_key(key)
    pad = 16 - len(plaintext) % 16
    data = plaintext + bytes([pad]) * pad
    out, previous = [], iv
    for i in range(0, len(data), 16):
        previous = encrypt_block(bytes(a ^ b for a, b in zip(data[i:i + 16], previous)), keys)
        out.append(previous)
    return b"".join(out)


def cbc_decrypt(ciphertext, key, iv):
    if not ciphertext or len(ciphertext) % 16:
        raise ValueError("Ciphertext is not a whole number of AES blocks.")
    keys = _expand_key(key)
    out, previous = [], iv
    for i in range(0, len(ciphertext), 16):
        block = ciphertext[i:i + 16]
        out.append(bytes(a ^ b for a, b in zip(decrypt_block(block, keys), previous)))
        previous = block
    data = b"".join(out)
    pad = data[-1]
    if not 1 <= pad <= 16 or data[-pad:] != bytes([pad]) * pad:
        raise ValueError("Bad padding; the key or data is wrong.")
    return data[:-pad]
