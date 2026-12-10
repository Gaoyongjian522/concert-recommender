# -*- coding: utf-8 -*-
"""
逐场专属海报抓取（一次性工具脚本）

【已废弃 · 请改用 backend/scripts/backfill_official_posters.py】
    本脚本有两个硬伤，已由新脚本修正：
    1) 直接取详情页第一张 allimg 图 —— 会把「热门演出」推荐位的封面安到本场上，
       实测出现过《梨园春》被配成理查德·克莱德曼海报；
    2) 不做尺寸/白底校验，会留下 340px 宽的糊图和"只印了个名字"的白底 logo。
    新脚本以「热门演出」标题为界只取本场图，并做竖版/尺寸/白底校验、压缩与去重。
    保留本文件仅为历史可追溯，请勿再执行（会覆盖映射文件）。

思路：每条演出都有 source_url（大河票务详情页），页面上就有该演出的**官方海报**，
直接下载即可保证「一场一图」，比按艺人搜图更准，也不会撞图。

流程：
  1. 遍历库里每场演出，抓 source_url
  2. 从详情页取 img.dahepiao.com/uploads/allimg/... 的第一张（官方海报）
  3. 体积/尺寸校验 + md5 去重（同图只给第一场用，其余走兜底）
  4. 下载到 frontend/public/posters/concerts/{id}.{ext}
  5. 生成 frontend/src/concert-posters.js（id -> 图片路径）

产出：frontend/src/concert-posters.js
"""
import gzip
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
DB = os.path.join(BACKEND, "concert_rec.db")
FRONTEND = os.path.join(os.path.dirname(BACKEND), "frontend")
OUT_DIR = os.path.join(FRONTEND, "public", "posters", "concerts")
JS_OUT = os.path.join(FRONTEND, "src", "concert-posters.js")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")


def get(url, timeout=15, binary=False):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "gzip",
                                                   "Referer": "https://www.dahepiao.com/"})
        r = urllib.request.urlopen(req, timeout=timeout)
        b = r.read()
        if r.headers.get("Content-Encoding") == "gzip" and not binary:
            b = gzip.decompress(b)
        return b if binary else b.decode("utf-8", "ignore")
    except Exception:
        return b"" if binary else ""


def pick_poster_url(html):
    """从详情页挑官方海报图：取 dahepiao 图床下 allimg 的第一张。"""
    imgs = re.findall(r'<img[^>]+src="(https?://img\.dahepiao\.com/uploads/[^"]+)"', html)
    if not imgs:
        imgs = re.findall(r'<img[^>]+src="(https?://[^"]+/uploads/allimg/[^"]+)"', html)
    for u in imgs:
        if re.search(r"\.(jpg|jpeg|png|webp)$", u, re.I):
            return u
    return ""


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    con = sqlite3.connect(DB)
    rows = con.execute("select id, title, source_url from concerts order by id").fetchall()
    print(f"待处理 {len(rows)} 场")

    def work(row):
        cid, title, src = row
        if not src:
            return cid, title, None, "无来源链接"
        html = get(src)
        if not html:
            return cid, title, None, "页面抓取失败"
        img = pick_poster_url(html)
        if not img:
            return cid, title, None, "页内未找到海报"
        data = get(img, binary=True)
        if not data or len(data) < 15000:
            return cid, title, None, "海报下载失败/过小"
        ext = "png" if data[:8] == b"\x89PNG\r\n\x1a\n" else ("webp" if data[:4] == b"RIFF" else "jpg")
        h = hashlib.md5(data).hexdigest()
        return cid, title, (data, ext, h, img), ""

    got, fails, hashes = {}, [], {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = {pool.submit(work, r): r for r in rows}
        done = 0
        for f in as_completed(futs):
            cid, title, res, err = f.result()
            done += 1
            if res:
                data, ext, h, img = res
                if h in hashes:           # 同图只保留第一场，其余标记为重复
                    fails.append((cid, title, "与已有海报重复"))
                else:
                    hashes[h] = cid
                    name = f"{cid}.{ext}"
                    with open(os.path.join(OUT_DIR, name), "wb") as fp:
                        fp.write(data)
                    got[cid] = f"/posters/concerts/{name}"
            else:
                fails.append((cid, title, err))
            if done % 40 == 0:
                print(f"  {done}/{len(rows)} 成功 {len(got)}")

    lines = ["// 本文件由 backend/scripts/fetch_concert_posters.py 自动生成，请勿手改。",
             "// 演出 id -> 该场演出的官方海报（一场一图，互不重复）",
             "export const CONCERT_POSTERS = {"]
    for cid in sorted(got):
        lines.append(f'  "{cid}": "{got[cid]}",')
    lines.append("}")
    with open(JS_OUT, "w", encoding="utf-8") as fp:
        fp.write("\n".join(lines) + "\n")

    print(f"\n成功 {len(got)} 场 / 失败 {len(fails)} 场 → {JS_OUT}")
    from collections import Counter
    print("失败原因:", dict(Counter(e for _, _, e in fails).most_common()))
    print("不同图片数:", len(set(got.values())))


if __name__ == "__main__":
    main()
