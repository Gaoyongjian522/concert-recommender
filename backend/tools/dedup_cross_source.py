"""
清理「跨来源重复」的演出记录。

背景：
    dedup_concerts.py 只认「来源网址完全相同」作为铁证，因为要避免误合并
    同城同日同馆的两场不同演出。但同一场演出被两个不同来源各抓一次
    （如新闻稿 + 大河票务详情页）时，网址不同，于是留在库里重复展示。

    本脚本处理的 10 组重复，均经人工核对：
      - 同城、同日、同场馆（场馆名去掉城市前缀后一致）
      - 开演时间相同，或一边缺失（存成 00:00，表示只解析到日期）
      - 艺人/标题指向同一场演出
    已排除的两组是「同日同馆不同场次」（下午场 + 晚场），不能合并。

用法：
    python tools/dedup_cross_source.py            # 预览，不改库
    python tools/dedup_cross_source.py --apply    # 备份后执行
"""
from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
DEFAULT_DB = os.path.join(BACKEND, "concert_rec.db")

# (保留, 删除, 是否采用被删记录更完整的标题)
# 保留信息更完整、且带真实行为数据的那条；标题写得更全的一方优先展示。
GROUPS: list[tuple[int, int, bool]] = [
    (797, 8, False),    # 成都 王嘉尔 MAGICMAN 2（新闻源那条有 17 条行为要迁移）
    (98, 370, False),   # 深圳 黎明（98 标题已含巡演名）
    (114, 884, False),  # 重庆 袁一琦 UNKNOWN
    (202, 926, False),  # 三明 音综王牌（202 有完整艺人阵容）
    (243, 642, True),   # 福州 谢霆锋（642 标题带巡演全名）
    (289, 898, True),   # 天津 张智霖（898 标题带巡演全名）
    (468, 903, True),   # 苏州 陈小春（903 标题带巡演全名）
    (504, 888, False),  # 西安 叶世荣（504 标题已更全）
    (726, 887, True),   # 西安 那英（887 标题带巡演全名）
    (773, 909, False),  # 长沙 李伟菘李偲菘
]

# 保留记录缺字段时，从被删记录补过来的字段（须与 concerts 表实际列名一致）
FILL_FIELDS = ("poster_url", "price_tiers", "price_tier", "description",
               "source_url", "province", "category", "duration", "language")


def backup_db(path: str) -> str:
    dst = f"{path}.bak_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    shutil.copy2(path, dst)
    return dst


def move_refs(conn: sqlite3.Connection, keep: int, drop: int) -> dict:
    """把被删记录身上的行为/评分/曝光/订单搬到保留记录，不丢用户历史。"""
    moved = {}

    # 评分：同一用户对同一场只保留一条（表上无唯一约束，需手工判重）
    conn.execute(
        "INSERT INTO ratings (user_id, concert_id, score, created_at) "
        "SELECT r.user_id, ?, r.score, r.created_at FROM ratings r "
        "WHERE r.concert_id = ? AND NOT EXISTS ("
        "  SELECT 1 FROM ratings k WHERE k.concert_id = ? AND k.user_id = r.user_id)",
        [keep, drop, keep],
    )
    conn.execute("DELETE FROM ratings WHERE concert_id = ?", [drop])

    # 标签：同一 (tag_type, tag_value) 去重
    conn.execute(
        "INSERT INTO concert_tags (concert_id, tag_type, tag_value) "
        "SELECT ?, t.tag_type, t.tag_value FROM concert_tags t "
        "WHERE t.concert_id = ? AND NOT EXISTS ("
        "  SELECT 1 FROM concert_tags k WHERE k.concert_id = ? "
        "  AND k.tag_type = t.tag_type AND k.tag_value = t.tag_value)",
        [keep, drop, keep],
    )
    conn.execute("DELETE FROM concert_tags WHERE concert_id = ?", [drop])

    # 行为 / 曝光 / 订单：直接改指向
    for table in ("behaviors", "exposures", "orders"):
        cur = conn.execute(f"UPDATE {table} SET concert_id = ? WHERE concert_id = ?", [keep, drop])
        if cur.rowcount:
            moved[table] = cur.rowcount
    return moved


