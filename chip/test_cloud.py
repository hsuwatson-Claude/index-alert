# -*- coding: utf-8 -*-
"""該代發時要發，不該發時不能發。全部用假的時間、假的 Telegram，不連網路"""
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

import requests

import cloud
from report import Section

DAY = date(2027, 1, 4)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.sent, self.made, self.days = [], [], []
        self.html = self.tmp / "r.html"
        self.html.write_text("<p>a</p>\n<p>b</p>\n", "utf-8")
        self.local = None  # 本機發布的內容
        self.live = True
        clock = mock.Mock(wraps=datetime)
        clock.now = lambda: self.now
        day = mock.Mock(wraps=date)
        day.today = lambda: DAY
        for target, value in (("datetime", clock), ("date", day), ("STATE", self.tmp / "state"),
                              ("published", lambda name: self.local), ("telegram", lambda *a: self.sent.append(a))):
            self.enterContext(mock.patch.object(cloud, target, value))
        self.enterContext(mock.patch.object(cloud.time, "sleep", self.on_sleep))
        self.enterContext(mock.patch.object(cloud.tracker, "log", lambda m: None))
        self.enterContext(mock.patch.object(cloud.tracker, "notify"))
        self.enterContext(mock.patch.object(cloud.tracker, "noon", self.make))
        self.enterContext(mock.patch.object(cloud.tracker, "evening_report", self.make_evening))
        self.enterContext(mock.patch.object(cloud.tracker, "wait_for_chips", lambda d: self.open))
        self.enterContext(mock.patch.object(cloud.tracker.md, "fetch_realtime",
                                            lambda s: {"2330": {"date": DAY if self.open else date(2026, 12, 31)}}))
        self.open, self.slept, self.fail = True, 0, 0

    def on_sleep(self, s):
        self.slept += s

    def make_evening(self, d, args):
        self.days.append(d)
        self.make(args)

    def make(self, args):
        self.made.append(1)
        if len(self.made) <= self.fail:
            raise RuntimeError("抓不到")
        if self.open:
            cloud.tracker.notify("標題", [Section("沒事")], self.html)

    def go(self, mode, hhmm):
        self.now = datetime(2027, 1, 4, int(hhmm[:2]), int(hhmm[3:]))
        with mock.patch.object(cloud, "LIVE", self.live):
            cloud.main(mode)


class Decide(Base):
    def test_本機發過就不發(self):
        self.local = b"x"
        for mode, t in (("noon", "12:10"), ("evening", "20:30"), ("noon", "15:00")):
            self.go(mode, t)
        self.assertEqual((self.sent, self.made), ([], []))

    def test_本機沒發就代發並附檔(self):
        for mode, t in (("noon", "12:10"), ("evening", "20:30")):
            self.go(mode, t)
        self.assertEqual(len(self.sent), 2)
        for text, path in self.sent:
            self.assertTrue(text.startswith("☁️ 雲端代發"))
            self.assertEqual(path, self.html)

    def test_備援再跑一次不會重發(self):
        self.go("noon", "12:10")
        self.go("noon", "12:20")
        self.assertEqual(len(self.sent), 1)

    def test_中午代發過_晚上照樣代發(self):
        self.go("noon", "12:10")
        self.go("evening", "20:30")
        self.assertEqual(len(self.sent), 2)

    def test_晚上會等本機(self):
        def sleep(s):
            self.slept += s
            if self.slept >= 300:
                self.local = b"x"
        with mock.patch.object(cloud.time, "sleep", sleep):
            self.go("evening", "20:50")
        self.assertEqual((self.sent, self.slept), ([], 300))

    def test_產生報告時本機剛好發了(self):
        def make(args):
            self.local = b"x"
            cloud.tracker.notify("標題", [Section("沒事")], self.html)
        with mock.patch.object(cloud.tracker, "noon", make):
            self.go("noon", "12:10")
        self.assertEqual(self.sent, [])

    def test_休市不發(self):
        self.open = False
        for mode, t in (("noon", "12:10"), ("evening", "20:30"), ("noon", "15:00")):
            self.go(mode, t)
        self.assertEqual(self.sent, [])

    def test_中午太晚只講一聲(self):
        self.go("noon", "13:25")
        self.go("noon", "15:00")
        self.assertEqual(self.made, [])
        self.assertEqual(len(self.sent), 1)
        self.assertIn("沒發", self.sent[0][0])

    def test_晚上拖到半夜_處理前一天(self):
        self.go("evening", "03:05")
        self.assertEqual((len(self.sent), self.days), (1, [date(2027, 1, 3)]))
        self.assertTrue((self.tmp / "state" / "2027-01-03_evening.html").exists())

    def test_晚上拖到半夜_本機前一天發過就不發(self):
        self.local = b"x"
        self.go("evening", "03:05")
        self.assertEqual(self.sent, [])

    def test_試跑絕不發送(self):
        self.live = False
        for mode, t in (("noon", "12:10"), ("evening", "20:30"), ("noon", "15:00")):
            self.go(mode, t)
        self.fail = 99
        with self.assertRaises(RuntimeError):
            self.go("noon", "12:10")
        self.assertEqual(self.sent, [])


