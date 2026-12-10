# -*- coding: utf-8 -*-
"""
演出一场一图：真实照片抓取脚本 v2（一次性工具脚本）

原 fetch_posters.py 只给每个「艺人」抓 1 张图，导致：
  - 库里 191 位艺人只有 88 位有图，其余全落到品类兜底图（171 场同图）
  - 同一艺人 5~8 个城市场次共用同一张图

本脚本改为「按主体分图、按场次逐一分配」：
  1. 把每场演出归到一个主体（剧目《X》或艺人）
  2. 统计该主体有多少场 → 需要这么多张不同的图（已有 1 张则只补 N-1 张）
  3. 用必应图片搜索批量抓图，做体积/尺寸/长宽比/去重校验
  4. 按演出时间排序，逐场分配不同图片，生成 frontend/src/concert-posters.js

用法：
  python backend/scripts/fetch_posters_v2.py --dry     # 只统计，不下载
  python backend/scripts/fetch_posters_v2.py           # 正式抓取
"""
import hashlib
import html as html_mod
import io
import json
import os
import re
import sqlite3
import struct
import sys
import threading
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed

FRONTEND = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "frontend")
PUBLIC = os.path.join(FRONTEND, "public", "posters")
ARTIST_DIR = os.path.join(PUBLIC, "artists")
WORK_DIR = os.path.join(PUBLIC, "works")
MAPPING_JS = os.path.join(FRONTEND, "src", "concert-posters.js")
DB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "concert_rec.db")

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
WORK_CATS = ("话剧", "音乐剧", "芭蕾", "戏曲")
# 这些"艺人"其实是泛称，搜人名没意义，改用演出标题搜
GENERIC = {"多人阵容", "群星", "Various", "未知", "特邀嘉宾"}

_lock = threading.Lock()
_hashes = set()          # 全局图片 md5，避免重复图
_used_names = set()


# ---------------- 图片校验 ----------------
def img_size(b):
    """从字节流解析图片宽高，失败返回 None。支持 JPEG / PNG / WebP。"""
    try:
        if b[:8] == b"\x89PNG\r\n\x1a\n":
            w, h = struct.unpack(">II", b[16:24])
            return w, h, "png"
        if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
            kind = b[12:16]
            if kind == b"VP8X":
                w = int.from_bytes(b[24:27], "little") + 1
                h = int.from_bytes(b[27:30], "little") + 1
                return w, h, "webp"
            if kind == b"VP8 ":
                w = int.from_bytes(b[26:28], "little") & 0x3FFF
                h = int.from_bytes(b[28:30], "little") & 0x3FFF
                return w, h, "webp"
            if kind == b"VP8L":
                bits = int.from_bytes(b[21:25], "little")
                return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1, "webp"
            return None
        if b[:2] == b"\xff\xd8":
            i = 2
            n = len(b)
            while i < n - 9:
                if b[i] != 0xFF:
                    i += 1
                    continue
                m = b[i + 1]
                # SOF0..SOF15（排除 DHT=C4 / JPG=C8 / DAC=CC）
                if 0xC0 <= m <= 0xCF and m not in (0xC4, 0xC8, 0xCC):
                    h, w = struct.unpack(">HH", b[i + 5:i + 9])
                    return w, h, "jpg"
                if m in (0xD8, 0x01) or 0xD0 <= m <= 0xD7:
                    i += 2
                    continue
                seg = struct.unpack(">H", b[i + 2:i + 4])[0]
                if seg < 2:
                    break
                i += 2 + seg
    except Exception:
        pass
    return None


def good_image(b):
    """体积、格式、尺寸、长宽比四道校验，通过则返回扩展名。"""
    if not b or len(b) < 25000 or len(b) > 8 * 1024 * 1024:
        return None
    info = img_size(b)
    if not info:
        return None
    w, h, ext = info
    if w < 380 or h < 380:
        return None
    ratio = h / max(w, 1)
    # 卡片是 3:4 竖版，太扁的横图裁完只剩中间一条，优先级低但仍可用
    if ratio < 0.55 or ratio > 2.6:
        return None
    return ext


