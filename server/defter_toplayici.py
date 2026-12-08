#!/usr/bin/env python3
"""Emir Defteri toplayıcısı.

Binance spot emir defterini (BTCUSDT, ETHUSDT) ve büyük gerçekleşen işlemleri
7/24 dinler; 5 saniyede bir defterin en yoğun fiyat kovalarını kaydeder ve
son 12 saati küçük bir HTTP API ile sunar. Sadece herkese açık veriyi okur;
hiçbir anahtar, hesap ya da emir işlemi yoktur.

API (127.0.0.1:8090, Caddy üzerinden HTTPS):
  GET /api/durum
  GET /api/gecmis?s=BTCUSDT&from=<ms>
"""
import asyncio
import json
import os
import threading
import time
import urllib.request
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import websockets

SYMS = {"BTCUSDT": {"tick": 10.0, "big": 50000}, "ETHUSDT": {"tick": 0.5, "big": 25000}}
COL_S = 5            # sütun aralığı (sn)
KEEP_S = 12 * 3600   # saklama süresi
TOPN = 60            # sütun başına en yoğun kova sayısı
RANGE = 0.03         # fiyatın ±%3'ü
DATA = os.environ.get("DEFTER_VERI", "/opt/defter/veri")
PORT = int(os.environ.get("DEFTER_PORT", "8090"))

lock = threading.Lock()
S = {s: {"cols": deque(), "tr": deque(), "book": None, "last_u": 0, "buf": [], "agg": {}, "mid": 0.0} for s in SYMS}
started = time.time()


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# ---------- kalıcılık ----------
def load():
    os.makedirs(DATA, exist_ok=True)
    cut = (time.time() - KEEP_S) * 1000
    for s in SYMS:
        p = os.path.join(DATA, s + ".json")
        try:
            with open(p) as f:
                d = json.load(f)
            S[s]["cols"] = deque((t, js) for t, js in d.get("cols", []) if t >= cut)
            S[s]["tr"] = deque(x for x in d.get("tr", []) if x[0] >= cut)
            log(s, "yüklendi:", len(S[s]["cols"]), "sütun")
        except FileNotFoundError:
            pass
        except Exception as e:
            log(s, "yükleme hatası", e)


def save():
    for s in SYMS:
        with lock:
            d = {"cols": list(S[s]["cols"]), "tr": list(S[s]["tr"])}
        p = os.path.join(DATA, s + ".json")
        tmp = p + ".tmp"
        with open(tmp, "w") as f:
            json.dump(d, f, separators=(",", ":"))
        os.replace(tmp, p)


# ---------- emir defteri ----------
def snapshot(sym):
    url = f"https://api.binance.com/api/v3/depth?symbol={sym}&limit=5000"
    with urllib.request.urlopen(url, timeout=15) as r:
        return json.load(r)


def apply(book, d):
    for p, q in d["b"]:
        P, Q = float(p), float(q)
        if Q:
            book["b"][P] = Q
        else:
            book["b"].pop(P, None)
    for p, q in d["a"]:
        P, Q = float(p), float(q)
        if Q:
            book["a"][P] = Q
        else:
            book["a"].pop(P, None)


async def resync(sym):
    st = S[sym]
    st["book"] = None
    st["buf"] = []
    await asyncio.sleep(1.0)  # biraz olay biriksin
    snap = await asyncio.get_running_loop().run_in_executor(None, snapshot, sym)
    book = {"b": {float(p): float(q) for p, q in snap["bids"]}, "a": {float(p): float(q) for p, q in snap["asks"]}}
    lid = snap["lastUpdateId"]
    last_u = lid
    for d in st["buf"]:
        if d["u"] <= lid:
            continue
        apply(book, d)
        last_u = d["u"]
    st["buf"] = []
    st["book"], st["last_u"] = book, last_u
    log(sym, "defter eşitlendi")


def on_depth(sym, d):
    st = S[sym]
    if st["book"] is None:
        st["buf"].append(d)
        return False
    if d["u"] <= st["last_u"]:
        return False
    if d["U"] > st["last_u"] + 1:  # boşluk: yeniden eşitle
        log(sym, "boşluk, yeniden eşitleniyor")
        return True
    apply(st["book"], d)
    st["last_u"] = d["u"]
    return False


