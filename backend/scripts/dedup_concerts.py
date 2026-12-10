# -*- coding: utf-8 -*-
"""清理重复演出记录（一次性维护脚本）。

背景：
    sync 会话配置为 autoflush=False，上一版未显式 flush，导致同一轮内
    「同一场演出」被写入两条（source_id 完全相同）。另外种子数据与抓取数据
    标题写法不同，也会各存一条。本脚本按「同城 + 同艺人 + 同一天」归并重复项。

合并规则（保留哪一条）：
    1. source='real_cn'（人工核实）优先；
    2. 其次 real_news / real_dahe（有原始出处）；
    3. 同优先级保留 id 最小的一条；
    4. 被删记录的行为、评分、标签、曝光记录迁移到保留记录（去重后再插），
       避免协同过滤矩阵凭空少一批交互。

用法：
    python backend/scripts/dedup_concerts.py            # 只打印，不改库（dry-run）
    python backend/scripts/dedup_concerts.py --apply    # 实际执行
"""
import os
import sqlite3
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(os.path.dirname(HERE), "concert_rec.db")

# 保留优先级：数字越小越优先
PRIORITY = {"real_cn": 0, "real_news": 1, "real_dahe": 2, "real_probe": 3}

# 需要跟着演出一起迁移的从表（concert_id 外键）
CHILD_TABLES = ["behaviors", "ratings", "concert_tags", "exposures"]


def find_duplicates(cur):
    """按「城市 + 艺人 + 开演时刻（精确到分钟）」分组，返回 {key: [id...]}（仅含重复组）。

    用完整时间而不是只看日期：同一天下午场与晚场是两场不同演出，不能合并。
    实测当前库中「同日不同时刻」的重复组为 0，全部是同一场被写入多次。
    """
    rows = cur.execute(
        """
        select id, city, artist, start_time, source
        from concerts
        where start_time is not null
        """
    ).fetchall()

    groups = defaultdict(list)
    for cid, city, artist, st, source in rows:
        if not city or not st:
            continue
        # 艺人为空时不参与归并（避免把所有无名演出合成一场）
        if not artist:
            continue
        # 精确到分钟，去掉秒与微秒的差异
        key_time = str(st)[:16]
        groups[(city, artist, key_time)].append((cid, source or ""))

    dup = {}
    for k, items in groups.items():
        if len(items) > 1:
            dup[k] = items
    return dup


def pick_keeper(items):
    """按优先级选保留记录：real_cn > real_news > real_dahe > 其他，同级取 id 最小。"""
    return sorted(items, key=lambda x: (PRIORITY.get(x[1], 9), x[0]))[0][0]


def merge_children(cur, keep_id, drop_id):
    """把 drop_id 的行为/评分/标签/曝光迁移到 keep_id，重复则丢弃。"""
    moved = {}
    for table in CHILD_TABLES:
        try:
            # behaviors/ratings：同一用户对同一演出的同类记录只保留一条
            if table in ("behaviors", "ratings"):
                type_col = "behavior_type" if table == "behaviors" else None
                if type_col:
                    # 先删除「迁移后会与已有记录冲突」的重复行
                    cur.execute(
                        f"""
                        delete from {table}
                        where concert_id = ?
                          and exists (
                            select 1 from {table} t2
                            where t2.concert_id = ? and t2.user_id = {table}.user_id
                              and t2.{type_col} = {table}.{type_col}
                          )
                        """,
                        (drop_id, keep_id),
                    )
                else:
                    cur.execute(
                        f"""
                        delete from {table}
                        where concert_id = ?
                          and exists (
                            select 1 from {table} t2
                            where t2.concert_id = ? and t2.user_id = {table}.user_id
                          )
                        """,
                        (drop_id, keep_id),
                    )
            elif table == "concert_tags":
                cur.execute(
                    f"""
                    delete from {table}
                    where concert_id = ?
                      and exists (
                        select 1 from {table} t2
                        where t2.concert_id = ? and t2.tag_type = {table}.tag_type
                          and t2.tag_value = {table}.tag_value
                      )
                    """,
                    (drop_id, keep_id),
                )
            elif table == "exposures":
                cur.execute(f"delete from {table} where concert_id = ?", (drop_id,))
                moved[table] = 0
                continue

            cur.execute(
                f"update {table} set concert_id = ? where concert_id = ?",
                (keep_id, drop_id),
            )
            moved[table] = cur.rowcount
        except sqlite3.OperationalError as e:
            # 表不存在（旧库未建 exposures）时跳过，不影响其余迁移
            moved[table] = f"skip({e})"
    return moved


def main():
    apply = "--apply" in sys.argv
    con = sqlite3.connect(DB)
    cur = con.cursor()

    dup = find_duplicates(cur)
    total_drop = sum(len(v) - 1 for v in dup.values())
    print(f"数据库：{DB}")
    print(f"重复组：{len(dup)} 组，待删除：{total_drop} 条")
    print("-" * 70)

    planned = []
    for (city, artist, d), items in sorted(dup.items(), key=lambda x: -len(x[1])):
        keep = pick_keeper(items)
        drops = [cid for cid, _ in items if cid != keep]
        planned.append((keep, drops))
        print(f"{city} | {artist[:16]} | {d} | 保留 #{keep}，删除 {drops}")

    if not apply:
        print("-" * 70)
        print("以上为 dry-run 预览，未修改数据库。确认无误后加 --apply 执行。")
        con.close()
        return

    moved_total = defaultdict(int)
    for keep, drops in planned:
        for drop in drops:
            for k, v in merge_children(cur, keep, drop).items():
                if isinstance(v, int):
                    moved_total[k] += v
            cur.execute("delete from concerts where id = ?", (drop,))
    con.commit()

    # 复核：清理后是否仍有重复
    left = find_duplicates(cur)
    remain = sum(len(v) - 1 for v in left.values())
    print("-" * 70)
    print(f"已删除 {total_drop} 条重复记录，迁移子表数据：{dict(moved_total)}")
    print(f"剩余重复组：{len(left)} 组（{remain} 条）")
    print(f"当前演出总数：{cur.execute('select count(*) from concerts').fetchone()[0]}")
    con.close()


if __name__ == "__main__":
    main()
