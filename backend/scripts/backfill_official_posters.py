# -*- coding: utf-8 -*-
"""批量回填官方海报（一次性 / 维护用）。

做什么
------
遍历库里的演出，按 source_url 打开大河票务详情页，取主办方真实海报，
压缩后存到 frontend/public/posters/concerts/{id}.jpg，并回写 poster_url。
已有合成图的场次不用管：posters.py 的映射重建会"官方优先、缺图用合成"。

用法
----
    python backend/scripts/backfill_official_posters.py --limit 6 --dry-run   # 先看几条
    python backend/scripts/backfill_official_posters.py --limit 20            # 小批试跑
    python backend/scripts/backfill_official_posters.py                       # 全量回填
    python backend/scripts/backfill_official_posters.py --ids 13,16,18        # 指定场次
    python backend/scripts/backfill_official_posters.py --force --ids 13      # 强制重抓

说明
----
- 每场之间间隔 0.6s，单场最多试 3 张候选图，不给对方站点压力；
- 同一张图只给一场用（跨批次 md5 台账），其余继续用合成图；
- 单条失败只跳过该条，脚本可重复执行（幂等）。
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
sys.path.insert(0, BACKEND)           # 让脚本能 import app.*

from app.data import poster_source as ps   # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="批量回填官方海报")
    ap.add_argument("--limit", type=int, default=None, help="最多处理多少场")
    ap.add_argument("--ids", type=str, default="", help="只处理指定 id，逗号分隔")
    ap.add_argument("--force", action="store_true", help="已存在也重抓")
    ap.add_argument("--all", action="store_true",
                    help="连已有官方图的场次也纳入（默认只补 poster_url 为空的）")
    ap.add_argument("--dry-run", action="store_true", help="只统计不抓取")
    args = ap.parse_args()

    if ps.Image is None:
        print("缺少 Pillow，无法处理图片：pip install Pillow")
        return 2

    ids = [i.strip() for i in args.ids.split(",") if i.strip().isdigit()]
    rows = ps._rows_sqlite(ids or None, only_missing=not args.all)
    if args.limit:
        rows = rows[: args.limit]

    print(f"待处理 {len(rows)} 场 → {ps.OUT_DIR}")
    if args.dry_run:
        for cid, title, src in rows[:20]:
            print(f"  {cid:>4}  {title[:34]:36} {src or '（无来源链接）'}")
        if len(rows) > 20:
            print(f"  ... 其余 {len(rows) - 20} 场略")
        return 0

    res = ps.backfill(ids=[r[0] for r in rows], force=args.force,
                      only_missing=not args.all)
    print(f"\n完成：成功 {res.get('ok', 0)} / 失败 {res.get('fail', 0)} / "
          f"共 {res.get('total', 0)} 场，用时 {res.get('duration_sec', 0)}s")
    print(f"官方图目录：{ps.OUT_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
