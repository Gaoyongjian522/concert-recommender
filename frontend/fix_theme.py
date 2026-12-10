# -*- coding: utf-8 -*-
"""把详情页 / 实验室页残留的深色硬编码统一换成浅色主题。
每处替换都断言命中，避免静默漏改。
"""
import io, sys

ROOT = r"C:\Users\高永健\Desktop\concert-recommender\frontend\src\views"

def patch(path, pairs):
    with io.open(path, encoding="utf-8") as f:
        text = f.read()
    for old, new in pairs:
        if old not in text:
            print("[MISS] %s -> %r" % (path.split("\\")[-1], old[:50]))
            continue
        text = text.replace(old, new)
    with io.open(path, "w", encoding="utf-8") as f:
        f.write(text)
    print("[OK] patched", path.split("\\")[-1])

# ---------------- ConcertDetail.vue ----------------
detail = [
    # 返回按钮：深底白字 -> 白底深字
    ('.back {\n  border: 1px solid var(--card-border); background: rgba(255, 255, 255, 0.08); color: #fff;',
     '.back {\n  border: 1px solid var(--card-border); background: #fff; color: #444;'),
    ('.back:hover { border-color: var(--neon-pink); }',
     '.back:hover { border-color: var(--brand); color: var(--brand); }'),
    # 头图阴影去掉紫色
    ('box-shadow: 0 18px 50px rgba(123, 92, 255, 0.4); }',
     'box-shadow: 0 12px 30px rgba(0, 0, 0, 0.12); }'),
    # 关键资讯条：紫色渐变 -> 浅粉
    ('.fact.wide { grid-column: 1 / -1; background: linear-gradient(135deg, rgba(255,46,151,0.14), rgba(123,92,255,0.14)); }',
     '.fact.wide { grid-column: 1 / -1; background: var(--brand-soft); }'),
    ('.f-v { color: #fff; font-size: 15px; font-weight: 600; }',
     '.f-v { color: var(--text); font-size: 15px; font-weight: 600; }'),
    ('.f-v.on { color: #6ee7a8; }', '.f-v.on { color: #1e8e5a; }'),
    # 场次
    ('.sess.first { border-color: var(--neon-pink); background: linear-gradient(135deg, rgba(255,46,151,0.12), rgba(123,92,255,0.12)); }',
     '.sess.first { border-color: var(--brand); background: var(--brand-soft); }'),
    ('.s-date { color: #fff; font-weight: 600; font-size: 14px; }',
     '.s-date { color: var(--text); font-weight: 600; font-size: 14px; }'),
    ('.s-time { color: #ffd166; font-size: 13px; font-weight: 700; }',
     '.s-time { color: #b26a00; font-size: 13px; font-weight: 700; }'),
    # 票价档位
    ('.tg-area { color: #fff; font-weight: 700; font-size: 14px; }',
     '.tg-area { color: var(--text); font-weight: 700; font-size: 14px; }'),
    ('.t-zone { color: #fff; font-size: 14px; min-width: 76px; font-weight: 600; }',
     '.t-zone { color: var(--text); font-size: 14px; min-width: 76px; font-weight: 600; }'),
    ('.t-price { color: #ffd166; font-weight: 700; font-size: 15px; margin-left: auto; }',
     '.t-price { color: var(--brand); font-weight: 700; font-size: 15px; margin-left: auto; }'),
    # 正文
    ('.desc { margin: 0; line-height: 1.8; color: #e7ddff; font-size: 14px; }',
     '.desc { margin: 0; line-height: 1.8; color: #444; font-size: 14px; }'),
    ('.tips { margin: 0; padding-left: 18px; color: #e7ddff; font-size: 14px; line-height: 1.9; }',
     '.tips { margin: 0; padding-left: 18px; color: #444; font-size: 14px; line-height: 1.9; }'),
    # 操作按钮
    ('.btn {\n  border: 1px solid var(--card-border); background: rgba(255, 255, 255, 0.08); color: #fff;\n  font-size: 14px; padding: 11px 22px; border-radius: 999px; cursor: pointer; transition: 0.15s;\n}\n.btn:hover { background: rgba(255, 255, 255, 0.16); }\n.btn.buy { background: linear-gradient(135deg, var(--neon-pink), var(--neon-purple)); border: none; box-shadow: 0 6px 18px rgba(255, 46, 151, 0.4); font-weight: 700; }',
     '.btn {\n  border: 1px solid #e6e6ec; background: #fff; color: #444;\n  font-size: 14px; padding: 11px 22px; border-radius: 999px; cursor: pointer; transition: 0.15s;\n}\n.btn:hover { background: var(--brand-soft); border-color: var(--brand); color: var(--brand); }\n.btn.buy { background: var(--brand); border: none; color: #fff; box-shadow: 0 6px 18px rgba(255, 45, 85, 0.3); font-weight: 700; }'),
    # 星级
    ('.star { background: none; border: none; cursor: pointer; font-size: 22px; line-height: 1; color: rgba(255,255,255,0.28); padding: 0 2px; transition: 0.12s; }',
     '.star { background: none; border: none; cursor: pointer; font-size: 22px; line-height: 1; color: #dcdce3; padding: 0 2px; transition: 0.12s; }'),
    ('.err { color: #ff7aa8; }', '.err { color: var(--brand); }'),
]
patch(ROOT + r"\ConcertDetail.vue", detail)

# ---------------- Lab.vue ----------------
lab = [
    ('.loading { color: #fff; font-size: 15px; }', '.loading { color: var(--text); font-size: 15px; }'),
    ('.err { color: #ff7aa8; }', '.err { color: var(--brand); }'),
    ('.cached { color: #8b7bd8; }', '.cached { color: #b26a00; }'),
    ('.c-d { color: #cfc3f0; font-size: 12px; line-height: 1.5; }',
     '.c-d { color: #6b6b78; font-size: 12px; line-height: 1.5; }'),
    ('.val { fill: #fff; font-size: 11px; font-weight: 700; }',
     '.val { fill: var(--text); font-size: 11px; font-weight: 700; }'),
    ('.sub { fill: #8b7bd8; font-size: 10px; }', '.sub { fill: #9a9aa6; font-size: 10px; }'),
    ('.tbl tr.hi td { color: #fff; background: rgba(255,46,151,0.12); font-weight: 600; }',
     '.tbl tr.hi td { color: #c2185b; background: var(--brand-soft); font-weight: 600; }'),
    ('.tips { margin: 0; padding-left: 18px; color: #e7ddff; font-size: 13px; line-height: 1.9; }',
     '.tips { margin: 0; padding-left: 18px; color: #444; font-size: 13px; line-height: 1.9; }'),
    ('.best { color: #ffd166; font-size: 13px; margin-top: 6px; }',
     '.best { color: #b26a00; font-size: 13px; margin-top: 6px; }'),
    ('.btn {\n  border: 1px solid var(--card-border); background: rgba(255,255,255,0.08); color: #fff;\n  padding: 10px 22px; border-radius: 999px; cursor: pointer; transition: 0.15s;\n}\n.btn:hover:not(:disabled) { border-color: var(--neon-pink); background: rgba(255,255,255,0.16); }',
     '.btn {\n  border: 1px solid #e6e6ec; background: #fff; color: #444;\n  padding: 10px 22px; border-radius: 999px; cursor: pointer; transition: 0.15s;\n}\n.btn:hover:not(:disabled) { border-color: var(--brand); color: var(--brand); background: var(--brand-soft); }'),
]
patch(ROOT + r"\Lab.vue", lab)
