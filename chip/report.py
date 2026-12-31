# -*- coding: utf-8 -*-
"""通知文字與 HTML 報告的排版。判斷邏輯都在 signals.py，這裡只負責顯示。
報告以手機閱讀為主：單欄，由上而下 = 重點數字 → 提醒 → 全部股票（點一下展開）→ 說明。不用 JavaScript，手機預覽才打得開。"""
from collections import namedtuple
from html import escape

import signals as sg

# 一類提醒。details 是逐檔一行；沒有 details 就只列名字。short 是最上面摘要用的短名，空的不進摘要
Section = namedtuple("Section", "head names details short", defaults=([], [], ""))


def arrow(pct):
    return f"{'▲' if pct > 0 else '▼' if pct < 0 else ''}{abs(pct):.1f}%"


def price_text(it):
    return f"{it['name']} {it['last']['close']:g} {arrow(it['last']['chg'])}"


def date_text(d):
    return f"{d:%m/%d}（{'一二三四五六日'[d.weekday()]}）"


# ── 通知文字 ─────────────────────────────────────────────

def chip_section(bad):
    if not bad:
        return Section("🟢 沒有股票法人賣、融資大增")
    details = []
    for it in bad:
        details.append(price_text(it))
        details += [f"　{label} 法人賣 {sell:.0f}% 量｜融資 +{margin:.1f}%" for label, sell, margin in it["chip"]["hits"]]
    return Section("🔴 法人賣、融資增", [it["name"] for it in bad], details, "敗象")


def pick_events(items, noon):
    """爆量低點的提醒：{類別: [(it, event)]}"""
    groups = {"broken": [], "spike": [], "held": [], "watch": []}
    for it in items.values():
        for e in it["events"]:
            kind = ("spike" if e["status"] == "今日爆量" else
                    "broken" if e["status"] == "跌破" and e["new"] else
                    "held" if e["status"] == "換手成功" and e["new"] else
                    "watch" if e["status"] == "觀察中" else None)
            if kind:
                groups[kind].append((it, e))
    return groups


def event_sections(items, noon):
    """回傳 (跌破, 盤後的爆量, 守住與觀察)，每個都是 [Section]"""
    g = pick_events(items, noon)
    names = lambda kind: [it["name"] for it, _ in g[kind]]
    broken = [Section("🔻 跌破爆量低點", names("broken"),
                      [f"{price_text(it)}｜低點 {e['low']:.5g}" for it, e in g["broken"]], "跌破")] if g["broken"] else []
    spike = [Section("🔥 近10日最大量", names("spike"),
                     [f"{price_text(it)}｜低點 {e['low']:.5g}" for it, e in g["spike"]], "爆量")] if g["spike"] else []
    rest = []
    if g["held"]:
        rest.append(Section(f"✅ 今天收盤守住就換手成功" if noon else f"✅ 換手成功（守滿 {sg.HOLD_DAYS} 天）", names("held")))
    listed = set(names("broken") + names("spike") + names("held"))
    watch = [n for n in names("watch") if n not in listed]  # 上面講過的不重複
    if watch:
        rest.append(Section("👀 其他觀察中，目前守住", watch))
    return broken, spike, rest


def summary(sections):
    return "、".join(f"{s.short} {len(s.names)} 檔" for s in sections if s.short)


def to_text(title, sections):
    """Telegram 和畫面用的完整文字"""
    out = [title]
    if summary(sections):
        out.append(summary(sections))
    for s in sections:
        out += ["", f"【{s.head}】" + (f"{len(s.names)} 檔" if s.names else "")]
        out += s.details or (["、".join(s.names)] if s.names else [])
    return "\n".join(out)


def to_short(sections):
    """Windows 通知用，一類一行。通知只顯示得下 4 行，所以警告排最前面"""
    ordered = sorted(sections, key=lambda s: not s.head.startswith("⚠"))
    return [f"{s.head}：{'、'.join(s.names)}" if s.names else s.head for s in ordered]


