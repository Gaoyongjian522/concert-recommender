# -*- coding: utf-8 -*-
"""修复「购票链接指向新闻页」的脏数据。

## 问题来源
部分演出是从资讯站（腾讯新闻 / 网易新闻）解析出来的，入库时：
- platform 被填成默认值「大麦网」
- ticket_url 被填成新闻原文链接

结果是详情页显示「平台：大麦网」，点「立即购票」却跳到一篇新闻，
既买不到票，也和展示的平台不一致。

## 修复规则
把新闻类链接替换为「大麦搜索直达」：
    https://search.damai.cn/search.html?keyword=<艺人名>
关键词优先取 artist 字段并做清洗（去掉括号、取空格前的艺人名），
artist 为空时退回标题主标题。搜索页不依赖 itemId，不会因演出下架而 404。

## 用法
    python -m tools.fix_news_links          # 试运行，只打印将要改的内容
    python -m tools.fix_news_links --apply  # 真正写库（自动备份）
"""
from __future__ import annotations

import re
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, urlparse

# 数据库路径：与本脚本同级的 backend 目录下
BACKEND = Path(__file__).resolve().parent.parent
DB = BACKEND / "concert_rec.db"

# 判定「不是购票页」的域名：命中即视为脏链接
NEWS_HOSTS = {
    "news.qq.com", "new.qq.com", "c.m.163.com", "m.163.com",
    "ent.sina.com.cn", "sina.com.cn", "sohu.com", "ifeng.com",
    "baijiahao.baidu.com", "zhihu.com", "douban.com",
}

DAMAI_SEARCH = "https://search.damai.cn/search.html?keyword="

# 个别记录的 artist 字段把巡演名粘在了一起（如「王嘉尔魔术师2」），
# 自动规则切不开，这里按 id 人工修正为纯艺人名，避免搜出一堆无关结果。
KEYWORD_OVERRIDE = {
    8: "王嘉尔",   # 原 artist: 王嘉尔魔术师2
}


def clean_keyword(artist: str, title: str) -> str:
    """从 artist / title 里提炼一个适合搜索的短关键词。

    「谢霆锋 进化」→「谢霆锋」；「梁咏琪 LOVE GiGi爱自己」→「梁咏琪」；
    括号内容（如「（北京站）」）一律去掉，城市由用户在大麦页自行筛选。
    """
    text = (artist or "").strip()
    if not text:
        # artist 为空：退回标题，去掉「- 北京站」这类后缀与书名号
        text = re.sub(r"[-—·|].*$", "", title or "")
    text = re.sub(r"[【\[（(].*?[】\]）)]", "", text)      # 去括号内容
    text = re.sub(r"\s+", " ", text).strip()
    # 「艺人 + 巡演名」以空格分隔时取第一段，避免把巡演名带进搜索词
    if " " in text:
        text = text.split(" ")[0]
    return text or (title or "").strip()


def main() -> None:
    apply = "--apply" in sys.argv

    if not DB.exists():
        print(f"找不到数据库：{DB}")
        return

    con = sqlite3.connect(DB)
    rows = con.execute(
        "SELECT id, title, artist, city, start_time, platform, ticket_url "
        "FROM concerts WHERE ticket_url IS NOT NULL AND ticket_url != ''"
    ).fetchall()

    targets = []
    for cid, title, artist, city, start_time, platform, url in rows:
        if urlparse(url).netloc in NEWS_HOSTS:
            targets.append({
                "id": cid, "title": title, "artist": artist or "",
                "city": city or "", "start_time": (start_time or "")[:10],
                "platform": platform or "", "old": url,
                "kw": KEYWORD_OVERRIDE.get(cid) or clean_keyword(artist or "", title or ""),
            })

    if not targets:
        print("没有发现指向新闻页的链接，无需修复。")
        return

    print(f"命中 {len(targets)} 条，{'开始写库' if apply else '试运行（加 --apply 才写库）'}：\n")
    for t in targets:
        new = DAMAI_SEARCH + quote(t["kw"])
        print(f"[{t['id']}] {t['title'][:34]}")
        print(f"     关键词：{t['kw']}  |  {t['city']} {t['start_time']}")
        print(f"     旧：{t['old'][:72]}")
        print(f"     新：{new}")
        t["new"] = new

    if not apply:
        print("\n以上为预览。确认无误后执行： python -m tools.fix_news_links --apply")
        return

    # 写库前先备份，文件名带时间戳，便于回滚
    backup = DB.with_name(f"concert_rec.db.bak_{datetime.now():%Y%m%d_%H%M%S}")
    shutil.copy2(DB, backup)
    print(f"\n已备份：{backup.name}")

    with con:
        con.executemany(
            "UPDATE concerts SET ticket_url = ? WHERE id = ?",
            [(t["new"], t["id"]) for t in targets],
        )
    print(f"已更新 {len(targets)} 条。")

    # 复查：确认库里不再有新闻链接
    left = con.execute("SELECT COUNT(*) FROM concerts").fetchone()[0]
    bad = sum(
        1 for (u,) in con.execute("SELECT ticket_url FROM concerts WHERE ticket_url != ''")
        if urlparse(u).netloc in NEWS_HOSTS
    )
    print(f"复查：全库 {left} 条，仍指向新闻页 {bad} 条。")
    con.close()


if __name__ == "__main__":
    main()