class Retry(Base):
    def test_失敗兩次第三次成功(self):
        self.fail = 2
        self.go("noon", "12:10")
        self.assertEqual((len(self.made), len(self.sent)), (3, 1))

    def test_晚上可以重跑五輪(self):
        self.fail = 4
        self.go("evening", "20:30")
        self.assertEqual((len(self.made), len(self.sent)), (5, 1))

    def test_全部失敗會通知(self):
        self.fail = 99
        with mock.patch.dict(cloud.os.environ, RUNNER_TEMP=str(self.tmp)), self.assertRaises(RuntimeError):
            self.go("noon", "12:10")
        self.assertEqual((len(self.made), len(self.sent)), (3, 1))
        self.assertIn("執行失敗", self.sent[0][0])
        self.assertTrue((self.tmp / "told").exists())


    def test_本機發過_雲端自己失敗就不吵(self):
        self.local = b"x"
        with mock.patch.object(cloud.tracker, "wait_for_chips", side_effect=RuntimeError("一直沒有公布")), \
                self.assertRaises(RuntimeError):
            self.go("evening", "20:30")
        self.assertEqual(self.sent, [])

    def test_同一件事只講一次失敗(self):
        self.fail = 99
        for t in ("12:10", "12:25"):
            with self.assertRaises(RuntimeError):
                self.go("noon", t)
        self.go("noon", "20:00")
        self.assertEqual(len(self.sent), 1)

    def test_失敗過_下一次成功還是要發(self):
        self.fail = 3
        with self.assertRaises(RuntimeError):
            self.go("noon", "12:10")
        self.go("noon", "12:25")
        self.assertEqual(len(self.sent), 2)
        self.assertTrue(self.sent[1][0].startswith("☁️"))


class Tpex(unittest.TestCase):
    """櫃買中心連不上時，用真的 load_day 跑，只換掉網路"""
    def load(self, d, twse_has_data):
        def get_json(url, params):
            if "tpex" in url:
                raise requests.ConnectionError("連不上")
            if not twse_has_data:
                return {"stat": "很抱歉，沒有符合條件的資料!"}
            return {"stat": "OK", "date": f"{d:%Y%m%d}", "tables": [], "data": []}
        md = cloud.tracker.md
        with tempfile.TemporaryDirectory() as t, mock.patch.object(md, "CACHE", Path(t)), \
                mock.patch.object(md, "get_json", get_json):
            return md.load_day(d)

    def test_證交所也沒資料_當作休市(self):
        self.assertEqual(self.load(date(2026, 12, 25), False), {"closed": True})

    def test_證交所有資料_不能當作休市(self):
        with self.assertRaises(requests.ConnectionError):
            self.load(date(2026, 12, 24), True)

    def test_除權息表抓不到會再試(self):
        n = []

        def get_json(url, params):
            n.append(url)
            if "tpex" in url and len(n) < 4:
                raise requests.ConnectionError("連不上")
            row = ["115/12/24", "2330", "", "100", "", "", "", "", "", "99", "", "98"]
            return {"data": [row], "tables": [{"data": [row]}]}
        with mock.patch.object(cloud.tracker.md, "get_json", get_json), mock.patch.object(cloud.time, "sleep"), \
                mock.patch.object(cloud.tracker, "log", lambda m: None):
            ex, warnings = cloud.tracker.load_ex(DAY, DAY)
        self.assertEqual((len(ex), warnings), (1, []))


class Compare(Base):
    def test_換行不同不算差異(self):
        self.local = b"<p>a</p>\r\n<p>b</p>\r\n"
        self.assertIn("完全相同", cloud.compare("x", self.html))

    def test_講得出差在哪(self):
        self.local = b"<p>a</p>\n<p>c</p>\n"
        self.assertIn("1 處不同\n本機「c」雲端「b」", cloud.compare("x", self.html))


class Telegram(unittest.TestCase):
    def run_with(self, *replies):
        logs = []
        env = {"TELEGRAM_BOT_TOKEN": "SECRET", "TELEGRAM_CHAT_ID": "1"}
        with mock.patch.dict(cloud.os.environ, env), mock.patch.object(cloud.time, "sleep"), \
                mock.patch.object(cloud.tracker, "log", logs.append), tempfile.TemporaryDirectory() as t, \
                mock.patch.object(cloud.requests, "post", side_effect=replies) as post:
            f = Path(t, "a.html")
            f.write_text("x", "utf-8")
            try:
                cloud.telegram("hi", f)
                err = None
            except RuntimeError as e:
                err = str(e)
        return [c.args[0].rsplit("/", 1)[1] for c in post.call_args_list], err, " ".join(logs)

    def test_附檔失敗不會重發文字(self):
        ok, bad = mock.Mock(status_code=200), mock.Mock(status_code=500)
        calls, err, _ = self.run_with(ok, bad, bad, bad)
        self.assertEqual((calls.count("sendMessage"), err), (1, None))

    def test_token_不會外洩(self):
        boom = requests.ConnectionError("https://api.telegram.org/botSECRET/sendMessage")
        calls, err, logs = self.run_with(boom, boom, boom)
        self.assertEqual(len(calls), 3)
        self.assertNotIn("SECRET", err + logs)


if __name__ == "__main__":
    unittest.main()
