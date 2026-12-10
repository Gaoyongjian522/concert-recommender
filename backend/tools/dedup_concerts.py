# -*- coding: utf-8 -*-
"""合并数据库里「同一场演出被写了两条」的重复记录。

背景
----
抓取源（大河票务）会不定期改写演出标题：「理查德·克莱德曼钢琴音乐会武汉站」
和「《爱·永恒》理查德·克莱德曼钢琴音乐会武汉站」指的是同一个详情页、同一场馆、
同一天，但旧版 source_id 用「城市|标题|时间」做哈希，标题一变就插入新记录。
结果是同一个人、同一张海报在首页出现两次。

判定
----
只承认「高置信重复」，宁可漏合并也不误删：
    · 同一城市；
    · 同一开演日期；
    · 场馆名归一后相同或互相包含；
    · 满足以下任意一条：
        a) 来源网址完全相同（铁证：同一个详情页的两次入库，标题写法可能不同）；
        b) 标题经 series.norm_title 归一后属于同一系列（相等 / 子串 / 高相似）。

「同源网址」之所以能当铁证：大河票务每个演出详情页都有唯一 URL，同一 URL 不可能
是两场不同的演出。历史上 real_probe / real_dahe 两批抓取会各自入库同一 URL，
且把艺人字段写歪（如「任贤齐上海」）、标题写法不同，导致标题判定漏掉——
典型如 id=338《齐迹2026》巡回演唱会上海站 与 id=421 任贤齐上海演唱会。
注意：新闻聚合页（real_news）的一条 URL 可能含多场不同演出，但它们的场馆/日期
不同，前面的「同城市 + 同日 + 同馆」已经挡住，不会误合并。
同城同日同馆的两场不同演出（例如剧院一天两场不同音乐会）若来源 URL 不同，
则仍靠标题判定保护，标题差异大就不会命中。

保留哪一条
----------
按「信息完整度」打分，保留分最高的一条（有海报、有票价明细、有来源链接优先），
同分保留 id 较小（先入库）的一条。其余记录的关联数据（评分/收藏/行为/订单/标签）
先迁移到保留记录，再删除重复行。

用法
----
    python tools/dedup_concerts.py              # 只打印，不改库
    python tools/dedup_concerts.py --apply      # 备份后执行合并
"""
from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.series import norm_title, same_series  # noqa: E402

DEFAULT_DB = os.path.join(ROOT, "concert_rec.db")

# 来源可信度：数据冲突时，人工核实过的优先，随机/二手新闻靠后
_SOURCE_RANK = {
    "real_cn": 5,      # 人工核实的策展真实演出
    "manual": 4,       # 管理端手工录入
    "real_dahe": 3,    # 大河票务详情页抓取（字段最全）
    "real_probe": 2,   # 城市定向探测
    "real_news": 1,    # 新闻稿，常有标题但缺票档
}


def _venue_key(name: str) -> str:
    import re
    s = re.sub(r"[（(][^）)]*[）)]", "", name or "")
    return re.sub(r"[\s\-—–·、,，.。:：]", "", s)


def _quality(row) -> tuple:
    """信息完整度打分，分数越高越值得保留。"""
    score = 0
    if (row["poster_url"] or "").strip():
        score += 3
    if (row["price_tiers"] or "").strip():
        score += 2
    if (row["description"] or "").strip():
        score += 1
    if (row["source_url"] or "").strip():
        score += 1
    if row["verified"]:
        score += 1
    score += _SOURCE_RANK.get(row["source"] or "", 0)
    # 时间带具体时分的比 00:00 的可靠（后者往往是没解析出场次时间）
    if "00:00" not in (row["start_time"] or ""):
        score += 1
    return (score, -row["id"])


def _same_venue(a: str, b: str) -> bool:
    ka, kb = _venue_key(a), _venue_key(b)
    if not ka or not kb:
        return False
    if ka == kb:
        return True
    return len(ka) >= 3 and (ka in kb or kb in ka)


def _start_dt(s: str):
    try:
        return datetime.fromisoformat((s or "").replace(" ", "T")[:19])
    except ValueError:
        return None


def _same_session(a: str, b: str) -> bool:
    """同一天内还要区分「下午场 / 晚场」。

    剧院一天连开两场是常态（14:00 与 19:30），两条记录的时间不同、
    座位与票价也不同，不能当成重复合并掉。只有一边时间缺失（存成 00:00）
    或两者相差 3 小时以内，才认为是同一场的重复录入。
    """
    da, db_ = _start_dt(a), _start_dt(b)
    if not da or not db_:
        return True
    if da.date() != db_.date():
        return False
    # 00:00 通常表示「只解析到日期，没解析到时分」，不参与场次区分
    if da.hour == 0 and da.minute == 0:
        return True
    if db_.hour == 0 and db_.minute == 0:
        return True
    return abs((da - db_).total_seconds()) <= 3 * 3600