# ── HTML ───────────────────────────────────────────────

CSS = """
:root{--bg:#eef1f5;--surface:#fff;--ink:#17212d;--muted:#5d6b7c;--line:#d9dfe7;--accent:#2c4a78;--accent-soft:#e4ebf6;
--up:#c62f2b;--up-soft:#fbe9e8;--down:#10805a;--down-soft:#e3f4ed;--warn:#9a5b00;--warn-soft:#fdf1dc;--fake:#7437b5;--fake-soft:#f0e6fb}
@media(prefers-color-scheme:dark){:root{--bg:#0e131a;--surface:#18202b;--ink:#e5eaf1;--muted:#93a1b3;--line:#2a3443;--accent:#8fb0e3;
--accent-soft:#1e2c42;--up:#ff6e66;--up-soft:#3a1d1d;--down:#3cc58e;--down-soft:#13302a;--warn:#f2b14c;--warn-soft:#3a2c14;--fake:#c9a2ff;--fake-soft:#2f2147;color-scheme:dark}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 "Noto Sans TC","PingFang TC","Microsoft JhengHei",system-ui,sans-serif;
font-variant-numeric:tabular-nums;-webkit-text-size-adjust:100%}
main{max-width:600px;margin:0 auto;padding:20px 14px 48px}
h1{margin:0;font-size:23px;color:var(--accent)}.date{margin:2px 0 0;color:var(--muted);font-size:14px}
h2{margin:28px 0 8px;font-size:17px}h2 .n{color:var(--muted);font-weight:500;font-size:15px;margin-left:6px}h3{margin:18px 0 6px;font-size:15px;color:var(--muted)}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(90px,1fr));gap:8px;margin-top:16px}
.tile{background:var(--surface);border:1px solid var(--line);border-radius:10px;padding:8px 12px}
.tile b{display:block;font-size:26px;line-height:1.2}.tile span{font-size:14px;color:var(--muted)}
.list{background:var(--surface);border:1px solid var(--line);border-radius:10px;overflow:hidden}
.item,summary{padding:10px 14px}.list>*+*{border-top:1px solid var(--line)}
.top{display:flex;justify-content:space-between;align-items:baseline;gap:10px}
.name{font-weight:700}.code{color:var(--muted);font-size:13px;font-weight:400;margin-left:6px}
.price{white-space:nowrap;font-weight:600}.why{color:var(--muted);font-size:14px;margin-top:2px}.why b{color:var(--ink);font-weight:600}
.up{color:var(--up)}.down{color:var(--down)}
.tags{display:flex;flex-wrap:wrap;gap:5px;margin-top:4px}.tags:empty{display:none}
.tag{font-size:13px;font-weight:700;border-radius:5px;padding:0 7px;white-space:nowrap}
.t-chip{background:var(--warn-soft);color:var(--warn)}.t-broken{background:var(--down-soft);color:var(--down)}
.t-held{background:var(--up-soft);color:var(--up)}.t-spike{background:var(--accent-soft);color:var(--accent)}.t-fake{background:var(--fake-soft);color:var(--fake)}.t-flat{background:var(--bg);color:var(--muted)}
summary{cursor:pointer;list-style:none}summary::-webkit-details-marker{display:none}
summary .name::before{content:"";display:inline-block;width:7px;height:7px;border:solid var(--muted);border-width:0 2px 2px 0;transform:rotate(-45deg);margin:0 9px 2px 0}
details[open] summary .name::before{transform:rotate(45deg);margin-bottom:4px}
.more{padding:0 14px 12px}table{border-collapse:collapse;width:100%;font-size:14px}
th,td{padding:4px 0 4px 8px;text-align:right;border-bottom:1px solid var(--line)}th{color:var(--muted);font-weight:500}
th:first-child,td:first-child{text-align:left;padding-left:0}tr:last-child td{border-bottom:0}
.ev{font-size:14px;margin-top:8px}.ev div{color:var(--muted)}.nw{display:inline-block}
.warnbox{background:var(--warn-soft);color:var(--warn);border-radius:10px;padding:10px 14px;margin-top:12px;font-size:15px}
.empty{padding:12px 14px;color:var(--muted)}
.notes{font-size:14px;color:var(--muted);padding-left:20px}.notes b{color:var(--ink)}.notes li{margin:5px 0}
"""