# ---------------- 搜索与下载 ----------------
def bing_candidates(query, pages=1):
    """返回候选图片直链列表（优先竖图/方图）。"""
    out = []
    for p in range(pages):
        url = ("https://cn.bing.com/images/search?q=" + urllib.parse.quote(query) +
               "&form=HDRSC2&first=" + str(1 + p * 35))
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"})
        try:
            h = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "ignore")
        except Exception:
            continue
        for raw in re.findall(r'm="(\{[^"]*?murl[^"]*?\})"', h):
            try:
                d = json.loads(html_mod.unescape(raw))
            except Exception:
                continue
            u = d.get("murl") or ""
            if not u.startswith("http") or u in out:
                continue
            # 明显的小图标/头像/logo 先排掉
            low = u.lower()
            if any(k in low for k in ("logo", "icon", "sprite", "avatar", "favicon")):
                continue
            out.append(u)
    return out


def download(u):
    req = urllib.request.Request(u, headers={"User-Agent": UA, "Referer": "https://cn.bing.com/"})
    return urllib.request.urlopen(req, timeout=10).read()


def fetch_group(subject, need, query, prefix, start_idx):
    """为一个主体抓 need 张合格图片，返回 [(path, ext)]。"""
    got = []
    if need <= 0:
        return got
    cands = bing_candidates(query, pages=2 if need > 3 else 1)
    idx = start_idx
    for u in cands:
        if len(got) >= need:
            break
        try:
            b = download(u)
        except Exception:
            continue
        ext = good_image(b)
        if not ext:
            continue
        h = hashlib.md5(b).hexdigest()
        with _lock:
            if h in _hashes:
                continue
            _hashes.add(h)
        idx += 1
        name = f"{prefix}{idx:03d}.{ext}"
        with _lock:
            if name in _used_names:
                idx += 1
                name = f"{prefix}{idx:03d}.{ext}"
            _used_names.add(name)
        with open(os.path.join(ARTIST_DIR if prefix == "a" else WORK_DIR, name), "wb") as f:
            f.write(b)
        got.append(("/posters/artists/" + name if prefix == "a" else "/posters/works/" + name, ext))
    return got


# ---------------- 主体归类 ----------------
def load_existing():
    p = os.path.join(FRONTEND, "src", "artist-posters.js")
    js = io.open(p, encoding="utf-8").read()
    def block(name):
        m = re.search(name + r"\s*=\s*\{(.*?)\n\}", js, re.S)
        return dict(re.findall(r'"([^"]+)"\s*:\s*"([^"]+)"', m.group(1))) if m else {}
    return block("ARTIST_POSTERS"), block("WORK_POSTERS")


def work_of(title):
    m = re.search(r"《[^》]+》", title or "")
    return m.group(0) if m else ""


def subject_of(row):
    """(key, kind, query) —— kind 决定图片存到 artists 还是 works 目录。"""
    cid, title, artist, cat, st = row
    if any(k in (cat or "") for k in WORK_CATS):
        w = work_of(title)
        if w:
            return (w, "work", f"{w} {cat} 剧照")
    name = (artist or "").strip()
    if not name or name in GENERIC or len(name) > 22:
        # 泛称/超长名用标题检索，主体键仍用原名保证分组正确
        return (name or title, "artist", f"{(title or name)[:30]} 演出 现场")
    q = {
        "Livehouse": f"{name} livehouse 现场",
        "音乐节": f"{name} 音乐节 现场",
        "相声": f"{name} 相声 演出",
        "脱口秀": f"{name} 脱口秀 现场",
    }.get(cat, f"{re.sub(r'[/、]', ' ', name)} 演唱会 现场")
    return (name, "artist", q)