def find_duplicate_groups(rows) -> list[list]:
    """返回重复组（每组 ≥2 条），按「同城 + 同日」分桶后再做标题判定。"""
    buckets: dict[tuple, list] = {}
    for r in rows:
        day = (r["start_time"] or "")[:10]
        buckets.setdefault((r["city"] or "", day), []).append(r)

    groups = []
    for members in buckets.values():
        if len(members) < 2:
            continue
        used = [False] * len(members)
        for i in range(len(members)):
            if used[i]:
                continue
            cluster = [members[i]]
            used[i] = True
            for j in range(i + 1, len(members)):
                if used[j]:
                    continue
                if not _same_venue(members[i]["venue"], members[j]["venue"]):
                    continue
                if not _same_session(members[i]["start_time"], members[j]["start_time"]):
                    continue
                # 铁证：来源网址相同即同一详情页的重复入库，标题写法/艺人字段
                # 可能被抓取批次写歪，不能依赖标题相似度。
                # 只认这一条（不做标题模糊合并），确保绝不误合并同城同日同馆的
                # 两场不同演出——这是「只合并铁证重复」的口径。
                ui = (members[i]["source_url"] or "").strip()
                uj = (members[j]["source_url"] or "").strip()
                same_source = bool(ui) and ui == uj
                if same_source:
                    cluster.append(members[j])
                    used[j] = True
            if len(cluster) > 1:
                groups.append(cluster)
    return groups


def _merge_refs(conn: sqlite3.Connection, keep_id: int, drop_ids: list[int]) -> dict:
    """把重复记录身上的关联数据搬到保留记录上。"""
    moved = {}
    if not drop_ids:
        return moved
    marks = ",".join("?" * len(drop_ids))

    # 标签：同一 (tag_type, tag_value) 已存在就跳过
    conn.execute(
        f"INSERT OR IGNORE INTO concert_tags (concert_id, tag_type, tag_value) "
        f"SELECT ?, tag_type, tag_value FROM concert_tags WHERE concert_id IN ({marks})",
        [keep_id, *drop_ids],
    )
    conn.execute(f"DELETE FROM concert_tags WHERE concert_id IN ({marks})", drop_ids)

    # 评分：一个用户对「同一场」只该有一条评分
    conn.execute(
        f"INSERT OR IGNORE INTO ratings (user_id, concert_id, score, created_at) "
        f"SELECT user_id, ?, score, created_at FROM ratings WHERE concert_id IN ({marks})",
        [keep_id, *drop_ids],
    )
    conn.execute(f"DELETE FROM ratings WHERE concert_id IN ({marks})", drop_ids)

    # 行为 / 曝光 / 订单：直接改指向，保留完整历史（购物意向不能丢）
    for table in ("behaviors", "exposures", "orders"):
        cur = conn.execute(
            f"UPDATE {table} SET concert_id = ? WHERE concert_id IN ({marks})",
            [keep_id, *drop_ids],
        )
        if cur.rowcount:
            moved[table] = cur.rowcount
    return moved


def main() -> int:
    ap = argparse.ArgumentParser(description="合并同一场演出的重复记录")
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--apply", action="store_true", help="真正写库（默认只预览）")
    ap.add_argument("--show", type=int, default=15, help="预览时打印多少组")
    args = ap.parse_args()

    if not os.path.exists(args.db):
        print(f"找不到数据库：{args.db}")
        return 1

    conn = sqlite3.connect(args.db)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT id, title, artist, city, venue, start_time, poster_url, price_tiers,"
        " description, source_url, source, verified FROM concerts"
    ).fetchall()

    groups = find_duplicate_groups(rows)
    total_drop = sum(len(g) - 1 for g in groups)
    print(f"扫描 {len(rows)} 条演出，发现 {len(groups)} 组重复，可清理 {total_drop} 条")

    for g in groups[: args.show]:
        keep = max(g, key=_quality)
        print(f"\n  保留 #{keep['id']} {keep['title'][:38]}")
        for r in g:
            if r["id"] != keep["id"]:
                print(f"    合并 #{r['id']} {r['title'][:38]}")

    if not groups:
        return 0

    if not args.apply:
        print("\n（预览模式，未改动数据库。确认无误后加 --apply 执行）")
        return 0

    # 备份：任何批量删除都必须留退路
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    backup = f"{args.db}.bak-{stamp}"
    shutil.copy2(args.db, backup)
    print(f"\n已备份数据库：{backup}")

    removed = 0
    for g in groups:
        keep = max(g, key=_quality)
        drop_ids = [r["id"] for r in g if r["id"] != keep["id"]]
        # 同一组内如果还有「更完整的海报」在别的记录上，先补给保留记录
        best_poster = next(
            (r["poster_url"] for r in g if (r["poster_url"] or "").strip()), ""
        )
        if best_poster and not (keep["poster_url"] or "").strip():
            conn.execute(
                "UPDATE concerts SET poster_url = ? WHERE id = ?", (best_poster, keep["id"])
            )
        moved = _merge_refs(conn, keep["id"], drop_ids)
        conn.executemany("DELETE FROM concerts WHERE id = ?", [(i,) for i in drop_ids])
        removed += len(drop_ids)
        if moved:
            print(f"  #{keep['id']} 迁移 {moved}")

    conn.commit()
    left = conn.execute("SELECT COUNT(*) FROM concerts").fetchone()[0]
    print(f"完成：删除 {removed} 条重复，剩余 {left} 条")
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
