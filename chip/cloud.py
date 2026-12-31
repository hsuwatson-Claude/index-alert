# -*- coding: utf-8 -*-
"""
籌碼追蹤的雲端備用：本機沒發，才代發。

    python cloud.py noon      中午檢查
    python cloud.py evening   晚上檢查，會等到法人、融資都公布
    python cloud.py test      用最近一個交易日產生晚報，和本機發的比對，並發一則標明「測試」的 Telegram

環境變數 LIVE=1 才會真的代發；其他值只試跑，不發訊息。
同資料夾的其他 .py 都是本機的原樣複本，不要改。雲端專用的差異全寫在這裡。
"""
import argparse
import difflib
import os
import re
import subprocess
import sys
import time
import types
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

# 雲端主機用 UTC。不換成台灣時間，晚上 8 點會被當成中午
if hasattr(time, "tzset"):  # Windows 沒有 tzset，也看不懂這種時區寫法
    os.environ["TZ"] = "Asia/Taipei"
    time.tzset()

sys.modules.setdefault("winreg", types.ModuleType("winreg"))  # tracker.py 一開頭就 import 它，Linux 沒有
import report
import tracker
from report import Section

ROOT = Path(__file__).parent
STATE = ROOT / "state"  # 記錄雲端代發過哪些，和 cache 一起保存到下次執行
LIVE = os.environ.get("LIVE") == "1"
GRACE_MINUTES = 15   # 晚上資料公布後，再給本機幾分鐘。本機每 5 分鐘看一次，發完到網頁上線約 1 分鐘
NOON_LATEST = "13:25"
ARGS = argparse.Namespace(notify=True, wait=True)


def published(name):
    """本機發布的報告內容；還沒發布就回傳 None。查不到也當作沒發布：寧可重複，不要漏掉"""
    git = lambda *a: subprocess.run(["git", "-C", str(ROOT), *a], capture_output=True, timeout=90)
    try:
        if git("fetch", "-q", "--depth", "1", "origin", "main").returncode:
            tracker.log("查不到本機有沒有發布，當作沒有")
            return None
        r = git("show", f"FETCH_HEAD:site/chip/{name}")
        return None if r.returncode else r.stdout
    except subprocess.TimeoutExpired:
        tracker.log("查本機有沒有發布時逾時，當作沒有")
        return None


def retry(fn, times, wait):
    for n in range(times):
        try:
            return fn()
        except Exception as e:
            tracker.log(f"第 {n + 1} 次失敗：{type(e).__name__} {str(e)[:150]}")
            if n == times - 1:
                raise
            time.sleep(wait)


def telegram(text, attachment=None):
    """只發給自己（TELEGRAM_CHAT_ID），不發群組"""
    token, chat = os.environ["TELEGRAM_BOT_TOKEN"], os.environ["TELEGRAM_CHAT_ID"]

    def call(method, **kw):
        try:
            code = requests.post(f"https://api.telegram.org/bot{token}/{method}", timeout=60, **kw).status_code
        except requests.RequestException as e:  # 原本的錯誤訊息含網址，會把 token 寫進公開的 log
            raise RuntimeError(f"Telegram {method} 連線失敗 {type(e).__name__}") from None
        if code != 200:
            raise RuntimeError(f"Telegram {method} 回應 {code}")

    quiet = datetime.now().hour < 7  # 排程拖到半夜才跑時，訊息照送但不要響
    retry(lambda: call("sendMessage", json={"chat_id": chat, "text": text, "disable_notification": quiet}), 3, 10)
    if attachment:
        try:
            retry(lambda: call("sendDocument", data={"chat_id": chat, "disable_notification": quiet},
                               files={"document": (attachment.name, attachment.read_bytes(), "text/html")}), 3, 10)
        except RuntimeError:
            tracker.log("文字已送出，附檔送不出去")  # 不往外丟，不然整份重跑會再發一次文字


_tpex, _load_ex_rights = tracker.md._tpex, tracker.md.load_ex_rights


def tpex(path, d, **extra):
    """櫃買中心從雲端連常失敗。證交所也沒有行情，就是休市或還沒公布，不必等櫃買回答，不然休市日會報失敗"""
    try:
        return _tpex(path, d, **extra)
    except Exception:
        if path.startswith("afterTrading") and not tracker.md._twse("afterTrading/MI_INDEX", d, type="ALLBUT0999"):
            return None
        raise


tracker.md._tpex = tpex
# tracker.py 抓不到除權息表時會照出報告，只加一行警告，所以要在這裡先多試幾次
tracker.md.load_ex_rights = lambda *a: retry(lambda: _load_ex_rights(*a), 3, 60)


