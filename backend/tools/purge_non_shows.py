# -*- coding: utf-8 -*-
"""清理库里混入的「非演出」记录（车展、宠物博览会等）。

来源
----
大河票务的列表页正则曾把 /zhanlanxiuxian/（展览休闲）栏目也抓进来，
车展、宠物博览会被当成「音乐剧/演唱会」入库。live_crawler 现已加拦截，
本脚本负责清理历史残留。

做法
----
1. 备份整个 SQLite 到 concert_rec.db.bak_非演出清理（保留回滚余地）；
2. 按黑名单匹配标题，找出非演出记录（默认 4 条，见 NON_SHOW_IDS）；
3. 删除这些记录及其在 behaviors / ratings / concert_tags / favorites /
   orders 等表里的关联行（脏数据的行为没有迁移价值，直接删除）；
4. 打印清理前后对比。

用法
----
    python tools/purge_non_shows.py            # 只预览，不改库
    python tools/purge_non_shows.py --apply    # 备份后执行
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import sqlite3

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DB = os.path.join(ROOT, "concert_rec.db")

# 已确认的非演出记录（车展/宠物博览会），其余靠标题关键词在库里再扫一遍
NON_SHOW_IDS = [21, 83, 306, 356]
NON_SHOW_TITLE = re.compile(r"(展览会|汽车展|车展|博览会|展销会|交易会|宠物展|漫展)")

# 可能引用 concert_id 的表（清理时用）
REF_TABLES = ("behaviors", "ratings", "concert_tags", "favorites",
              "orders", "impressions", "recommend_logs")


def find_targets(conn):
    ids = set(NON_SHOW_IDS)
    for rid, title in conn.execute("select id, title from concerts"):
        if NON_SHOW_TITLE.search(title or ""):
            ids.add(rid)
    rows = list(conn.execute(
        f"select id, title, category, source_url from concerts where id in ({','.join(map(str, ids))})"
    ))
    return rows


def main():
    ap = argparse.ArgumentParser(description="清理非演出脏数据")
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--apply", action="store_true", help="真正执行（默认只预览）")
    args = ap.parse_args()

    conn = sqlite3.connect(args.db)
    targets = find_targets(conn)
    print(f"待清理非演出记录 {len(targets)} 条：")
    for r in targets:
        print(f"  id={r[0]} | {r[1][:44]} | 类目={r[2]}")
    ids = [r[0] for r in targets]
    if not ids:
        print("无需清理。")
        return

    if not args.apply:
        print("\n（预览模式，未改动数据库。加 --apply 执行。）")
        return

    bak = args.db + ".bak_非演出清理"
    shutil.copy2(args.db, bak)
    print(f"\n已备份 -> {bak}")

    idlist = ",".join(map(str, ids))
    # 先删关联数据（脏数据的行为/评分没有迁移价值）
    tables = [r[0] for r in conn.execute("select name from sqlite_master where type='table'")]
    for t in REF_TABLES:
        if t not in tables:
            continue
        cols = [c[1] for c in conn.execute(f"pragma table_info({t})")]
        if "concert_id" in cols:
            n = conn.execute(f"select count(*) from {t} where concert_id in ({idlist})").fetchone()[0]
            if n:
                conn.execute(f"delete from {t} where concert_id in ({idlist})")
                print(f"  删除 {t} 关联 {n} 行")
    conn.execute(f"delete from concerts where id in ({idlist})")
    conn.commit()
    left = conn.execute("select count(*) from concerts").fetchone()[0]
    print(f"清理完成，现库内演出 {left} 条。")
    conn.close()


if __name__ == "__main__":
    main()
