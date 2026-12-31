# -*- coding: utf-8 -*-
"""
股票籌碼追蹤

    python tracker.py evening          盤後：法人/融資敗象 + 爆量低點追蹤（最近一個資料齊全的交易日）
    python tracker.py noon             盤中：近 10 日最大量 + 有沒有跌破爆大量低點
    python tracker.py check            檢查追蹤清單有沒有打錯字

    --wait     盤後用：等到法人、融資都公布才出報告（排程用）
    --notify   發通知（Windows 通知；有設定 Telegram 就一起發）

判斷門檻在 signals.py，追蹤清單在 追蹤清單.txt。
"""
import argparse
import os
import re
import subprocess
import sys
import time
import traceback
import winreg
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

import market_data as md
import publish
import report
import signals as sg
from report import Section

ROOT = Path(__file__).parent
WATCHLIST = ROOT / "追蹤清單.txt"
REPORTS = ROOT / "報告"
POLL_MINUTES = 5
GIVE_UP = "23:50"


def log(msg):
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
    with open(ROOT / "log.txt", "a", encoding="utf-8") as f:
        f.write(line + "\n")
    if sys.stdout:  # pythonw 沒有 stdout
        print(line, flush=True)


# ── 追蹤清單 ─────────────────────────────────────────────

def load_watchlist(price):
    """回傳 ([(類股, [代號])], [看不懂的名稱])。price 是某一天的全市場行情，用來把名稱換成代號"""
    by_name = {}
    for code, p in price.items():
        by_name[p[0]] = code
        by_name.setdefault(re.sub(r"(-KY.*|\*)$", "", p[0]), code)  # 「萊德光電-KY」也認得「萊德光電」
    groups, unknown = [], []
    for line in WATCHLIST.read_text("utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = re.split(r"[:：]", line, maxsplit=1)
        if len(parts) != 2:
            unknown.append(line)
            continue
        codes = []
        for name in filter(None, re.split(r"[、,，\s]+", parts[1])):
            code = name if name in price else by_name.get(name)
            if not code:
                unknown.append(name)
            elif code not in codes:
                codes.append(code)
        groups.append((parts[0].strip(), codes))
    return groups, unknown


# ── 通知 ───────────────────────────────────────────────

def send_toast(title, body, link):
    """Windows 通知，點下去會打開報告。不用裝套件，直接叫 PowerShell"""
    esc = lambda s: s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    xml = (f'<toast activationType="protocol" launch="{esc(link)}" duration="long"><visual>'
           f'<binding template="ToastGeneric"><text>{esc(title)}</text><text>{esc(body)}</text></binding></visual></toast>')
    ps = ("[Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime]|Out-Null;"
          "[Windows.Data.Xml.Dom.XmlDocument,Windows.Data.Xml.Dom,ContentType=WindowsRuntime]|Out-Null;"
          "$x=New-Object Windows.Data.Xml.Dom.XmlDocument;$x.LoadXml($env:TOAST_XML);"
          "$id='{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe';"
          "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($id).Show("
          "(New-Object Windows.UI.Notifications.ToastNotification $x))")
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], env={**os.environ, "TOAST_XML": xml},
                       capture_output=True, text=True, errors="replace", timeout=60,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    if r.returncode or r.stderr.strip():
        raise RuntimeError(r.stderr.strip()[:300])


def user_env(name):
    """直接讀登錄檔裡的使用者環境變數，剛設定完不用重新登入就讀得到"""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            return winreg.QueryValueEx(k, name)[0]
    except FileNotFoundError:
        return None


def send_telegram(text, attachment=None):
    """先傳文字；有附件就再傳在下面"""
    token, chat = user_env("TELEGRAM_BOT_TOKEN"), user_env("TELEGRAM_CHAT_ID")
    if not token or not chat:
        return False

    def call(method, **kw):
        r = requests.post(f"https://api.telegram.org/bot{token}/{method}", timeout=60, **kw)
        if not r.ok:  # 不用 raise_for_status：它的錯誤訊息含網址，會把 token 寫進 log
            raise RuntimeError(f"Telegram {method} 回應 {r.status_code}")

    call("sendMessage", json={"chat_id": chat, "text": text})
    if attachment:
        call("sendDocument", data={"chat_id": chat},
             files={"document": (attachment.name, attachment.read_bytes(), "text/html")})
    return True


def report_link(path):
    """報告的公開網址；沒開啟發布或發布失敗就回傳 None，改用附檔"""
    try:
        # 網址用英文檔名，貼到 LINE 才不會變成一長串亂碼
        return publish.publish(path, path.name.replace("_盤後", "_evening").replace("_盤中", "_noon"))
    except Exception as e:
        log(f"網頁發布失敗，改用附檔：{type(e).__name__} {str(e)[:200]}")
        return None


