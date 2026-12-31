# -*- coding: utf-8 -*-
"""
把 HTML 報告放上 GitHub Pages，回傳網址。網址是公開的，知道的人都能看。

開關：`網頁` 資料夾（index-alert 專案的副本）存在就發布，刪掉它就不發布、改回附檔。
只會新增 site/chip/ 裡的檔案，不碰關鍵指數提醒自己的報告。
"""
import os
import subprocess
import time
from pathlib import Path

import requests

SITE = Path(__file__).parent / "網頁"
BASE_URL = "https://hsuwatson-claude.github.io/index-alert/chip"
WAIT_SECONDS = 240
# 關鍵指數提醒 05:30、13:35 開跑，最久跑一小時。這時上傳會害它自己的 git push 失敗、Telegram 不送
BUSY = (("05:25", "06:45"), ("13:30", "14:45"))


def git(*args):
    # 關掉換行自動轉換，不然網頁內容會和原檔不同，等不到「已更新」
    # 排程沒有人能登入，所以不准跳出登入視窗，直接失敗
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
    r = subprocess.run(["git", "-C", str(SITE), "-c", "core.autocrlf=false", *args], env=env, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=90, creationflags=subprocess.CREATE_NO_WINDOW)
    if r.returncode:
        raise RuntimeError(f"git {args[0]} 失敗：{r.stderr.strip()[-200:]}")
    return r.stdout


def publish(html_path, name):
    """上傳並等到網址真的打得開才回傳。沒開啟發布功能時回傳 None"""
    if not (SITE / ".git").exists():
        return None
    if any(a <= time.strftime("%H:%M") <= b for a, b in BUSY):
        raise RuntimeError("關鍵指數提醒的執行時段，這次不上傳")
    content = html_path.read_bytes()
    target = SITE / "site" / "chip" / name
    for attempt in range(2):  # 剛好和關鍵指數提醒同時上傳會被拒絕，更新後再試一次
        git("fetch", "-q", "--depth", "1", "origin", "main")
        git("reset", "-q", "--hard", "origin/main")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        git("add", "site/chip")
        if not git("status", "--porcelain"):
            break  # 內容和網頁上的一樣
        git("commit", "-q", "-m", f"籌碼報告 {name}")
        try:
            git("push", "-q", "origin", "HEAD:main")
            break
        except RuntimeError:
            if attempt:
                raise
    url, end = f"{BASE_URL}/{name}", time.time() + WAIT_SECONDS
    while time.time() < end:
        try:
            if requests.get(url, params={"t": int(time.time())}, timeout=20).content == content:
                return url
        except requests.RequestException:
            pass
        time.sleep(5)
    raise RuntimeError(f"等了 {WAIT_SECONDS} 秒，網頁還沒更新")
