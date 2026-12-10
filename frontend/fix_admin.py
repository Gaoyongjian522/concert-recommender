# -*- coding: utf-8 -*-
"""管理后台 Admin.vue 浅色化：把深色输入框/白字/紫色图表色统一改为浅色主题。"""
import io

p = r"C:\Users\高永健\Desktop\concert-recommender\frontend\src\views\Admin.vue"
t = io.open(p, encoding="utf-8").read()

pairs = [
    # 图表颜色
    ("{ name: '点击', count: s.clicks, color: '#7b5cff' },",
     "{ name: '点击', count: s.clicks, color: '#ff2d55' },"),
    ("{ name: '购票', count: s.buys, color: '#ff2e97' },",
     "{ name: '购票', count: s.buys, color: '#ff8a00' },"),
    # 顶部 tab
    ("  background: rgba(255,255,255,0.06); border: 1px solid var(--card-border); font-weight: 600;",
     "  background: #f7f7fa; border: 1px solid var(--card-border); font-weight: 600;"),
    # 登出
    ("  background: rgba(255,255,255,0.08); border: 1px solid var(--card-border); color: #fff; font-weight: 600;",
     "  background: #fff; border: 1px solid var(--card-border); color: #444; font-weight: 600;"),
    # 同步按钮（紫青渐变 -> 红）
    ("  background: linear-gradient(135deg, #6c5ce7, #00cec9); border: none; color: #fff;\n  box-shadow: 0 4px 14px rgba(108,92,231,0.45);",
     "  background: var(--brand); border: none; color: #fff;\n  box-shadow: 0 4px 14px rgba(255,45,85,0.3);"),
    # 同步结果条
    ("  margin: 0 0 14px; padding: 10px 16px; border-radius: 12px; font-size: 14px; color: var(--text-soft);\n  background: rgba(108,92,231,0.12); border: 1px solid rgba(108,92,231,0.4);",
     "  margin: 0 0 14px; padding: 10px 16px; border-radius: 12px; font-size: 14px; color: #444;\n  background: var(--brand-soft); border: 1px solid #ffd0da;"),
    (".sync-report b { color: #fff; }", ".sync-report b { color: var(--text); }"),
    # 输入框
    ("  background: #160a2e; color: #fff; font-size: 14px; outline: none;",
     "  background: #f7f7fa; color: var(--text); font-size: 14px; outline: none;"),
    # 通用按钮
    ("  border: 1px solid var(--card-border); background: rgba(255,255,255,0.08); color: #fff;\n  padding: 9px 18px;",
     "  border: 1px solid var(--card-border); background: #fff; color: #444;\n  padding: 9px 18px;"),
    # 分页
    (".pager button { padding: 6px 14px; border-radius: 8px; border: 1px solid var(--card-border); background: rgba(255,255,255,0.06); color: #fff; cursor: pointer; }",
     ".pager button { padding: 6px 14px; border-radius: 8px; border: 1px solid var(--card-border); background: #fff; color: #444; cursor: pointer; }"),
    # 弹窗文本
    (".line { color: #e7ddff; font-size: 13px; margin: 4px 0; }",
     ".line { color: #444; font-size: 13px; margin: 4px 0; }"),
    (".sub-h { margin: 14px 0 6px; color: #fff; font-size: 14px; }",
     ".sub-h { margin: 14px 0 6px; color: var(--text); font-size: 14px; }"),
    (".list li { padding: 5px 0; border-bottom: 1px dashed var(--card-border); color: #e7ddff; }",
     ".list li { padding: 5px 0; border-bottom: 1px dashed var(--card-border); color: #444; }"),
    (".score { color: #ffd166; font-weight: 700; }", ".score { color: #b26a00; font-weight: 700; }"),
    # 行为标签
    (".tag.click { background: rgba(123,92,255,0.25); color: #c9bcff; }",
     ".tag.click { background: #fff0f3; color: #c2185b; }"),
    (".tag.favorite { background: rgba(38,198,162,0.25); color: #8ff0d8; }",
     ".tag.favorite { background: #e8f7f1; color: #1e8e5a; }"),
    (".tag.buy { background: rgba(255,46,151,0.25); color: #ff9ccb; }",
     ".tag.buy { background: #fff0f3; color: #c2185b; }"),
    # 引擎状态
    (".engine-state { color: #e7ddff; font-size: 14px; }", ".engine-state { color: #444; font-size: 14px; }"),
    (".engine-state b.ok { color: #26c6a2; }", ".engine-state b.ok { color: #1e8e5a; }"),
    (".engine-state b.no { color: #ff7aa8; }", ".engine-state b.no { color: var(--brand); }"),
    # 推荐归因
    (".rec-reason { color: #cfc3f0; font-size: 12px; margin: 3px 0; }",
     ".rec-reason { color: #6b6b78; font-size: 12px; margin: 3px 0; }"),
    (".rec-attr .cf { background: #7b5cff; }", ".rec-attr .cf { background: #ff2d55; }"),
    (".rec-attr .ct { background: #26c6a2; }", ".rec-attr .ct { background: #ff8a00; }"),
    # 卡片底板
    (".card { background: rgba(255,255,255,0.04); border: 1px solid var(--card-border); border-radius: 12px; padding: 14px 16px; }",
     ".card { background: #fff; border: 1px solid var(--card-border); border-radius: 12px; padding: 14px 16px; }"),
    (".chart-card { background: rgba(255,255,255,0.04); border: 1px solid var(--card-border); border-radius: 12px; padding: 14px 16px; }",
     ".chart-card { background: #fff; border: 1px solid var(--card-border); border-radius: 12px; padding: 14px 16px; }"),
    (".hbar .lbl { width: 84px; color: #e7ddff; flex: 0 0 84px; text-align: right; }",
     ".hbar .lbl { width: 84px; color: #444; flex: 0 0 84px; text-align: right; }"),
    (".hbar .track { flex: 1; background: rgba(255,255,255,0.08); border-radius: 6px; height: 14px; overflow: hidden; }",
     ".hbar .track { flex: 1; background: #f0f0f3; border-radius: 6px; height: 14px; overflow: hidden; }"),
    (".hbar .fill.alt { background: linear-gradient(90deg, var(--neon-cyan), #5aa9e6); }",
     ".hbar .fill.alt { background: linear-gradient(90deg, #ff8a00, #ffb340); }"),
]

miss = 0
for old, new in pairs:
    if old not in t:
        print("[MISS]", old[:60].replace("\n", "\\n"))
        miss += 1
        continue
    t = t.replace(old, new)

io.open(p, "w", encoding="utf-8").write(t)
print("Admin.vue 替换完成，未命中 %d 处" % miss)
