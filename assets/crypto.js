"use strict";
// chatZone cryptography. Compatible with the NVDA add-on (X25519, scrypt, SHAKE-256 + HMAC-SHA256).
(function (root) {
  const u8 = n => new Uint8Array(n);
  const cat = (...a) => { let n = 0; for (const x of a) n += x.length; const o = u8(n); let p = 0; for (const x of a) { o.set(x, p); p += x.length; } return o; };
  const enc = s => new TextEncoder().encode(s);
  const hex = b => Array.from(b, x => x.toString(16).padStart(2, "0")).join("");
  function randomBytes(n) { const o = u8(n); (root.crypto || require("crypto").webcrypto).getRandomValues(o); return o; }

  // ---------------- SHA-256
  const K = new Uint32Array([0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2]);
  function sha256(data) {
    const h = new Uint32Array([0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19]);
    const l = data.length, padLen = ((l + 9 + 63) >> 6) << 6, m = u8(padLen);
    m.set(data); m[l] = 0x80;
    const dv = new DataView(m.buffer); dv.setUint32(padLen - 8, Math.floor(l / 0x20000000), false); dv.setUint32(padLen - 4, (l << 3) >>> 0, false);
    const w = new Uint32Array(64);
    for (let o = 0; o < padLen; o += 64) {
      for (let i = 0; i < 16; i++) w[i] = dv.getUint32(o + i * 4, false);
      for (let i = 16; i < 64; i++) { const a = w[i-15], b = w[i-2]; const s0 = ((a>>>7)|(a<<25))^((a>>>18)|(a<<14))^(a>>>3), s1 = ((b>>>17)|(b<<15))^((b>>>19)|(b<<13))^(b>>>10); w[i] = (w[i-16] + s0 + w[i-7] + s1) | 0; }
      let a = h[0], b = h[1], c = h[2], d = h[3], e = h[4], f = h[5], g = h[6], hh = h[7];
      for (let i = 0; i < 64; i++) {
        const S1 = ((e>>>6)|(e<<26))^((e>>>11)|(e<<21))^((e>>>25)|(e<<7)), ch = (e & f) ^ (~e & g), t1 = (hh + S1 + ch + K[i] + w[i]) | 0;
        const S0 = ((a>>>2)|(a<<30))^((a>>>13)|(a<<19))^((a>>>22)|(a<<10)), mj = (a & b) ^ (a & c) ^ (b & c), t2 = (S0 + mj) | 0;
        hh = g; g = f; f = e; e = (d + t1) | 0; d = c; c = b; b = a; a = (t1 + t2) | 0;
      }
      h[0] += a; h[1] += b; h[2] += c; h[3] += d; h[4] += e; h[5] += f; h[6] += g; h[7] += hh;
    }
    const out = u8(32), ov = new DataView(out.buffer); for (let i = 0; i < 8; i++) ov.setUint32(i * 4, h[i], false); return out;
  }
  function hmac(key, data) {
    if (key.length > 64) key = sha256(key);
    const k = u8(64); k.set(key);
    const ip = u8(64), op = u8(64); for (let i = 0; i < 64; i++) { ip[i] = k[i] ^ 0x36; op[i] = k[i] ^ 0x5c; }
    return sha256(cat(op, sha256(cat(ip, data))));
  }
  function ctEq(a, b) { if (a.length !== b.length) return false; let r = 0; for (let i = 0; i < a.length; i++) r |= a[i] ^ b[i]; return r === 0; }

  // ---------------- Keccak / SHAKE-256 (32-bit halves)
  const RC = [[0x00000001,0x00000000],[0x00008082,0x00000000],[0x0000808a,0x80000000],[0x80008000,0x80000000],[0x0000808b,0x00000000],[0x80000001,0x00000000],[0x80008081,0x80000000],[0x00008009,0x80000000],[0x0000008a,0x00000000],[0x00000088,0x00000000],[0x80008009,0x00000000],[0x8000000a,0x00000000],[0x8000808b,0x00000000],[0x0000008b,0x80000000],[0x00008089,0x80000000],[0x00008003,0x80000000],[0x00008002,0x80000000],[0x00000080,0x80000000],[0x0000800a,0x00000000],[0x8000000a,0x80000000],[0x80008081,0x80000000],[0x00008080,0x80000000],[0x80000001,0x00000000],[0x80008008,0x80000000]];
  const ROTC = [1,3,6,10,15,21,28,36,45,55,2,14,27,41,56,8,25,43,62,18,39,61,20,44];
  const PILN = [10,7,11,17,18,3,5,16,8,21,24,4,15,23,19,13,12,2,20,14,22,9,6,1];
  function keccakF(s) { // s: Uint32Array(50), lane i = (s[2i] lo, s[2i+1] hi)
    const bc = new Uint32Array(10);
    for (let r = 0; r < 24; r++) {
      for (let x = 0; x < 5; x++) { bc[2*x] = s[2*x]^s[2*x+10]^s[2*x+20]^s[2*x+30]^s[2*x+40]; bc[2*x+1] = s[2*x+1]^s[2*x+11]^s[2*x+21]^s[2*x+31]^s[2*x+41]; }
      for (let x = 0; x < 5; x++) {
        const a = (x + 4) % 5, b = (x + 1) % 5, lo = bc[2*b], hi = bc[2*b+1];
        const tl = ((lo << 1) | (hi >>> 31)) ^ bc[2*a], th = ((hi << 1) | (lo >>> 31)) ^ bc[2*a+1];
        for (let y = 0; y < 25; y += 5) { s[2*(y+x)] ^= tl; s[2*(y+x)+1] ^= th; }
      }
      let tl = s[2], th = s[3];
      for (let i = 0; i < 24; i++) {
        const j = PILN[i], r2 = ROTC[i], ol = s[2*j], oh = s[2*j+1]; let nl, nh;
        if (r2 === 32) { nl = th; nh = tl; } else if (r2 < 32) { nl = (tl << r2) | (th >>> (32 - r2)); nh = (th << r2) | (tl >>> (32 - r2)); } else { const q = r2 - 32; nl = (th << q) | (tl >>> (32 - q)); nh = (tl << q) | (th >>> (32 - q)); }
        s[2*j] = nl; s[2*j+1] = nh; tl = ol; th = oh;
      }
      for (let y = 0; y < 25; y += 5) {
        for (let x = 0; x < 10; x++) bc[x] = s[2*y+x];
        for (let x = 0; x < 5; x++) { s[2*(y+x)] ^= ~bc[2*((x+1)%5)] & bc[2*((x+2)%5)]; s[2*(y+x)+1] ^= ~bc[2*((x+1)%5)+1] & bc[2*((x+2)%5)+1]; }
      }
      s[0] ^= RC[r][0]; s[1] ^= RC[r][1];
    }
  }
  function shake256(input, outLen) {
    const rate = 136, s = new Uint32Array(50), sb = new Uint8Array(s.buffer);
    const padded = u8(Math.ceil((input.length + 1) / rate) * rate); padded.set(input); padded[input.length] ^= 0x1f; padded[padded.length - 1] ^= 0x80;
    for (let o = 0; o < padded.length; o += rate) { for (let i = 0; i < rate; i++) sb[i] ^= padded[o + i]; keccakF(s); }
    const out = u8(outLen); let p = 0;
    while (true) { const n = Math.min(rate, outLen - p); out.set(sb.subarray(0, n), p); p += n; if (p >= outLen) break; keccakF(s); }
    return out;
  }

  // ---------------- X25519
  const P = (1n << 255n) - 19n, A24 = 121665n;
  const mod = a => { const r = a % P; return r >= 0n ? r : r + P; };
  const toInt = b => { let n = 0n; for (let i = b.length - 1; i >= 0; i--) n = (n << 8n) | BigInt(b[i]); return n; };
  const toBytes = n => { const o = u8(32); for (let i = 0; i < 32; i++) { o[i] = Number(n & 255n); n >>= 8n; } return o; };
  function powmod(b, e, m) { let r = 1n; b %= m; while (e > 0n) { if (e & 1n) r = r * b % m; b = b * b % m; e >>= 1n; } return r; }
  function x25519(k, u) {
    k = Uint8Array.from(k); k[0] &= 248; k[31] &= 127; k[31] |= 64;
    const kk = toInt(k), x1 = toInt(u) & ((1n << 255n) - 1n);
    let x2 = 1n, z2 = 0n, x3 = x1, z3 = 1n, swap = 0n;
    for (let t = 254n; t >= 0n; t--) {
      const kt = (kk >> t) & 1n; swap ^= kt;
      if (swap) { [x2, x3] = [x3, x2]; [z2, z3] = [z3, z2]; }
      swap = kt;
      const a = (x2 + z2) % P, aa = a * a % P, b = mod(x2 - z2), bb = b * b % P, e = mod(aa - bb), c = (x3 + z3) % P, d = mod(x3 - z3), da = d * a % P, cb = c * b % P;
      x3 = (da + cb) ** 2n % P; z3 = x1 * (mod(da - cb) ** 2n) % P; x2 = aa * bb % P; z2 = e * ((aa + A24 * e) % P) % P;
    }
    if (swap) { [x2, x3] = [x3, x2]; [z2, z3] = [z3, z2]; }
    return toBytes(x2 * powmod(z2, P - 2n, P) % P);
  }
  const BASE = (() => { const b = u8(32); b[0] = 9; return b; })();
  const publicKey = priv => x25519(priv, BASE);

  // ---------------- scrypt (N=16384, r=8, p=1, dkLen=32)
  function pbkdf2One(pw, salt, dkLen) {
    const out = u8(dkLen); let p = 0, i = 1;
    while (p < dkLen) { const blk = hmac(pw, cat(salt, new Uint8Array([i >>> 24, (i >>> 16) & 255, (i >>> 8) & 255, i & 255]))); out.set(blk.subarray(0, Math.min(32, dkLen - p)), p); p += 32; i++; }
    return out;
  }
  function salsa8(B, Bi, Yi, X) { // in-place on B (Uint32Array) at 16 words from Bi, X scratch
    const x = X; for (let i = 0; i < 16; i++) x[i] = B[Bi + i];
    const R = (a, b) => (a << b) | (a >>> (32 - b));
    for (let i = 0; i < 8; i += 2) {
      x[4] ^= R(x[0]+x[12],7); x[8] ^= R(x[4]+x[0],9); x[12] ^= R(x[8]+x[4],13); x[0] ^= R(x[12]+x[8],18);
      x[9] ^= R(x[5]+x[1],7); x[13] ^= R(x[9]+x[5],9); x[1] ^= R(x[13]+x[9],13); x[5] ^= R(x[1]+x[13],18);
      x[14] ^= R(x[10]+x[6],7); x[2] ^= R(x[14]+x[10],9); x[6] ^= R(x[2]+x[14],13); x[10] ^= R(x[6]+x[2],18);
      x[3] ^= R(x[15]+x[11],7); x[7] ^= R(x[3]+x[15],9); x[11] ^= R(x[7]+x[3],13); x[15] ^= R(x[11]+x[7],18);
      x[1] ^= R(x[0]+x[3],7); x[2] ^= R(x[1]+x[0],9); x[3] ^= R(x[2]+x[1],13); x[0] ^= R(x[3]+x[2],18);
      x[6] ^= R(x[5]+x[4],7); x[7] ^= R(x[6]+x[5],9); x[4] ^= R(x[7]+x[6],13); x[5] ^= R(x[4]+x[7],18);
      x[11] ^= R(x[10]+x[9],7); x[8] ^= R(x[11]+x[10],9); x[9] ^= R(x[8]+x[11],13); x[10] ^= R(x[9]+x[8],18);
      x[12] ^= R(x[15]+x[14],7); x[13] ^= R(x[12]+x[15],9); x[14] ^= R(x[13]+x[12],13); x[15] ^= R(x[14]+x[13],18);
    }
    for (let i = 0; i < 16; i++) B[Bi + i] = (B[Bi + i] + x[i]) | 0;
  }
  function blockMix(B, Y, r, X, T) {
    const n = 2 * r; for (let i = 0; i < 16; i++) T[i] = B[(n - 1) * 16 + i];
    for (let i = 0; i < n; i++) {
      for (let j = 0; j < 16; j++) T[j] ^= B[i * 16 + j];
      for (let j = 0; j < 16; j++) Y[i * 16 + j] = T[j];
      salsa8(Y, i * 16, 0, X); for (let j = 0; j < 16; j++) T[j] = Y[i * 16 + j];
    }
    for (let i = 0; i < r; i++) for (let j = 0; j < 16; j++) { B[i * 16 + j] = Y[(2 * i) * 16 + j]; B[(r + i) * 16 + j] = Y[(2 * i + 1) * 16 + j]; }
  }
  function scrypt(pw, salt, N, r, p, dkLen) {
    const B = pbkdf2One(pw, salt, p * 128 * r), words = 32 * r, W = new Uint32Array(words);
    const dv = new DataView(B.buffer, B.byteOffset);
    const V = new Uint32Array(N * words), Y = new Uint32Array(words), X = new Uint32Array(16), T = new Uint32Array(16);
    for (let k = 0; k < p; k++) {
      for (let i = 0; i < words; i++) W[i] = dv.getUint32(k * 128 * r + i * 4, true);
      for (let i = 0; i < N; i++) { V.set(W, i * words); blockMix(W, Y, r, X, T); }
      for (let i = 0; i < N; i++) { const j = W[(2 * r - 1) * 16] & (N - 1); for (let q = 0; q < words; q++) W[q] ^= V[j * words + q]; blockMix(W, Y, r, X, T); }
      for (let i = 0; i < words; i++) dv.setUint32(k * 128 * r + i * 4, W[i], true);
    }
    return pbkdf2One(pw, B, dkLen);
  }

  // ---------------- helpers used by the chat
  const b64 = d => { let s = ""; for (let i = 0; i < d.length; i += 8192) s += String.fromCharCode.apply(null, d.subarray(i, i + 8192)); return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, ""); };
  const unb64 = t => { t = String(t).replace(/-/g, "+").replace(/_/g, "/"); t += "=".repeat((4 - t.length % 4) % 4); const s = atob(t), o = u8(s.length); for (let i = 0; i < s.length; i++) o[i] = s.charCodeAt(i); return o; };
  function accountKeys(username, password) { const salt = enc("myChat|account|v1|" + username.trim().toLowerCase()); const seed = scrypt(enc(password), salt, 16384, 8, 1, 32); return { priv: seed, pub: publicKey(seed) }; }
  function hkdf(ikm, salt, info, length) {
    const prk = hmac(salt, ikm); let out = u8(0), block = u8(0), i = 1;
    while (out.length < length) { block = hmac(prk, cat(block, info, new Uint8Array([i]))); out = cat(out, block); i++; }
    return out.slice(0, length);
  }
  const cmp = (a, b) => { for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return a[i] < b[i] ? -1 : 1; return 0; };
  const pairCache = {};
  function pairKey(myPriv, myPub, theirPub) {
    const ck = b64(myPriv) + "|" + b64(theirPub);
    if (!pairCache[ck]) {
      const dh = x25519(myPriv, theirPub); if (dh.every(x => x === 0)) throw new Error("bad public key");
      const [a, b] = cmp(myPub, theirPub) <= 0 ? [myPub, theirPub] : [theirPub, myPub];
      pairCache[ck] = hkdf(dh, cat(a, b), enc("myChat pair key v1"), 64);
    }
    return pairCache[ck];
  }
  const newKey = () => randomBytes(64);
  function xor(data, ks) { const o = u8(data.length); for (let i = 0; i < data.length; i++) o[i] = data[i] ^ ks[i]; return o; }
  function seal(key, data, aad) { aad = aad || u8(0); const nonce = randomBytes(16), ct = xor(data, shake256(cat(key.subarray(0, 32), nonce), data.length)); return cat(nonce, ct, hmac(key.subarray(32), cat(aad, nonce, ct))); }
  function openSealed(key, blob, aad) {
    aad = aad || u8(0); if (blob.length < 48) throw new Error("too short");
    const nonce = blob.subarray(0, 16), ct = blob.subarray(16, blob.length - 32), tag = blob.subarray(blob.length - 32);
    if (!ctEq(hmac(key.subarray(32), cat(aad, nonce, ct)), tag)) throw new Error("authentication failed");
    return xor(ct, shake256(cat(key.subarray(0, 32), nonce), ct.length));
  }
  const hx = (...parts) => hex(sha256(enc(parts.join("|"))));
  const inboxTopic = (u, pk) => "mci" + hx("inbox", u.toLowerCase(), pk).slice(0, 30);
  const directoryTopic = u => "mcd" + hx("directory", u.toLowerCase()).slice(0, 30);
  const presenceTopic = s => "mcp" + hx("presence", s).slice(0, 30);
  const groupTopic = g => "mcg" + hx("group", g).slice(0, 30);
  const fileTopic = () => "mcf" + hex(randomBytes(12));
  function safetyNumber(a, b) {
    [a, b] = cmp(a, b) <= 0 ? [a, b] : [b, a];
    const h = sha256(cat(enc("myChat safety"), a, b)); let n = 0n; for (const x of h) n = (n << 8n) | BigInt(x);
    const d = n.toString().padStart(77, "0").slice(0, 60); const g = []; for (let i = 0; i < 60; i += 5) g.push(d.slice(i, i + 5)); return g.join(" ");
  }
  const API = { u8, cat, enc, hex, randomBytes, sha256, hmac, shake256, x25519, publicKey, scrypt, b64, unb64, accountKeys, hkdf, pairKey, newKey, seal, openSealed, inboxTopic, directoryTopic, presenceTopic, groupTopic, fileTopic, safetyNumber };
  if (typeof module !== "undefined") module.exports = API; else root.FMC = API;
})(typeof window !== "undefined" ? window : globalThis);
