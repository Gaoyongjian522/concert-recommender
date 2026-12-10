# -*- coding: utf-8 -*-
"""
海报修正（一次性工具脚本）：用「官方海报」替换掉不准确的搜图结果。

背景：早期为凑满「一场一图」，对抓不到官方海报的场次用图片搜索补图，
结果出现了与演出无关的图片（风景照、其它活动展台照）。本脚本改为一律以
演出详情页的官方海报为准，抓不到的场次标记出来，交给 make_fallback_posters.py
生成专属排版海报（带演出名/艺人/城市/日期），保证「图与演出相关且互不重复」。

流程：
  1. 逐场抓 source_url 详情页，取官方海报地址
  2. 下载并 md5 去重（同一张图只归第一场，其余进 fallback）
  3. 覆盖写入 frontend/public/posters/concerts/{id}.{ext}，清理该 id 的旧文件
  4. 输出待兜底清单 backend/scripts/poster_fallback.json

只处理「有官方海报」的场次，其余原样保留，由兜底脚本接管。
"""
import hashlib
import json
import os
import re
import sqlite3
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
FRONTEND = os.path.join(os.path.dirname(BACKEND), "frontend")
DB = os.path.join(BACKEND, "concert_rec.db")
OUT_DIR = os.path.join(FRONTEND, "public", "posters", "concerts")
FALLBACK_JSON = os.path.join(HERE, "poster_fallback.json")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")


def get(url, timeout=15, binary=False):
    """带 UA / Referer 的抓取；失败返回空，不抛异常（批量任务需要容错）。"""
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": UA, "Referer": "https://www.dahepiao.com/"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as r:
            b = r.read()
        return b if binary else b.decode("utf-8", "ignore")
    except Exception:
        return b"" if binary else ""


def pick_poster_url(html):
    """详情页里第一张官方海报（大河票务图床 uploads/allimg 下）。"""
    imgs = re.findall(r'<img[^>]+src="(https?://img\.dahepiao\.com/uploads/[^"]+)"', html)
    if not imgs:
        imgs = re.findall(r'<img[^>]+src="(https?://[^"]+/uploads/allimg/[^"]+)"', html)
    for u in imgs:
        if re.search(r"\.(jpg|jpeg|png|webp)$", u, re.I):
            return u
    return ""


def snapshot_existing():
    """记录当前每个演出 id 使用的图片文件（用于兜底清单与去重）。"""
    out = {}
    for fn in os.listdir(OUT_DIR):
        m = re.match(r"(\d+)\.(jpg|jpeg|png|webp|svg)$", fn, re.I)
        if m:
            out.setdefault(int(m.group(1)), []).append(fn)
    return out


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    con = sqlite3.connect(DB)
    rows = con.execute("select id, title, source_url from concerts order by id").fetchall()
    existing = snapshot_existing()

    def work(row):
        cid, title, src = row
        if not src:
            return cid, title, None, "无来源链接"
        html = get(src)
        if not html:
            return cid, title, None, "页面抓取失败"
        img = pick_poster_url(html)
        if not img:
            return cid, title, None, "页内无官方海报"
        data = get(img, binary=True)
        if not data or len(data) < 15000:
            return cid, title, None, "海报下载失败/过小"
        ext = "png" if data[:8] == b"\x89PNG\r\n\x1a\n" else ("webp" if data[:4] == b"RIFF" else "jpg")
        return cid, title, (data, ext, hashlib.md5(data).hexdigest(), img), ""

    got, fails, used = {}, [], {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = [pool.submit(work, r) for r in rows]
        done = 0
        for f in as_completed(futs):
            cid, title, res, err = f.result()
            done += 1
            if res:
                data, ext, h, img = res
                if h in used:                      # 官方图重复：留给兜底生成专属海报
                    fails.append({"id": cid, "title": title, "reason": f"与 {used[h]} 同图"})
                else:
                    used[h] = cid
                    name = f"{cid}.{ext}"
                    # 清理该 id 的旧图片（扩展名可能不同，避免新旧并存）
                    for old in existing.get(cid, []):
                        if old != name:
                            try:
                                os.remove(os.path.join(OUT_DIR, old))
                            except OSError:
                                pass
                    with open(os.path.join(OUT_DIR, name), "wb") as fp:
                        fp.write(data)
                    got[cid] = f"/posters/concerts/{name}"
            else:
                fails.append({"id": cid, "title": title, "reason": err})
            if done % 40 == 0:
                print(f"  {done}/{len(rows)} 官方海报 {len(got)}")

    with open(FALLBACK_JSON, "w", encoding="utf-8") as fp:
        json.dump(fails, fp, ensure_ascii=False, indent=1)

    print(f"\n官方海报就位 {len(got)} 场；待兜底 {len(fails)} 场")
    from collections import Counter
    print("原因:", dict(Counter(x["reason"] for x in fails).most_common()))
    print("去重后不同图片数:", len(used))


if __name__ == "__main__":
    main()