def on_trade(sym, d):
    p, q = float(d["p"]), float(d["q"])
    v = p * q
    t5 = int(d["T"] // (COL_S * 1000)) * COL_S * 1000
    buy = 0 if d["m"] else 1
    key = (t5, buy, round(p / SYMS[sym]["tick"]))
    a = S[sym]["agg"].get(key)
    if a is None:
        S[sym]["agg"][key] = [p * v, v]
    else:
        a[0] += p * v
        a[1] += v


def sample():
    now = time.time()
    t = int(now // COL_S) * COL_S * 1000
    cut = (now - KEEP_S) * 1000
    for sym, cfg in SYMS.items():
        st = S[sym]
        # biten 5 sn'lik işlem kovalarını kaydet
        agg = st["agg"]
        done = [k for k in agg if k[0] < t]
        new_tr = []
        for k in done:
            pv, v = agg.pop(k)
            if v >= cfg["big"] * 0.5:
                new_tr.append([k[0] + COL_S * 500, round(pv / v, 2), round(v), k[1]])
        book = st["book"]
        col = None
        if book and book["b"] and book["a"]:
            mid = (max(book["b"]) + min(book["a"])) / 2
            st["mid"] = mid
            lo, hi, tk = mid * (1 - RANGE), mid * (1 + RANGE), cfg["tick"]
            m = {}
            for side in (book["b"], book["a"]):
                for p, q in side.items():
                    if lo <= p <= hi:
                        k = round(p / tk)
                        m[k] = m.get(k, 0.0) + p * q
            top = sorted(m.items(), key=lambda x: -x[1])[:TOPN]
            js = '{"t":%d,"k":[%s],"v":[%s]}' % (
                t, ",".join(str(k) for k, _ in top), ",".join(str(round(v)) for _, v in top))
            col = (t, js)
        with lock:
            if col and (not st["cols"] or st["cols"][-1][0] < t):
                st["cols"].append(col)
            st["tr"].extend(new_tr)
            while st["cols"] and st["cols"][0][0] < cut:
                st["cols"].popleft()
            while st["tr"] and st["tr"][0][0] < cut:
                st["tr"].popleft()


async def sampler():
    n = 0
    while True:
        await asyncio.sleep(COL_S - (time.time() % COL_S) + 0.05)
        try:
            sample()
        except Exception as e:
            log("örnekleme hatası", e)
        n += 1
        if n % 12 == 0:
            try:
                await asyncio.get_running_loop().run_in_executor(None, save)
            except Exception as e:
                log("kayıt hatası", e)


async def stream():
    streams = "/".join(f"{s.lower()}@depth@100ms/{s.lower()}@aggTrade" for s in SYMS)
    url = f"wss://stream.binance.com:9443/stream?streams={streams}"
    while True:
        try:
            async with websockets.connect(url, ping_interval=20, ping_timeout=20, max_size=None) as ws:
                log("bağlandı")
                tasks = [asyncio.create_task(resync(s)) for s in SYMS]
                async for msg in ws:
                    m = json.loads(msg)
                    name, d = m["stream"], m["data"]
                    sym = name.split("@")[0].upper()
                    if "@depth" in name:
                        if on_depth(sym, d):
                            tasks.append(asyncio.create_task(resync(sym)))
                    else:
                        on_trade(sym, d)
        except Exception as e:
            log("bağlantı hatası:", e)
        for s in SYMS:
            S[s]["book"] = None
        await asyncio.sleep(3)


# ---------- HTTP ----------
class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body):
        b = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path == "/api/durum":
            with lock:
                d = {s: {"sutun": len(S[s]["cols"]), "islem": len(S[s]["tr"]), "defter": S[s]["book"] is not None,
                         "fiyat": round(S[s]["mid"], 2)} for s in SYMS}
            d["calisma_sn"] = int(time.time() - started)
            return self.send(200, json.dumps(d))
        if u.path == "/api/gecmis":
            s = (q.get("s") or ["BTCUSDT"])[0].upper()
            if s not in SYMS:
                return self.send(400, '{"hata":"sembol"}')
            try:
                fr = int((q.get("from") or ["0"])[0])
            except ValueError:
                fr = 0
            with lock:
                cols = [js for t, js in S[s]["cols"] if t >= fr]
                tr = [x for x in S[s]["tr"] if x[0] >= fr]
            return self.send(200, '{"cols":[%s],"tr":%s}' % (",".join(cols), json.dumps(tr, separators=(",", ":"))))
        self.send(404, '{"hata":"yok"}')


def http():
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()


async def main():
    load()
    threading.Thread(target=http, daemon=True).start()
    log("HTTP", PORT)
    await asyncio.gather(stream(), sampler())


if __name__ == "__main__":
    asyncio.run(main())
