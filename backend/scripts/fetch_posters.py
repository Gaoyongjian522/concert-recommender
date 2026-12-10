# -*- coding: utf-8 -*-
"""
真实演出图片抓取脚本（一次性工具脚本）。

数据源：必应图片搜索（cn.bing.com/images/search），按「艺人 + 演唱会」
「剧目 + 剧照」等关键词检索，优先下载原图（murl），失败回退必应缩略图（turl）。

产出：
  frontend/public/posters/artists/a001.jpg ...   （艺人/团体现场图）
  frontend/public/posters/works/w001.jpg ...     （话剧/音乐剧/芭蕾/戏曲剧照）
  frontend/src/artist-posters.js                 （艺人名/剧目名 -> 图片路径 的映射）

说明：
- 仅做格式/大小基础校验（JPEG/PNG/WebP 魔数 + 最小体积），抓完人工抽查几张即可。
- 搜不到合适图的主体不写入映射，前端自动回退到品类氛围图。
- 图片版权归原作者所有，仅用于课程设计/毕设演示，勿商用。
"""
import io
import json
import os
import re
import sys
import time
import html as html_mod
import urllib.parse
import urllib.request

# ---- 直接复用 generator.py 里的演出主体池，保证映射与数据一致 ----
BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND_DIR)
from app.data.generator import (  # noqa: E402
    MUSIC_ARTISTS, BANDS, CROSS_TALKERS, TALKERS,
    DRAMA_WORKS, MUSICAL_WORKS, BALLET_WORKS, OPERA_WORKS,
)

FRONTEND_PUBLIC = os.path.join(BACKEND_DIR, "..", "frontend", "public", "posters")
ARTIST_DIR = os.path.join(FRONTEND_PUBLIC, "artists")
WORK_DIR = os.path.join(FRONTEND_PUBLIC, "works")
os.makedirs(ARTIST_DIR, exist_ok=True)
os.makedirs(WORK_DIR, exist_ok=True)

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
MIN_BYTES = 12 * 1024  # 小于 12KB 基本是占位图/损坏图，丢弃


def bing_image_candidates(query: str, limit: int = 10) -> list:
    """必应图片搜索，返回 [(murl, turl), ...] 候选列表。"""
    q = urllib.parse.quote(query)
    url = f"https://cn.bing.com/images/search?q={q}&form=HDRSC2&first=1"
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        html = urllib.request.urlopen(req, timeout=25).read().decode("utf-8", "ignore")
    except Exception as e:
        print(f"    [搜索失败] {e}")
        return []
    blocks = re.findall(r'm="(\{[^"]+\})"', html)
    out = []
    for b in blocks:
        try:
            j = json.loads(html_mod.unescape(b))
        except Exception:
            continue
        murl, turl = j.get("murl"), j.get("turl")
        if murl or turl:
            out.append((murl, turl))
        if len(out) >= limit:
            break
    return out


def _looks_like_image(data: bytes) -> bool:
    """魔数校验：JPEG / PNG / WebP / GIF。"""
    if len(data) < MIN_BYTES:
        return False
    if data[:3] == b"\xff\xd8\xff":  # JPEG
        return True
    if data[:8] == b"\x89PNG\r\n\x1a\n":  # PNG
        return True
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":  # WebP
        return True
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return True
    return False


def _ext_of(data: bytes) -> str:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return ".jpg"


def download_first_valid(candidates: list) -> bytes:
    """按候选顺序下载，返回第一个校验通过的图片字节。原图优先，缩略图兜底。"""
    for murl, turl in candidates:
        for u in (murl, turl):
            if not u:
                continue
            try:
                req = urllib.request.Request(u, headers={"User-Agent": UA})
                data = urllib.request.urlopen(req, timeout=15).read()
            except Exception:
                continue
            if _looks_like_image(data):
                return data
    return b""


def fetch_one(name: str, query: str, save_dir: str, slug: str) -> str:
    """抓取单个主体，成功返回前端可引用的相对路径，失败返回空串。"""
    candidates = bing_image_candidates(query)
    if not candidates:
        print(f"  [无结果] {name}  ({query})")
        return ""
    data = download_first_valid(candidates)
    if not data:
        print(f"  [下载失败] {name}  ({query})")
        return ""
    path = os.path.join(save_dir, slug + _ext_of(data))
    with open(path, "wb") as f:
        f.write(data)
    rel = f"/posters/{os.path.basename(save_dir)}/{os.path.basename(path)}"
    print(f"  [OK] {name} -> {rel}  ({len(data) // 1024}KB)")
    return rel


def main():
    artist_map = {}
    work_map = {}

    # 1. 歌手：「名字 + 演唱会」
    subjects = [(n, f"{n} 演唱会") for n in MUSIC_ARTISTS]
    # 2. 乐队：「名字 + 乐队现场」
    subjects += [(n, f"{n} 乐队 现场") for n in BANDS]
    # 3. 相声：「名字 + 相声演出」
    subjects += [(n, f"{n} 相声 演出") for n in CROSS_TALKERS]
    # 4. 脱口秀：「名字 + 脱口秀」
    subjects += [(n, f"{n} 脱口秀") for n in TALKERS]

    for i, (name, query) in enumerate(subjects, 1):
        slug = f"a{i:03d}"
        rel = fetch_one(name, query, ARTIST_DIR, slug)
        if rel:
            artist_map[name] = rel
        time.sleep(0.8)  # 限速，避免触发反爬

    # 5. 剧目：按品类给不同检索词
    work_queries = []
    for w in DRAMA_WORKS:
        work_queries.append((w, f"{w.strip('《》')} 话剧 剧照"))
    for w in MUSICAL_WORKS:
        work_queries.append((w, f"{w.strip('《》')} 音乐剧"))
    for w in BALLET_WORKS:
        work_queries.append((w, f"{w.strip('《》')} 舞剧"))
    for w in OPERA_WORKS:
        work_queries.append((w, f"{w.strip('《》')} 戏曲"))

    for i, (work, query) in enumerate(work_queries, 1):
        slug = f"w{i:03d}"
        rel = fetch_one(work, query, WORK_DIR, slug)
        if rel:
            work_map[work] = rel
        time.sleep(0.8)

    # 输出前端映射文件
    out_js = os.path.join(BACKEND_DIR, "..", "frontend", "src", "artist-posters.js")
    with open(out_js, "w", encoding="utf-8") as f:
        f.write("// 本文件由 backend/scripts/fetch_posters.py 自动生成，请勿手改。\n")
        f.write("// 艺人/团体名 -> 真实现场图（frontend/public/posters/artists/）\n")
        f.write("export const ARTIST_POSTERS = ")
        f.write(json.dumps(artist_map, ensure_ascii=False, indent=2))
        f.write("\n\n// 剧目名（含书名号）-> 真实剧照（frontend/public/posters/works/）\n")
        f.write("export const WORK_POSTERS = ")
        f.write(json.dumps(work_map, ensure_ascii=False, indent=2))
        f.write("\n")

    print(f"\n完成：艺人图 {len(artist_map)} 张，剧目图 {len(work_map)} 张")
    print(f"映射文件：{os.path.abspath(out_js)}")


if __name__ == "__main__":
    main()