def notify(title, sections, path):
    """兩個管道各自獨立，一個失敗不影響另一個"""
    def telegram():
        is_report = path.suffix == ".html"
        url = report_link(path) if is_report else None
        return send_telegram(report.to_text(title, sections)[:3800] + (f"\n\n完整報告：{url}" if url else ""),
                             path if is_report and not url else None)

    # Windows 通知先發，不用等網頁上線
    for name, send in (("Windows 通知", lambda: send_toast(title, "\n".join(report.to_short(sections)[:4]), path.as_uri())),
                       ("Telegram", telegram)):
        try:
            log(f"{name}：{'略過（沒設定）' if send() is False else '已發送'}")
        except Exception as e:
            log(f"{name}：失敗 {type(e).__name__} {str(e)[:200] if not isinstance(e, requests.RequestException) else ''}")


# ── 盤後 ───────────────────────────────────────────────

def wait_for_chips(d):
    """每 5 分鐘看一次，直到法人和融資都公布。log 會留下實際公布時間"""
    seen, late = set(), 0
    while True:
        try:
            day = md.load_day(d)
            for part in [p for p in md.PARTS if p in day and p not in seen]:
                seen.add(part)
                log(f"{d} {part} 已公布")
            if len(seen) == len(md.PARTS):
                return True
            now = datetime.now()
            if day.get("closed") or ("price" not in day and now.date() == d and f"{now:%H:%M}" >= "21:00"
                                     and md.fetch_realtime([("2330", "tse")])["2330"]["date"] != d):
                log(f"{d} 沒有開盤，結束")
                return False
        except Exception as e:  # 這裡什麼錯都不能讓它停，下一輪再試
            log(f"抓資料失敗，稍後再試：{type(e).__name__} {str(e)[:100]}")
        now = datetime.now()
        if now.date() != d or f"{now:%H:%M}" >= GIVE_UP:
            late += 1  # 電腦睡到隔天才醒，網路可能還沒接上，所以超過時間後再給 6 次機會
            if late > 6:
                raise RuntimeError(f"{d} 的籌碼一直沒有公布齊全")
        time.sleep(POLL_MINUTES * 60)


def latest_complete_day(d):
    """d 當天或之前，資料齊全的最近一個交易日"""
    while True:
        if d.weekday() < 5:
            day = md.load_day(d)
            if len(day) == len(md.PARTS):
                return d
            if d < date.today() and not day.get("closed"):
                raise RuntimeError(f"{d} 的資料不完整，官方網站沒有回傳")
        d -= timedelta(days=1)


def evening_path(d):
    return REPORTS / f"{d:%Y-%m-%d}_盤後.html"


def evening(args):
    today = date.today()
    if not args.wait:
        evening_report(latest_complete_day(today), args)
        return
    # 排程：先補上一個交易日漏掉的報告，再等今天的
    only_catch_up = today.weekday() >= 5 or datetime.now().hour < 15
    for attempt in range(6):
        try:
            prev = latest_complete_day(today - timedelta(days=1))
            if not evening_path(prev).exists():
                evening_report(prev, args)
            break
        except Exception as e:  # 剛開機網路可能還沒接上
            log(f"補上一個交易日失敗：{type(e).__name__} {str(e)[:100]}")
            if not only_catch_up:
                break
            if attempt == 5:
                raise
            time.sleep(POLL_MINUTES * 60)
    if not only_catch_up and wait_for_chips(today):
        evening_report(today, args)


def load_ex(start, end):
    """回傳 (除權息比例, 警告)。抓不到時報告照出，但要講清楚"""
    try:
        return md.load_ex_rights(start, end), []
    except Exception as e:
        log(f"除權息表抓取失敗：{type(e).__name__} {str(e)[:100]}")
        return {}, [Section("⚠ 除權息資料抓不到，除息的股票可能誤報跌破")]


def watch_codes(groups):
    codes = list(dict.fromkeys(c for _, cs in groups for c in cs))
    if not codes:
        raise RuntimeError("追蹤清單.txt 裡沒有任何認得的股票")
    return codes


def warn_lists(*pairs):
    return [Section(f"⚠ {head}", names) for head, names in pairs if names]


def evening_report(d, args):
    history = md.load_history(d, sg.HISTORY_DAYS)
    ex, warnings = load_ex(history[0][0], d)
    price = history[-1][1]["price"]
    groups, unknown = load_watchlist(price)

    items, stale, young = {}, [], []
    for code in watch_codes(groups):
        rows = sg.build_rows(history, code, ex)
        if not rows or rows[-1]["date"] != d:
            stale.append(price[code][0])  # 沒有當天的量價，不能拿舊資料當成今天的
            continue
        if len(rows) < sg.VOL_WINDOW:
            young.append(price[code][0])
        items[code] = {"code": code, "name": price[code][0], "rows": rows, "last": rows[-1],
                       "chip": sg.chip_signal(rows), "events": sg.spike_events(rows)}
    warnings += warn_lists(("清單裡認不得", unknown), ("當天沒有成交，不列入", stale),
                           (f"交易未滿 {sg.VOL_WINDOW} 天，無法判斷爆量", young))

    broken, spike, rest = report.event_sections(items, noon=False)
    chip = report.chip_section([it for it in items.values() if it["chip"]["hits"]])
    sections = [chip] + broken + spike + rest + warnings
    finish(f"籌碼日報｜{report.date_text(d)}", sections, evening_path(d), report.evening_html(d, groups, items, sections), args)


