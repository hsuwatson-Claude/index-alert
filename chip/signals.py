# -*- coding: utf-8 -*-
"""
判斷規則的正本。想調鬆緊，改這裡的門檻就好。
"""
from datetime import timedelta

# ── 籌碼敗象：法人賣、融資接（看兩個時間窗，任一成立就算）─────────
DAY_MARGIN_PCT = 5.0      # 單日：融資餘額比前一天增加超過 5%
WEEK_MARGIN_PCT = 10.0    # 近 5 日：融資餘額比 5 天前增加超過 10%
MIN_SELL_PCT = 3.0        # 法人賣超要占成交量 3% 以上才算數（濾掉只賣幾張的雜訊）
WEEK = 5

# ── 爆量與爆量低點 ──────────────────────────────────────
VOL_WINDOW = 10           # 近 10 個交易日最大量（含當天）
HOLD_DAYS = 3             # 連續守住幾個交易日算「換手成功」
BACK_DAYS = 3             # 跌破後幾個交易日內收盤站回低點，算「假跌破」（跌破隔天是第 1 天）
SHOW_BROKEN_DAYS = 3      # 「跌破」標籤顯示幾個交易日（跌破當天是第 1 天），之後點開才看得到

# 到某個時間為止，通常已成交「官方全日量」的幾成（中位數）。
# 2026-12-23 用這 29 檔近 62 個交易日的 5 分鐘量（Yahoo）對官方全日量算出來的。
VOL_CURVE = [("09:30", 0.21), ("10:00", 0.37), ("10:30", 0.48), ("11:00", 0.56), ("11:30", 0.64),
             ("12:00", 0.71), ("12:30", 0.77), ("13:00", 0.85), ("13:25", 0.93)]

HISTORY_DAYS = VOL_WINDOW + 20  # 多抓幾天，股票停牌過也還夠算


def ex_factor(ex, code, after, upto):
    """after 之後到 upto 為止的除權息比例。看一段日期而不是只看當天：
    颱風假順延時，官方表寫的是原定（休市）那天。"""
    f, d = 1.0, after
    while d < upto:
        d += timedelta(days=1)
        f *= ex.get((code, d), 1.0)
    return f


def build_rows(history, code, ex):
    """把每日全市場資料整理成單一股票的時間序列。沒成交的日子跳過"""
    rows = []
    for d, day in history:
        p = day["price"].get(code)
        if not p or None in p[2:7] or p[6] <= 0:
            continue
        rows.append({
            "date": d, "open": p[2], "high": p[3], "low": p[4], "close": p[5], "volume": p[6],
            "factor": ex_factor(ex, code, rows[-1]["date"], d) if rows else 1.0,
            "inst": day.get("inst", {}).get(code, [0, 0, 0, 0]),  # 官方表沒列 = 法人當天沒買賣
            "margin": day.get("margin", {}).get(code),            # 沒列 = 不能融資
        })
    for prev, r in zip(rows, rows[1:]):
        r["chg"] = (r["close"] / (prev["close"] * r["factor"]) - 1) * 100
    if rows:
        rows[0]["chg"] = None
    return rows


def chip_signal(rows):
    """最新一天的籌碼狀況。hits 是成立的敗象 [(哪個時間窗, 法人賣超占量%, 融資增加%)]，空的代表沒事"""
    r = rows[-1]
    out = {"hits": [], "inst": r["inst"], "margin": r["margin"]}
    week = rows[-WEEK:]
    out["inst_pct"] = r["inst"][3] / r["volume"] * 100
    out["inst5"] = sum(x["inst"][3] for x in week)
    out["inst5_pct"] = out["inst5"] / sum(x["volume"] for x in week) * 100
    out["m1"] = out["m5"] = out["m1_pct"] = out["m5_pct"] = None
    if not r["margin"] or not r["margin"][2]:
        return out  # 不能融資
    prev, now, _ = r["margin"]
    out["m1"] = now - prev
    out["m1_pct"] = out["m1"] / prev * 100 if prev else None
    if out["inst_pct"] <= -MIN_SELL_PCT and prev and out["m1_pct"] >= DAY_MARGIN_PCT:
        out["hits"].append(("單日", -out["inst_pct"], out["m1_pct"]))
    if len(week) == WEEK and week[0]["margin"]:
        base = week[0]["margin"][0]
        out["m5"] = now - base
        out["m5_pct"] = out["m5"] / base * 100 if base else None
        if out["inst5_pct"] <= -MIN_SELL_PCT and base and out["m5_pct"] >= WEEK_MARGIN_PCT:
            out["hits"].append((f"近{WEEK}日", -out["inst5_pct"], out["m5_pct"]))
    return out


