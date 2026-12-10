# -*- coding: utf-8 -*-
"""
生成「一场一图」人工核对页（docs/演出海报总览.html）。

用途：把 200 场演出的专属海报排成一张总览，方便一眼确认
「每场图都不一样」以及「图的风格与演出是否对得上」。
页面中每张卡片都标注了当前生命周期状态（预售 / 售票中 / 已结束）。
"""
import html
import os
import re
import sqlite3

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # backend/
ROOT = os.path.dirname(BASE)                                         # 项目根
POSTER_JS = os.path.join(ROOT, "frontend", "src", "concert-posters.js")
DB = os.path.join(BASE, "concert_rec.db")
OUT = os.path.join(ROOT, "docs", "演出海报总览.html")

# 演出 id -> 海报路径
src = open(POSTER_JS, encoding="utf-8").read()
pmap = dict(re.findall(r'"(\d+)":\s*"([^"]+)"', src))

con = sqlite3.connect(DB)
# sale_status 不是数据库列，而是后端的计算属性：这里按同样的规则在本地推算，
# 保证总览页展示的状态与网页端一致（已开演=已结束，未到开售时间=预售）。
rows = con.execute(
    "select id,title,category,city,date(start_time),start_time,sale_start_time "
    "from concerts order by id"
).fetchall()

from datetime import datetime


def calc_state(start_time: str, sale_start_time: str) -> str:
    fmt = ["%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"]
    now = datetime.now()

    def parse(v):
        for f in fmt:
            try:
                return datetime.strptime(str(v), f)
            except (ValueError, TypeError):
                continue
        return None

    s = parse(start_time)
    if s and s <= now:
        return "ended"
    ss = parse(sale_start_time) if sale_start_time else None
    if ss and now < ss:
        return "presale"
    return "onsale"

# 状态 -> (文案, 颜色)
STATE = {
    "presale": ("预售", "#ff2d55"),
    "onsale": ("售票中", "#1e8e5a"),
    "ended": ("已结束", "#9aa0a6"),
}

cards = []
for cid, title, cat, city, day, start_time, sale_start_time in rows:
    img = pmap.get(str(cid), "")
    txt, color = STATE.get(calc_state(start_time, sale_start_time), ("售票中", "#1e8e5a"))
    cards.append(
        f'<a class="card" href="../frontend/public{img}" target="_blank">'
        f'<div class="ph"><img loading="lazy" src="../frontend/public{img}" alt="{html.escape(title)}">'
        f'<span class="no">#{cid}</span>'
        f'<span class="st" style="background:{color}">{txt}</span></div>'
        f'<div class="meta"><b>{html.escape(title)}</b>'
        f"<span>{html.escape(cat)} · {html.escape(city or '')} · {day}</span></div></a>"
    )

CSS = """
body{margin:0;padding:28px 32px;background:#f6f7f9;color:#1f2328;
     font-family:"Microsoft YaHei",system-ui,-apple-system,sans-serif}
h1{font-size:22px;margin:0 0 6px}
.sub{color:#6b7280;font-size:13px;margin-bottom:20px;line-height:1.6}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:16px}
.card{background:#fff;border-radius:10px;overflow:hidden;text-decoration:none;color:inherit;
      box-shadow:0 1px 3px rgba(0,0,0,.08);transition:transform .15s,box-shadow .15s}
.card:hover{transform:translateY(-3px);box-shadow:0 8px 20px rgba(0,0,0,.12)}
.ph{position:relative;aspect-ratio:3/4;background:#eceef1}
.ph img{width:100%;height:100%;object-fit:cover;display:block}
.no{position:absolute;left:6px;top:6px;background:rgba(0,0,0,.55);color:#fff;
    font-size:11px;padding:2px 6px;border-radius:4px}
.st{position:absolute;right:6px;top:6px;color:#fff;font-size:11px;padding:2px 6px;border-radius:4px}
.meta{padding:8px 10px 10px}
.meta b{display:block;font-size:13px;line-height:1.35;height:36px;overflow:hidden}
.meta span{display:block;font-size:11px;color:#6b7280;margin-top:4px}
"""

doc = (
    '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
    f"<title>演出海报总览（{len(rows)} 场）</title><style>{CSS}</style></head><body>"
    f"<h1>演出配图总览 · {len(rows)} 场</h1>"
    '<div class="sub">每场演出一张专属海报，互不重复；点图可看原图。'
    "右上角标为当前生命周期状态（按系统时间实时计算，演出结束后自动下架）。</div>"
    f'<div class="grid">{"".join(cards)}</div></body></html>'
)

os.makedirs(os.path.dirname(OUT), exist_ok=True)
with open(OUT, "w", encoding="utf-8") as f:
    f.write(doc)

print(f"已生成：{OUT}")
print(f"场次 {len(rows)} 场，配图 {len(pmap)} 张，页面 {round(os.path.getsize(OUT) / 1024, 1)} KB")
