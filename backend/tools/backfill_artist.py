# -*- coding: utf-8 -*-
"""定向补抓某位艺人的全部巡演场次。

背景：日常同步每轮只抓少量详情页，某位歌手的巡演往往只进来一两个城市，
用户在「全部演出」里搜她，看到的场次比官方票务站少。这个工具用大河票务的
站内搜索，把该艺人名下的全部在售场次一次性抓全并幂等写入数据库。

用法：
    python tools/backfill_artist.py --artist 陈粒            # 试运行，只打印不写库
    python tools/backfill_artist.py --artist 陈粒 --apply    # 写库（自动备份数据库）

说明：
- 站内搜索是模糊的，搜「陈粒」会混入「陈佳」「陈嘉桦」等，所以入库前按
  「标题或艺人字段包含关键词」做一次过滤，避免把同姓歌手一起写进来。
- 已存在的场次走 upsert 更新（票价、海报可能更新），不会重复插入。
"""
import argparse
import os
import shutil
import sys
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
sys.path.insert(0, BACKEND)

from app import models                            # noqa: E402
from app.data.live_crawler import collect         # noqa: E402
from app.database import SessionLocal             # noqa: E402
from app.data.sync import upsert_concert          # noqa: E402


def backup_db() -> str:
    """写库前先整库备份，文件名带时间戳，便于回滚。"""
    src = os.path.join(BACKEND, "concert_rec.db")
    dst = f"{src}.bak_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    shutil.copy2(src, dst)
    return dst


def _existing_same_day(db, kw: str, d: dict):
    """库里已有「同城 + 同日 + 该艺人」的场次就返回它。

    抓取到的标题往往比库里的简略（「陈粒泉州演唱会」vs
    「2026陈粒「一粒」十周年巡回演唱会-泉州站」）。若直接走 upsert，
    会用简略标题覆盖掉信息更全的旧记录，所以这里先挡一道：已存在就跳过。
    """
    city, start = d.get("city"), d.get("start_time")
    if not city or not start:
        return None
    day0 = datetime.combine(start.date(), datetime.min.time())
    rows = (
        db.query(models.Concert)
        .filter(models.Concert.city == city)
        .filter(models.Concert.start_time >= day0)
        .filter(models.Concert.start_time < day0 + timedelta(days=1))
        .all()
    )
    for r in rows:
        if kw in (r.title or "") or kw in (r.artist or ""):
            return r
    return None


def main() -> None:
    ap = argparse.ArgumentParser(description="定向补抓某位艺人的全部场次")
    ap.add_argument("--artist", required=True, help="艺人名，如 陈粒")
    ap.add_argument("--apply", action="store_true", help="真正写库（默认只试运行）")
    ap.add_argument("--max-detail", type=int, default=25, help="最多解析多少个详情页")
    args = ap.parse_args()

    kw = args.artist.strip()
    print(f"正在搜索并解析「{kw}」的场次，请稍候…")

    res = collect(
        known_keys=set(),          # 传空集：不受已入库记录影响，确保能重新核对
        page_span=0,               # 只做定向搜索，不翻列表页
        max_detail=args.max_detail,
        keywords=[kw],
        budget_sec=150,
    )

    # 站内搜索为模糊匹配，必须按关键词二次过滤：
    # 标题或艺人字段里出现该艺人才算她的场次。
    hits = []
    for d in res.get("rows", []):
        text = f"{d.get('title') or ''}{d.get('artist') or ''}"
        if kw in text:
            hits.append(d)

    print(f"搜索命中 {res.get('searched', 0)} 条，详情解析成功 {res.get('detail_ok', 0)} 条，"
          f"其中属于「{kw}」的 {len(hits)} 条\n")

    if not hits:
        print("没有抓到有效场次，未做任何修改。")
        return

    db = SessionLocal()
    try:
        new_items, old_items = [], []
        for d in sorted(hits, key=lambda x: str(x.get("start_time") or "")):
            (old_items if _existing_same_day(db, kw, d) else new_items).append(d)

        for d in hits:
            st = str(d.get("start_time") or "")[:10]
            tag = "已存在" if d in old_items else "待新增"
            print(f"  [{tag}] {d.get('city', ''):<6} {st}  {(d.get('title') or '')[:40]}")

        if not new_items:
            print("\n库里已有这些场次，无需新增。")
            return

        if not args.apply:
            print(f"\n试运行结束，未写库。将新增 {len(new_items)} 场，"
                  f"跳过已存在 {len(old_items)} 场。确认后加 --apply 执行。")
            return

        bak = backup_db()
        print(f"\n已备份数据库：{os.path.basename(bak)}")

        stat = {"inserted": 0, "updated": 0, "skipped": 0}
        for d in new_items:
            r = upsert_concert(db, d)
            stat[r] = stat.get(r, 0) + 1
        db.commit()
    finally:
        db.close()

    print(f"写库完成：新增 {stat['inserted']} 条，更新 {stat['updated']} 条，"
          f"跳过 {stat['skipped']} 条")


if __name__ == "__main__":
    main()