def signed(v, fmt, suffix=""):
    if v is None:
        return "－"
    cls = "up" if v > 0 else "down" if v < 0 else ""
    return f'<span class="{cls}">{format(v, fmt)}{suffix}</span>'


def lots(shares):
    return signed(shares / 1000, "+,.0f")


def tag(text, style):
    return f'<span class="tag t-{style}">{escape(text)}</span>'


def top_line(it):
    chg = it["last"]["chg"]
    return (f'<div class="top"><span class="name">{escape(it["name"])}<span class="code">{it["code"]}</span></span>'
            f'<span class="price">{it["last"]["close"]:g} <span class="{"up" if chg > 0 else "down" if chg < 0 else ""}">'
            f'{arrow(chg)}</span></span></div>')


def alert_list(title, entries, empty=None):
    """entries: [(it, 說明 html)]"""
    if not entries and not empty:
        return ""
    body = "".join(f'<div class="item">{top_line(it)}<div class="why">{why}</div></div>' for it, why in entries)
    return (f'<h2>{title}<span class="n">{len(entries)} 檔</span></h2><div class="list">'
            f'{body or f"""<div class="empty">{empty}</div>"""}</div>')


def event_state(e, noon):
    """一次爆量的 (標籤, 樣式, 說明)"""
    if e["back"]:
        if noon and e["new"]:  # 還沒收盤，不能先說站回
            return "假跌破？等收盤確認", "fake", f"{e['broken']:%m/%d} 跌破，今天收盤站回低點才算"
        return "假跌破", "fake", f"{e['broken']:%m/%d} 跌破，{e['back']:%m/%d} 收盤站回低點"
    if e["broken"]:
        if e["new"]:
            return "跌破", "broken", "目前跌破，收盤前可能變" if noon else "當天收盤跌破"
        if e["broken_day"] <= sg.SHOW_BROKEN_DAYS:
            return "跌破", "broken", f"{e['broken']:%m/%d} 跌破，第 {e['broken_day']} 天還沒站回"
        return "已跌破", "flat", f"{e['broken']:%m/%d} 跌破" + ("，現在站回低點之上" if e["gap"] >= 0 else "")
    if e["age"] == 0:
        return "爆量", "spike", "張數是預估全日量" if noon else "之後看能不能守住低點"
    dipped = "，盤中曾跌破但收回" if e["dipped"] else ""
    if e["status"] == "換手成功":
        if noon and e["new"]:  # 第 3 天還沒收盤，不能先說成功
            return "等收盤確認", "flat", f"今天收盤守住就滿 {e['age']} 天{dipped}"
        return "換手成功", "held", f"已守住 {e['age']} 天{dipped}"
    return "觀察中", "flat", f"第 {e['age']} 天{'，目前' if noon else ''}守住{dipped}"


def low_text(e):
    return f'{e["date"]:%m/%d} 低點 <b>{e["low"]:.5g}</b>，離低點 {signed(e["gap"], "+.1f", "%")}'


def events_html(it, noon):
    out = []
    for e in it["events"]:
        label, style, note = event_state(e, noon)
        out.append(f'<div class="ev">{tag(label, style)} {low_text(e)}'
                   f'<div>{note} <span class="nw">｜爆量日 {arrow(e["chg"])}、{e["volume"] / 1000:,.0f} 張</span></div></div>')
    return "".join(out) or f'<div class="ev"><div>交易未滿 {sg.VOL_WINDOW} 天，無法判斷</div></div>'