def main(dry=False):
    con = sqlite3.connect(DB)
    rows = con.execute("select id,title,artist,category,status from concerts order by start_time").fetchall()
    ex_a, ex_w = load_existing()

    groups = defaultdict(list)
    for r in rows:
        groups[subject_of(r)].append(r)

    # 统计需要补图的主体
    plan, cur_a, cur_w = [], max([int(k[1:]) for k in ex_a.values()] or [0]), max([int(k[1:]) for k in ex_w.values()] or [0])
    total_need = 0
    for (key, kind, query), items in groups.items():
        exist = ex_a.get(key) if kind == "artist" else ex_w.get(key)
        need = max(0, len(items) - (1 if exist else 0))
        total_need += need
        plan.append((key, kind, query, need, len(items), bool(exist)))
    plan.sort(key=lambda x: -x[3])

    print(f"演出总数 {len(rows)}；主体数 {len(groups)}；需补图 {total_need} 张")
    print("缺口 Top15:")
    for key, kind, q, need, cnt, have in plan[:15]:
        print(f"  {key[:26]:<26} {cnt} 场  已有{'1' if have else '0'}张  需补 {need}")

    if dry:
        return

    os.makedirs(ARTIST_DIR, exist_ok=True)
    os.makedirs(WORK_DIR, exist_ok=True)
    # 预置已有图片 md5，避免抓到重复图
    for d in (ARTIST_DIR, WORK_DIR):
        for f in os.listdir(d):
            try:
                _hashes.add(hashlib.md5(open(os.path.join(d, f), "rb").read()).hexdigest())
                _used_names.add(f)
            except Exception:
                pass

    results = {}
    lock_a = threading.Lock()
    next_a = [cur_a]
    next_w = [cur_w]

    def worker(item):
        key, kind, query, need, cnt, have = item
        if need <= 0:
            return key, []
        with lock_a:
            start = next_a[0] if kind == "artist" else next_w[0]
            if kind == "artist":
                next_a[0] += need
            else:
                next_w[0] += need
        prefix = "a" if kind == "artist" else "w"
        try:
            return key, fetch_group(key, need, query, prefix, start)
        except Exception as e:
            print(f"  [失败] {key}: {type(e).__name__} {e}")
            return key, []

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=5) as pool:
        futs = {pool.submit(worker, it): it for it in plan if it[3] > 0}
        done = 0
        for f in as_completed(futs):
            k, v = f.result()
            results[k] = v
            done += 1
            if done % 10 == 0:
                print(f"  进度 {done}/{len(futs)}  已抓 {sum(len(x) for x in results.values())} 张  {time.time()-t0:.0f}s")

    # ---- 逐场分配 ----
    mapping = {}
    unfilled = []
    for key, kind, query, need, cnt, have in plan:
        items = groups[(key, kind, query)]
        exist = ex_a.get(key) if kind == "artist" else ex_w.get(key)
        pool_imgs = ([exist] if exist else []) + [p for p, _ in results.get(key, [])]
        for i, r in enumerate(items):
            if i < len(pool_imgs):
                mapping[str(r[0])] = pool_imgs[i]
            else:
                unfilled.append((r[0], r[1][:30], key))

    # ---- 输出映射 ----
    lines = ["// 本文件由 backend/scripts/fetch_posters_v2.py 自动生成，请勿手改。",
             "// 演出 id -> 专属海报（同一艺人的不同城市场次也各不相同）",
             "export const CONCERT_POSTERS = {"]
    for k in sorted(mapping, key=lambda x: int(x) if x.isdigit() else 0):
        lines.append(f'  "{k}": "{mapping[k]}",')
    lines.append("}")
    io.open(MAPPING_JS, "w", encoding="utf-8").write("\n".join(lines) + "\n")

    print(f"\n完成：{time.time()-t0:.0f}s")
    print(f"已分配 {len(mapping)}/{len(rows)} 场；未分配 {len(unfilled)} 场")
    if unfilled:
        print("未分配（走品类兜底图）:")
        for u in unfilled[:15]:
            print("  ", u)


if __name__ == "__main__":
    main(dry="--dry" in sys.argv)