def fill_missing(conn: sqlite3.Connection, keep: int, drop: int) -> list[str]:
    """保留记录为空的字段，用被删记录的值补上（不覆盖已有内容）。"""
    cols = ", ".join(FILL_FIELDS)
    k = conn.execute(f"SELECT {cols} FROM concerts WHERE id = ?", [keep]).fetchone()
    d = conn.execute(f"SELECT {cols} FROM concerts WHERE id = ?", [drop]).fetchone()
    if not k or not d:
        return []
    filled = []
    for i, col in enumerate(FILL_FIELDS):
        if not (k[i] or "").strip() and (d[i] or "").strip():
            conn.execute(f"UPDATE concerts SET {col} = ? WHERE id = ?", [d[i], keep])
            filled.append(col)
    return filled


def main() -> int:
    ap = argparse.ArgumentParser(description="合并跨来源重复的演出记录")
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--apply", action="store_true", help="真正写库（默认只预览）")
    args = ap.parse_args()

    if not os.path.exists(args.db):
        print(f"找不到数据库：{args.db}")
        return 1

    conn = sqlite3.connect(args.db)
    print(f"数据库：{args.db}\n")

    plan = []
    for keep, drop, use_title in GROUPS:
        k = conn.execute("SELECT id,title,city,start_time FROM concerts WHERE id=?", [keep]).fetchone()
        d = conn.execute("SELECT id,title,city,start_time FROM concerts WHERE id=?", [drop]).fetchone()
        if not k or not d:
            print(f"  [跳过] {keep}/{drop}：记录不存在")
            continue
        plan.append((keep, drop, use_title, k, d))
        print(f"■ 保留 id={keep} {k[2]} {str(k[3])[:16]}  {(k[1] or '')[:40]}")
        print(f"  删除 id={drop} {d[2]} {str(d[3])[:16]}  {(d[1] or '')[:40]}")
        if use_title:
            print(f"       采用更完整标题：{(d[1] or '')[:46]}")
        refs = conn.execute("SELECT count(*) FROM behaviors WHERE concert_id=?", [drop]).fetchone()[0]
        rts = conn.execute("SELECT count(*) FROM ratings WHERE concert_id=?", [drop]).fetchone()[0]
        if refs or rts:
            print(f"       迁移关联：行为 {refs} 条、评分 {rts} 条")

    print(f"\n共 {len(plan)} 组，可清理 {len(plan)} 条记录。")

    if not args.apply:
        print("\n预览结束，未写库。确认无误后加 --apply 执行。")
        return 0

    print(f"\n已备份：{os.path.basename(backup_db(args.db))}")
    total = {"behaviors": 0, "exposures": 0, "orders": 0}
    try:
        for keep, drop, use_title, _k, d in plan:
            moved = move_refs(conn, keep, drop)
            for k2, v in moved.items():
                total[k2] = total.get(k2, 0) + v
            filled = fill_missing(conn, keep, drop)
            # 被删记录的标题更完整时采纳它，避免合并后展示变成「XX演唱会」这种糙标题
            if use_title and (d[1] or "").strip():
                conn.execute("UPDATE concerts SET title = ? WHERE id = ?", [d[1], keep])
            conn.execute("DELETE FROM concerts WHERE id=?", [drop])
            note = f"，补字段 {','.join(filled)}" if filled else ""
            print(f"  合并 {drop} -> {keep}{note}")
        conn.commit()
    finally:
        conn.close()

    print(f"\n完成：删除 {len(plan)} 条重复，迁移行为 {total.get('behaviors', 0)} 条"
          f"、曝光 {total.get('exposures', 0)} 条、订单 {total.get('orders', 0)} 条。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