def all_stocks(groups, items, tags, detail):
    out = ["<h2>全部股票<span class='n'>點一下看細節</span></h2>"]
    for g, codes in groups:
        rows = "".join(f'<details><summary>{top_line(items[c])}<div class="tags">{tags(items[c])}</div></summary>'
                       f'<div class="more">{detail(items[c])}</div></details>' for c in codes if c in items)
        if rows:
            out.append(f'<h3>{escape(g)}</h3><div class="list">{rows}</div>')
    return "".join(out)


def event_tags(it, noon):
    seen = []
    for e in it["events"]:
        label, style, _ = event_state(e, noon)
        if label != "已跌破" and (label, style) not in seen:
            seen.append((label, style))
    return "".join(tag(*x) for x in seen)


def page(title, date, source, sections, body, notes):
    tiles = "".join(f'<div class="tile"><b>{len(s.names)}</b><span>{s.short}</span></div>' for s in sections if s.short)
    warn = "".join(f'<div class="warnbox">{escape(s.head + ("：" + "、".join(s.names) if s.names else ""))}</div>'
                   for s in sections if s.head.startswith("⚠"))
    lis = "".join(f"<li>{n}</li>" for n in notes)
    return (f'<!DOCTYPE html><html lang="zh-Hant"><head><meta charset="utf-8"><meta name="viewport" '
            f'content="width=device-width,initial-scale=1"><meta name="robots" content="noindex"><title>{escape(title)} {escape(date)}</title><style>{CSS}</style></head>'
            f'<body><main><h1>{escape(title)}</h1><p class="date">{escape(date)}｜{escape(source)}</p>'
            f'{f"""<div class="tiles">{tiles}</div>""" if tiles else ""}{warn}{body}'
            f'<h2>怎麼看</h2><ul class="notes">{lis}</ul></main></body></html>')


EVENT_NOTES = [
    f"<b>爆量日</b>：近 {sg.VOL_WINDOW} 個交易日（含當天）成交量最大的那一天，每檔只有一天。之後出現更大的量，就換成新的那天。",
    "<b>爆量低點</b>：爆量日的最低價。如果跌破原本爆量日的低點時又爆出更大的量，兩個都會列。",
    f"<b>跌破</b>：收盤低於爆量低點。盤中用現價判斷，收盤前還可能變。標籤顯示 {sg.SHOW_BROKEN_DAYS} 個交易日，之後點開才看得到。",
    f"<b>假跌破</b>：跌破後 {sg.BACK_DAYS} 個交易日內，收盤又站回低點。之後再跌破，會改回「跌破」。",
    f"<b>換手成功</b>：爆量後連續 {sg.HOLD_DAYS} 個交易日收盤都守住。之後再跌破，會改成「跌破」。",
    "除權息後，低點會照官方開盤基準價往下調，不會把除息當成跌破。",
    "紅色是漲或買超，綠色是跌或賣超。這是規則篩選，不是買賣建議。",
]


def broken_and_held(items, noon):
    """報告裡「跌破」和「換手成功」兩段"""
    g = pick_events(items, noon)
    broken = alert_list("跌破爆量低點", [(it, low_text(e)) for it, e in g["broken"]])
    held = alert_list("今天收盤守住就換手成功" if noon else "換手成功", [(it, low_text(e)) for it, e in g["held"]])
    return broken, held