def max_volume_day(rows, last):
    """到第 last 天為止，近 10 個交易日（含當天）量最大的是第幾天。一樣大取較早的。天數不夠回傳 None"""
    if last < VOL_WINDOW - 1:
        return None
    return max(range(last - VOL_WINDOW + 1, last + 1), key=lambda i: rows[i]["volume"])


def spike_events(rows, sure=True):
    """近 10 個交易日最大量那天，後來有沒有守住低點。每檔只看這一天，量第二大的日子不算。
    只有兩種情況會多帶出「原本的最大量日」，新的在前：
    - 它還是最大量日的時候被跌破，而且還在 BACK_DAYS 天內。跌破那天常常又爆新量，不帶出來會漏掉
    - sure=False：今天的量還是預估的，不一定成真"""
    events, last = [], len(rows) - 1
    tops = [max_volume_day(rows, last - k) for k in range(BACK_DAYS + 2)]
    top = tops[0]
    for i in dict.fromkeys(t for t in tops if t is not None):
        low, broken, broken_k, back, dipped = rows[i]["low"], None, None, None, False
        for k, r in enumerate(rows[i + 1:], i + 1):
            low *= r["factor"]  # 除權息後，低點跟著往下調
            if r["close"] < low:
                if broken is None or back:  # 假跌破後又跌破，算新的一次
                    broken, broken_k, back = r["date"], k, None
            elif broken is None:
                dipped = dipped or r["low"] < low
            elif back is None and k - broken_k <= BACK_DAYS:
                back = r["date"]
        if i != top:
            recent = broken and last - broken_k <= BACK_DAYS and i == max_volume_day(rows, broken_k - 1)
            if not recent and not (not sure and top == last and i == tops[1]):
                continue
        age = last - i
        if back:
            status = "假跌破"
        elif broken:
            status = "跌破"
        elif age == 0:
            status = "今日爆量"
        elif age >= HOLD_DAYS:
            status = "換手成功"
        else:
            status = "觀察中"
        events.append({
            "date": rows[i]["date"], "age": age, "low": low, "status": status, "broken": broken, "back": back,
            "broken_day": last - broken_k + 1 if broken else None,  # 今天是跌破後的第幾天，當天是第 1 天
            "dipped": dipped, "chg": rows[i]["chg"], "volume": rows[i]["volume"],
            "gap": (rows[last]["close"] / low - 1) * 100,
            # 今天才發生的變化，要放進提醒
            "new": broken == rows[last]["date"] or back == rows[last]["date"] or status == "今日爆量"
                   or (status == "換手成功" and age == HOLD_DAYS),
        })
    return events


def volume_fraction(hhmm):
    """現在這個時間，通常已經成交了全天的幾成"""
    if hhmm >= "13:30":
        return 1.0
    t = int(hhmm[:2]) * 60 + int(hhmm[3:5])
    pts = [(9 * 60, 0.0)] + [(int(k[:2]) * 60 + int(k[3:]), v) for k, v in VOL_CURVE] + [(13 * 60 + 30, 1.0)]
    for (t0, v0), (t1, v1) in zip(pts, pts[1:]):
        if t0 <= t <= t1:
            return v0 + (v1 - v0) * (t - t0) / (t1 - t0)
    return 0.0