def note(msg):
    """寫進 log，也顯示在 GitHub 的執行頁面上"""
    tracker.log(msg)
    if os.environ.get("GITHUB_ACTIONS"):
        print("::notice title=chip-backup::" + msg.replace("%", "%25").replace("\n", "%0A"), flush=True)


def compare(name, path):
    """試跑用：和本機發的報告比對，列出不同的地方"""
    theirs = published(name)
    if theirs is None:
        return f"{name}：本機沒有發布，無法比對"
    # 本機是 Windows，換行符號不同，不算差異
    a, b = theirs.decode("utf-8").replace("\r\n", "\n"), path.read_text("utf-8")
    if a == b:
        return f"{name}：和本機完全相同（{len(a)} 字）"
    a, b = (re.findall(r"<[^>]+>|[^<]+", x) for x in (a, b))  # 整份內文是同一行，要切開才講得出差在哪
    diff = [f"本機「{''.join(a[i:j])}」雲端「{''.join(b[k:m])}」"
            for op, i, j, k, m in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes() if op != "equal"]
    return f"{name}：和本機有 {len(diff)} 處不同\n" + "\n".join(d[:200] for d in diff[:30])


def deliver(name, title, sections, path):
    """代替 tracker.notify：報告產生後才會呼叫"""
    if not LIVE:
        note(f"試跑：報告已產生，沒有發送。{compare(name, path) if 'evening' in name else ''}")
        return
    if published(name):  # 產生報告要一兩分鐘，本機可能剛好在這段時間發了
        note(f"{name}：本機已經發了，不代發")
        return
    telegram("☁️ 雲端代發（本機沒發）\n" + report.to_text(title, sections)[:3700], path)
    mark(name)
    note(f"{name}：已代發")


def mark(name):
    STATE.mkdir(exist_ok=True)
    (STATE / name).touch()


def already_done(name):
    if (STATE / name).exists():
        note(f"{name}：雲端已經代發過")
        return True
    if published(name):
        note(f"{name}：本機已經發了，不用代發")
        return True
    return False


def warn(name, text):
    """沒發成的通知。同一份報告只講一次"""
    if LIVE and not (STATE / f"{name}.warned").exists():
        telegram(text)
        mark(f"{name}.warned")


def run(mode, day, name):
    now = datetime.now()
    tracker.notify = lambda title, sections, path: deliver(name, title, sections, path)
    if mode == "noon":
        if LIVE and already_done(name):
            return
        if f"{now:%H:%M}" >= NOON_LATEST:
            if tracker.md.fetch_realtime([("2330", "tse")])["2330"]["date"] == day:
                warn(name, "⚠ 今天中午的籌碼提醒沒發：本機沒跑，雲端也太晚才啟動")
            note(f"{now:%H:%M} 才啟動，太晚了，不產生中午的報告")
            return
        retry(lambda: tracker.noon(ARGS), 3, 180)
    else:
        # 就算本機已經發了也要抓，雲端明天才有今天的資料可用
        if not tracker.wait_for_chips(day):
            return
        for _ in range(GRACE_MINUTES):
            if published(name):
                break
            time.sleep(60)
        if LIVE and already_done(name):
            return
        retry(lambda: tracker.evening_report(day, ARGS), 5, 180)  # 櫃買中心常逾時，抓到的會留著，重跑會接著抓


def test():
    d = retry(lambda: tracker.latest_complete_day(date.today()), 5, 180)
    path = tracker.evening_path(d)

    def send(title, sections, path):
        result = compare(f"{d}_evening.html", path)
        note(result)
        telegram(f"🧪 測試，不是今天的提醒\n{result}\n\n" + report.to_text(title, sections)[:3600], path)

    tracker.notify = send
    retry(lambda: tracker.evening_report(d, ARGS), 5, 180)


def main(mode):
    day = date.today()
    if mode == "evening" and datetime.now().hour < 15:  # GitHub 的排程常晚好幾小時，拖過半夜就是前一天的
        day -= timedelta(days=1)
    name = f"{day}_{mode}.html"
    try:
        test() if mode == "test" else run(mode, day, name)
    except Exception as e:
        note(f"{mode} 失敗：{type(e).__name__} {str(e)[:150]}")
        if LIVE:
            if published(name):
                note("本機已經發了，不用通知失敗")
            else:
                warn(name, f"⚠ 籌碼雲端備用執行失敗（{mode}）\n{type(e).__name__}: {str(e)[:150]}")
            Path(os.environ.get("RUNNER_TEMP", ROOT), "told").touch()  # 工作流程看到它，就不再重複通知
        raise


if __name__ == "__main__":
    main(sys.argv[1])