def evening_html(d, groups, items, sections):
    def tags(it):
        s = it["chip"]
        return ((tag("敗象", "chip") if s["hits"] else tag("不能融資", "flat") if s["m1"] is None else "") + event_tags(it, False))

    def detail(it):
        s = it["chip"]
        five = lambda i: sum(r["inst"][i] for r in it["rows"][-sg.WEEK:])
        rows = "".join(f"<tr><td>{n}</td><td>{lots(s['inst'][i])}</td><td>{lots(five(i))}</td></tr>"
                       for i, n in enumerate(("外資", "投信", "自營商", "三大法人")))
        rows += (f'<tr><td>法人占成交量</td><td>{signed(s["inst_pct"], "+.1f", "%")}</td><td>{signed(s["inst5_pct"], "+.1f", "%")}</td></tr>'
                 f'<tr><td>融資增減</td><td>{signed(s["m1"], "+,.0f")}</td><td>{signed(s["m5"], "+,.0f")}</td></tr>'
                 f'<tr><td>融資增減 %</td><td>{signed(s["m1_pct"], "+.1f", "%")}</td><td>{signed(s["m5_pct"], "+.1f", "%")}</td></tr>')
        balance = f'<div class="ev"><div>融資餘額 {s["margin"][1]:,.0f} 張</div></div>' if s["margin"] else ""
        return (f'<table><tr><th>單位：張</th><th>當天</th><th>近 {sg.WEEK} 日</th></tr>{rows}</table>{balance}{events_html(it, False)}')

    bad = [(it, "<br>".join(f"{label}：法人賣超占量 <b>{sell:.0f}%</b>，融資增 <b>{margin:.1f}%</b>" for label, sell, margin in it["chip"]["hits"]))
           for it in items.values() if it["chip"]["hits"]]
    broken, held = broken_and_held(items, False)
    spikes = alert_list("近10日最大量", [(it, f'爆量低點 <b>{e["low"]:.5g}</b>，成交 {e["volume"] / 1000:,.0f} 張')
                                    for it, e in pick_events(items, False)["spike"]])
    body = (alert_list("法人賣、融資增", bad, "當天沒有股票符合條件") + broken + spikes + held
            + all_stocks(groups, items, tags, detail))
    notes = [f"<b>敗象</b>：法人賣超占成交量 {sg.MIN_SELL_PCT:g}% 以上，而且融資單日增加 {sg.DAY_MARGIN_PCT:g}% 以上；"
             f"或近 {sg.WEEK} 日合計賣超占量 {sg.MIN_SELL_PCT:g}% 以上，而且融資增加 {sg.WEEK_MARGIN_PCT:g}% 以上。",
             "<b>法人</b>：外資＋投信＋自營商的合計，和官方「三大法人買賣超」相同。",
             "融資餘額隔天還可能小幅修正，這是券商調帳造成的。"] + EVENT_NOTES
    return page("籌碼日報", f"{d.year}/{date_text(d)}", "證交所、櫃買中心", sections, body, notes)


def noon_html(d, hhmm, frac, groups, items, sections):
    def tags(it):
        vol = {"已確定": tag("已是最大量", "spike"), "預估": tag("預估最大量", "spike")}.get(it["vol"], "")
        return vol + event_tags({"events": [e for e in it["events"] if e["age"]]}, True)

    def vol_why(it):
        return (f'今日低點 <b>{it["last"]["low"]:g}</b>｜量是前 9 日最高的 <b>{it["vol_now"] / it["prev9"] * 100:.0f}%</b>')

    def detail(it):
        cells = [("今日低點", f'{it["last"]["low"]:g}'), ("目前成交", f'{it["vol_now"] / 1000:,.0f} 張'),
                 ("預估全日", f'{it["est"] / 1000:,.0f} 張'), ("前 9 日最大量", f'{it["prev9"] / 1000:,.0f} 張')]
        return ("<table>" + "".join(f"<tr><td>{k}</td><td>{v}</td></tr>" for k, v in cells) + "</table>" + events_html(it, True))

    broken, held = broken_and_held(items, True)
    vol = lambda label: [(it, vol_why(it)) for it in items.values() if it["vol"] == label]
    body = (broken + alert_list("已經是近10日最大量", vol("已確定"), "目前沒有") + alert_list("預估收盤會是最大量", vol("預估"))
            + held + all_stocks(groups, items, tags, detail))
    notes = ["<b>已經是最大量</b>：到目前為止的量，已經超過前 9 個交易日每一天的全日量。",
             f"<b>預估最大量</b>：這個時間通常已成交全天的 {frac * 100:.0f}%，用這個比例推估，不一定準。"] + EVENT_NOTES
    return page("盤中爆量", f"{d.year}/{date_text(d)} {hhmm}", "證交所即時報價", sections, body, notes)
