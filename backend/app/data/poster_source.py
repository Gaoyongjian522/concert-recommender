# -*- coding: utf-8 -*-
"""官方海报抓取：把演出详情页里主办方出的真实海报落盘到本地。

为什么需要它
------------
`backend/app/posters.py` 能用底图合成"看起来像"的海报，但终究不是真图。
而每场演出的 source_url（大河票务详情页）页面上本来就挂着该场演出的官方海报，
图床 img.dahepiao.com 无防盗链、无需登录（实测 20/20 场都有）。
既然如此，优先用真图，合成图退为"抓不到时的兜底"。

为什么不去爬大麦 / 猫眼
----------------------
- 猫眼：首页 302 跳验证，无头浏览器直接 403，必须真实登录 Cookie + 人工过滑块；
- 大麦：页面是 JS 空壳，数据走 mtop 接口。接口签名可以算（实测 SUCCESS），
  但未登录时搜索返回 0 条 —— 能力收在登录态之后，且接口不公开、随时变。
两者都不适合做常驻自动抓取，也与其服务条款冲突。大河详情页是稳定且已授权的抓取面。

关键实现
--------
1. 从详情页取所有 `/uploads/allimg/` 图片（按出现顺序），逐个下载校验：
   竖版（高 ≥ 宽 1.2 倍）、宽 ≥ 480、面积 ≥ 30 万像素 —— 满足即认为是海报；
2. 统一转 RGB、压到宽 800 / JPEG q85（原图约 250KB → 约 90KB）；
3. 全批 md5 去重（同一张图只给一场用，其余留给合成图，避免列表里出现同图）；
4. 幂等：已存在且未 force 的场次直接跳过；单条失败只跳过该条；
5. 落盘到 frontend/public/posters/concerts/{id}.jpg —— 与既有官方海报同目录，
   posters.py 的 _official_map() 会自动把它当官方图、不再覆盖。
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import re
import sqlite3
import time
import urllib.request

try:                                    # Pillow 缺失时整模块降级为 no-op
    from PIL import Image
except Exception:                       # pragma: no cover
    Image = None                        # type: ignore

HERE = os.path.dirname(os.path.abspath(__file__))          # backend/app/data
BACKEND = os.path.dirname(os.path.dirname(HERE))           # backend
ROOT = os.path.dirname(BACKEND)                            # 项目根
FRONTEND = os.path.join(ROOT, "frontend")
DB_PATH = os.path.join(BACKEND, "concert_rec.db")
OUT_DIR = os.path.join(FRONTEND, "public", "posters", "concerts")
URL_PREFIX = "/posters/concerts/"
HASH_JSON = os.path.join(OUT_DIR, ".official_hashes.json")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")

TIMEOUT = 12          # 详情页/图片下载超时（秒）
# 门槛说明：卡片实际显示宽度约 200px，340px 宽的图在卡片上依然清晰。
# 早期设为 480/30万 时，大量「340×458」这类真实竖版海报被误判为缩略图而放弃，
# 结果退回程序合成图（用户一眼看得出是 AI 做的）。放宽到 300/12万 后，
# 这些真海报能正常入库；白底大字图仍由 _looks_blank 拦截，横幅/方图仍被
# 竖版比例挡住，不会把配图当海报。
MIN_W = 300           # 海报最小宽度（卡片约 200px，300 已足够清晰）
MIN_AREA = 120_000    # 最小面积（约 340x360）
PORTRAIT_RATIO = 1.2  # 竖版判定：高/宽 ≥ 1.2（官方海报多为 3:4）
TARGET_W = 800        # 落盘宽度（只缩不放，小图保持原宽避免插值糊）
QUALITY = 85          # JPEG 质量
MAX_PROBE = 3         # 单场最多试 3 张候选图，控制对方压力
INTERVAL = 0.6        # 每场之间的间隔（秒）


# ------------------------------------------------------------------ 网络
def _get(url: str, binary: bool = False, referer: str = "https://www.dahepiao.com/"):
    """带 UA/Referer 的 GET，失败返回空串/空字节，不抛异常。"""
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": UA,
            "Referer": referer,
            "Accept-Encoding": "gzip",
        })
        resp = urllib.request.urlopen(req, timeout=TIMEOUT)
        raw = resp.read()
        if resp.headers.get("Content-Encoding") == "gzip" and not binary:
            raw = gzip.decompress(raw)
        return raw if binary else raw.decode("utf-8", "ignore")
    except Exception:
        return b"" if binary else ""


def _candidates(html: str) -> list[str]:
    """本场演出的海报候选（按页面顺序）。

    详情页里除了本场海报，还有「热门演出 / 猜你喜欢」等推荐位，
    它们的封面图同样是 allimg 图床、同样竖版 —— 直接取"第一张合格的图"
    会把别的演出的海报安到这一场头上（实测踩过：梨园春被配成克莱德曼）。

    做法：以推荐区块的标题为界，只保留它之前的图；本场海报永远排在最前，
    所以最多只看前 2 张。界内没有合格图就放弃官方图、回退合成海报。
    """
    html = html or ""
    items = [(m.start(), m.group(1)) for m in re.finditer(
        r'(?:src|data-src|data-original)="(https?://[^"]+/uploads/allimg/[^"]+)"', html)]
    # 推荐区块起点：出现在它之后的图都不属于本场演出
    cut = len(html)
    for marker in ("热门演出", "猜你喜欢", "相关推荐", "最近浏览", "热门推荐"):
        pos = html.find(marker)
        if pos != -1:
            cut = min(cut, pos)

    out: list[str] = []
    for pos, url in items:
        if pos >= cut:
            break
        if re.search(r"\.(jpg|jpeg|png|webp)(\?|$)", url, re.I) and url not in out:
            out.append(url)
        if len(out) >= 2:
            break
    return out


def _load(url: str):
    """下载并解码一张图，返回 (原始字节, PIL.Image)；不是可用图片则 None。"""
    if Image is None:
        return None
    data = _get(url, binary=True)
    if not data or len(data) < 8000:      # 太小基本是图标/占位图
        return None
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
    except Exception:
        return None
    return data, im


def _looks_blank(im) -> bool:
    """白底大字 / 纯色图：这类"只印了个名字"的图放卡片上还不如合成海报。

    做法：缩到 64x64 后统计"三通道都很亮"的像素占比，
    超过一半就判定为白底图（正常演出海报的背景很少这么亮）。
    """
    try:
        small = im.convert("RGB").resize((64, 64))
    except Exception:
        return False
    px = list(small.getdata())
    bright = sum(1 for r, g, b in px if r > 235 and g > 235 and b > 235)
    return bright / len(px) > 0.5


def _is_poster(im) -> bool:
    """竖版 + 够宽 + 够大 + 不是白底大字，才认为这是演出海报。"""
    w, h = im.size
    return (w >= MIN_W and h >= w * PORTRAIT_RATIO and w * h >= MIN_AREA
            and not _looks_blank(im))


def _normalize(im) -> bytes:
    """统一成 RGB、宽 800 的 JPEG，控制体积也统一前端解码开销。"""
    if im.mode != "RGB":
        im = im.convert("RGB")
    if im.width > TARGET_W:
        im = im.resize((TARGET_W, round(im.height * TARGET_W / im.width)), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=QUALITY, optimize=True, progressive=True)
    return buf.getvalue()


# ------------------------------------------------------------------ 去重台账
def _load_hashes() -> dict:
    """md5 -> 已占用该图的演出 id，用于跨批次去重。"""
    try:
        with open(HASH_JSON, encoding="utf-8") as f:
            return {str(k): int(v) for k, v in json.load(f).items()}
    except Exception:
        return {}


def _save_hashes(seen: dict) -> None:
    try:
        os.makedirs(OUT_DIR, exist_ok=True)
        with open(HASH_JSON, "w", encoding="utf-8") as f:
            json.dump(seen, f, ensure_ascii=False)
    except Exception:
        pass                            # 台账写失败不影响主流程


# ------------------------------------------------------------------ 单场抓取
def fetch_one(cid: int, source_url: str, seen: dict | None = None,
              force: bool = False) -> str:
    """抓一场的官方海报并落盘。

    返回空串表示"这场没有可用官方图"（调用方继续用合成图兜底），
    返回 URL 路径表示已就绪（/posters/concerts/{id}.jpg）。
    """
    if Image is None:
        return ""
    target = os.path.join(OUT_DIR, f"{cid}.jpg")
    if os.path.exists(target) and not force:
        # 已有文件也要体检：早期脚本抓的图可能过小（缩略图糊）、
        # 过大（白占体积），或是"白底只有名字"的 logo 图。
        bad = False
        try:
            im = Image.open(target)
            im.load()
            if im.width < MIN_W or _looks_blank(im):
                bad = True
            else:
                if im.width > TARGET_W * 1.2:
                    with open(target, "wb") as f:
                        f.write(_normalize(im))
                return f"{URL_PREFIX}{cid}.jpg"
        except Exception:
            bad = True
        if bad:                           # 不合格就删掉重抓，避免继续用劣质图
            try:
                os.remove(target)
            except OSError:
                pass
    if not source_url:
        return ""

    html = _get(source_url)
    if not html:
        return ""                       # 网络失败：保留已有文件，别误删好图

    seen = seen if seen is not None else _load_hashes()
    for url in _candidates(html)[:MAX_PROBE]:
        got = _load(url)
        if not got:
            continue
        raw, im = got
        if not _is_poster(im):
            continue
        digest = hashlib.md5(raw).hexdigest()
        owner = seen.get(digest)
        if owner is not None and int(owner) != int(cid):
            continue                    # 同一张图已被别的场次占用，留给合成图
        data = _normalize(im)
        os.makedirs(OUT_DIR, exist_ok=True)
        with open(target, "wb") as f:
            f.write(data)
        for ext in ("png", "webp", "jpeg"):   # 清掉同 id 的其它扩展，避免路径二义
            stale = os.path.join(OUT_DIR, f"{cid}.{ext}")
            if os.path.exists(stale):
                try:
                    os.remove(stale)
                except OSError:
                    pass
        seen[digest] = int(cid)
        return f"{URL_PREFIX}{cid}.jpg"

    # 页面上确实没有本场的合格海报（如只有白底 logo / 只有推荐位图）：
    # 把可能残留的旧图删掉，让合成海报接管，避免显示"别人的海报"。
    if os.path.exists(target):
        try:
            os.remove(target)
        except OSError:
            pass
    return ""


# ------------------------------------------------------------------ 批量
def _rows_sqlite(ids=None, only_missing: bool = False):
    """(id, title, source_url) 列表；only_missing 只取还没有官方图的场次。

    只取大河票务详情页的场次：真实海报挂在这些页面里。
    其它来源（如新闻聚合页）没有该场演出的专属海报，硬抓只会拿到文章配图。
    """
    sql = "select id, title, source_url from concerts"
    where = ["source_url like '%dahepiao%'"]
    if ids:
        where.append("id in (%s)" % ",".join(str(int(i)) for i in ids))
    if only_missing:
        where.append("(poster_url is null or poster_url = '')")
    sql += " where " + " and ".join(where) + " order by id"
    con = sqlite3.connect(DB_PATH)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def backfill(db=None, ids=None, limit: int | None = None, force: bool = False,
             only_missing: bool = False, verbose: bool = True) -> dict:
    """批量补官方海报。

    db           传入 SQLAlchemy 会话时用 ORM 回写 poster_url（同步流程调用）；
                 为 None 时脚本场景直接用 sqlite3 回写。
    ids          只处理指定 id；None 表示全库。
    limit        最多处理多少场（每轮限流，避免一次打太多请求）。
    force        已存在也重抓。
    only_missing 只处理 poster_url 为空的场次。
    """
    if Image is None:
        return {"ok": 0, "fail": 0, "skip": "no-pillow"}

    rows = _rows_sqlite(ids, only_missing)
    if limit:
        rows = rows[: int(limit)]
    if not rows:
        return {"ok": 0, "fail": 0, "total": 0}

    seen = _load_hashes()
    ok = fail = 0
    done_ids: list[tuple[int, str]] = []
    t0 = time.time()
    for i, (cid, title, src) in enumerate(rows, 1):
        path = fetch_one(int(cid), src or "", seen=seen, force=force)
        if path:
            ok += 1
            done_ids.append((int(cid), path))
        else:
            fail += 1
        if verbose and i % 50 == 0:
            print(f"  [posters] {i}/{len(rows)} 成功 {ok} 失败 {fail}")
        time.sleep(INTERVAL)

    _save_hashes(seen)

    # 回写数据库：poster_url 记相对路径，前端可直接当图片地址用
    if done_ids:
        if db is not None:
            from sqlalchemy import text
            for cid, path in done_ids:
                db.execute(text("update concerts set poster_url=:p where id=:i"),
                           {"p": path, "i": cid})
            db.commit()
        else:
            con = sqlite3.connect(DB_PATH)
            try:
                con.executemany("update concerts set poster_url=? where id=?",
                                [(p, c) for c, p in done_ids])
                con.commit()
            finally:
                con.close()

    # 有新增/删除官方图，都要让映射文件与磁盘一致（官方优先，其余合成图）
    # 删除也要重建：否则映射仍指向已被清掉的错图，前端会 404
    if rows:
        try:
            from ..posters import rewrite_mapping
            rewrite_mapping()
        except Exception as e:
            print("[posters] 映射重建跳过：", e)

    return {
        "ok": ok, "fail": fail, "total": len(rows),
        "duration_sec": round(time.time() - t0, 1),
    }


def fill_missing(db, limit: int = 20) -> int:
    """同步流程用：给本轮新增/仍缺图的场次补官方海报，返回成功张数。

    限流到 limit 张，避免每次启动都对票务站发几百个请求。
    """
    try:
        res = backfill(db=db, limit=limit, only_missing=True, verbose=False)
        return int(res.get("ok", 0))
    except Exception as e:
        print("[posters] 官方海报抓取跳过：", e)
        return 0