# ── 盤中 ───────────────────────────────────────────────

def noon(args):
    today = date.today()
    history = md.load_history(today - timedelta(days=1), sg.HISTORY_DAYS, need=("price",))
    price = history[-1][1]["price"]
    groups, unknown = load_watchlist(price)
    order = watch_codes(groups)
    quotes = md.fetch_realtime([(c, price[c][1]) for c in order])
    if not quotes:
        raise RuntimeError("證交所即時報價沒有回傳任何資料")
    times = [q["time"] for q in quotes.values() if q["date"] == today]
    if not times:
        log(f"{today} 沒有開盤，結束")
        return
    ex, warnings = load_ex(history[0][0], today)
    hhmm = max(times)[:5]
    frac = sg.volume_fraction(hhmm)

    items, no_quote, young = {}, [], []
    for code in order:
        q, rows = quotes.get(code), sg.build_rows(history, code, ex)
        if not rows or not q or q["date"] != today or not q["close"] or not q["low"]:
            no_quote.append(price[code][0])
            continue
        prev = rows[-1]["close"]
        # 除權息表還沒更新時，改用即時報價的參考價
        factor = sg.ex_factor(ex, code, rows[-1]["date"], today)
        if factor == 1.0 and q["ref"]:
            factor = q["ref"] / prev
        enough = len(rows) >= sg.VOL_WINDOW - 1
        if not enough:
            young.append(price[code][0])
        prev9 = max(r["volume"] for r in rows[-(sg.VOL_WINDOW - 1):])
        est = q["volume"] / frac if frac else 0
        rows.append({"date": today, "open": q["open"], "high": q["high"], "low": q["low"], "close": q["close"],
                     "volume": est, "factor": factor, "chg": (q["close"] / (prev * factor) - 1) * 100})
        items[code] = {"code": code, "name": price[code][0], "rows": rows, "last": rows[-1], "vol_now": q["volume"], "est": est,
                       "prev9": prev9, "events": sg.spike_events(rows, sure=q["volume"] > prev9),
                       "vol": "" if not enough else "已確定" if q["volume"] > prev9 else "預估" if est > prev9 else ""}
    warnings += warn_lists(("清單裡認不得", unknown), ("抓不到即時報價", no_quote),
                           (f"交易未滿 {sg.VOL_WINDOW} 天，無法判斷爆量", young))

    volume = []
    for label, head, short in (("已確定", "🔥 已經是近10日最大量", "爆量"), ("預估", "📈 預估收盤會是最大量", "預估爆量")):
        hit = [it for it in items.values() if it["vol"] == label]
        if hit:
            volume.append(Section(head, [it["name"] for it in hit],
                                  [f"{report.price_text(it)}｜今日低 {it['last']['low']:g}" for it in hit], short))
    broken, _, rest = report.event_sections(items, noon=True)
    sections = broken + (volume or [Section("沒有股票出現近10日最大量")]) + rest + warnings
    finish(f"盤中爆量｜{report.date_text(today)} {hhmm}", sections, REPORTS / f"{today:%Y-%m-%d}_盤中.html",
           report.noon_html(today, hhmm, frac, groups, items, sections), args)


def finish(title, sections, path, html, args):
    REPORTS.mkdir(exist_ok=True)
    path.write_text(html, "utf-8")
    if sys.stdout:
        print(report.to_text(title, sections), f"\n\n報告：{path}")
    if args.notify:
        notify(title, sections, path)


def check(args):
    price = md.load_history(date.today() - timedelta(days=1), 1, need=("price",))[-1][1]["price"]
    groups, unknown = load_watchlist(price)
    for g, codes in groups:
        print(f"{g}：{'、'.join(f'{price[c][0]}({c})' for c in codes)}")
    print(f"認不得：{'、'.join(unknown)}" if unknown else "全部都認得")


def main():
    if sys.stdout:
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["evening", "noon", "check"])
    ap.add_argument("--wait", action="store_true")
    ap.add_argument("--notify", action="store_true")
    args = ap.parse_args()
    try:
        {"evening": evening, "noon": noon, "check": check}[args.mode](args)
    except Exception as e:
        log(f"{args.mode} 執行失敗\n{traceback.format_exc()}")
        if args.notify:  # 失敗也要講，不然會以為今天沒事
            notify(f"⚠ 籌碼追蹤執行失敗（{args.mode}）", [Section(f"{type(e).__name__}: {str(e)[:150]}"), Section("細節看 log.txt")],
                   ROOT / "log.txt")
        sys.exit(1)


if __name__ == "__main__":
    main()
