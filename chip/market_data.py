# -*- coding: utf-8 -*-
"""
抓官方資料。每個交易日存一個 cache/YYYYMMDD.json，內容是「全市場」，
所以追蹤清單新增股票時，不用重抓歷史。

每日檔的三個部分（股票代號 -> 陣列）：
  price  : [名稱, 市場(tse/otc), 開, 高, 低, 收, 成交股數]
  inst   : [外資, 投信, 自營商, 三大法人合計]   買賣超股數
  margin : [前日融資餘額, 今日融資餘額, 限額]   張
休市日存成 {"closed": true}（過了 7 天才存，之前每次重新確認）
"""
import json
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

CACHE = Path(__file__).parent / "cache"
TWSE = "https://www.twse.com.tw/rwd/zh"
TPEX = "https://www.tpex.org.tw/www/zh-tw"
MIS = "https://mis.twse.com.tw/stock/api/getStockInfo.jsp"
PARTS = ("price", "inst", "margin")

# 每張表至少要有幾檔（上市, 上櫃），少於這個數就當作官方還沒出完整，不存檔。
# 2026-09～12 實際最少：行情 1093/886、法人 1061/744、融資 1062/794
MIN_ROWS = {"price": (900, 700), "inst": (900, 600), "margin": (900, 650)}

_session = requests.Session()
_session.headers["User-Agent"] = "Mozilla/5.0"


def get_json(url, params):
    """官方網站抓太快會被擋，每次間隔 3 秒；失敗重試 3 次"""
    for attempt in range(3):
        try:
            r = _session.get(url, params=params, timeout=40)
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError):
            if attempt == 2:
                raise
            time.sleep(15)
        finally:
            time.sleep(3)


def num(s):
    s = str(s).replace(",", "").strip()
    try:
        return float(s)
    except ValueError:
        return None  # 當天沒成交，價格欄是 "--"


def is_stock(code):
    return len(code) == 4 and code.isdigit()


def _twse(path, d, **extra):
    j = get_json(f"{TWSE}/{path}", {"date": f"{d:%Y%m%d}", "response": "json", **extra})
    return j if j.get("stat") == "OK" and j.get("date") == f"{d:%Y%m%d}" else None


def _tpex(path, d, **extra):
    j = get_json(f"{TPEX}/{path}", {"date": f"{d:%Y/%m/%d}", "response": "json", **extra})
    t = (j.get("tables") or [{}])[0]
    return t["data"] if t.get("date") == f"{d.year - 1911}/{d:%m/%d}" and t.get("data") else None


def _merge(part, tse, otc):
    """兩個市場都夠完整才合併，不然回傳 None（當作還沒公布）"""
    a, b = MIN_ROWS[part]
    return {**tse, **otc} if len(tse) >= a and len(otc) >= b else None


def _col(fields, name):
    return fields.index(name)


def fetch_price(d):
    j, otc = _twse("afterTrading/MI_INDEX", d, type="ALLBUT0999"), _tpex("afterTrading/dailyQuotes", d)
    if not j or not otc:
        return None
    t = next(t for t in j["tables"] if "每日收盤行情" in (t.get("title") or ""))
    f = t["fields"]
    idx = [_col(f, n) for n in ("開盤價", "最高價", "最低價", "收盤價", "成交股數")]
    tse = {r[0]: [r[1].strip(), "tse"] + [num(r[i]) for i in idx] for r in t["data"] if is_stock(r[0])}
    # 櫃買欄位順序：代號 名稱 收盤 漲跌 開盤 最高 最低 均價 成交股數
    return _merge("price", tse, {r[0]: [r[1].strip(), "otc"] + [num(r[i]) for i in (4, 5, 6, 2, 8)]
                                 for r in otc if is_stock(r[0])})


def fetch_inst(d):
    j, otc = _twse("fund/T86", d, selectType="ALLBUT0999"), _tpex("insti/dailyTrade", d, type="Daily", sect="EW")
    if not j or not otc:
        return None
    f = j["fields"]
    a, b = _col(f, "外陸資買賣超股數(不含外資自營商)"), _col(f, "外資自營商買賣超股數")
    trust, dealer, total = _col(f, "投信買賣超股數"), _col(f, "自營商買賣超股數"), _col(f, "三大法人買賣超股數")
    tse = {r[0]: [num(r[a]) + num(r[b]), num(r[trust]), num(r[dealer]), num(r[total])]
           for r in j["data"] if is_stock(r[0])}
    # 櫃買欄位沒有分組名稱：10=外資合計、13=投信、22=自營商合計、23=三大法人合計（都是買賣超）
    return _merge("inst", tse, {r[0]: [num(r[i]) for i in (10, 13, 22, 23)] for r in otc if is_stock(r[0])})


def fetch_margin(d):
    j, otc = _twse("marginTrading/MI_MARGN", d, selectType="ALL"), _tpex("margin/balance", d)
    if not j or not otc:
        return None
    # 證交所欄位：代號 名稱 | 融資：買進 賣出 現償 前日餘額 今日餘額 限額 | 融券...
    tse = {r[0]: [num(r[i]) for i in (5, 6, 7)] for r in j["tables"][1]["data"] if is_stock(r[0])}
    # 櫃買欄位：代號 名稱 前資餘額 資買 資賣 現償 資餘額 資屬證金 使用率 限額
    return _merge("margin", tse, {r[0]: [num(r[i]) for i in (2, 6, 9)] for r in otc if is_stock(r[0])})


FETCH = {"price": fetch_price, "inst": fetch_inst, "margin": fetch_margin}


def load_day(d, need=PARTS):
    """讀一天的資料，缺的部分就去抓。官方還沒公布的部分不會出現在回傳的 dict 裡。"""
    CACHE.mkdir(exist_ok=True)
    path = CACHE / f"{d:%Y%m%d}.json"
    try:
        day = json.loads(path.read_text("utf-8"))
    except (FileNotFoundError, ValueError):  # 沒有檔，或上次寫到一半斷電
        day = {}
    if day.get("closed"):
        return day
    before = len(day)
    for part in need:
        if part not in day:
            got = FETCH[part](d)
            if got:
                day[part] = got
            elif part == "price":
                if d >= date.today():
                    break
                if _twse("afterTrading/MI_INDEX", d, type="ALLBUT0999") or _tpex("afterTrading/dailyQuotes", d):
                    raise RuntimeError(f"{d} 的行情不完整，官方網站沒有回傳全部資料")
                day = {"closed": True}  # 過去的平日，兩個市場都沒有行情 = 休市
                if (date.today() - d).days <= 7:
                    return day  # 也可能只是官方暫時查不到，先不存檔，下次再確認
                break
    if len(day) != before:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(day, ensure_ascii=False), "utf-8")
        tmp.replace(path)
    return day


def load_history(end, n, need=PARTS, progress=False):
    """從 end 往回收集 n 個交易日，回傳 [(date, day), ...]，舊的在前"""
    out, d = [], end
    while len(out) < n:
        if d.weekday() < 5:
            day = load_day(d, need)
            if "price" in day:
                missing = [p for p in need if p not in day]
                if missing and d != end:
                    raise RuntimeError(f"{d} 缺少 {missing}，官方網站沒有回傳")
                out.append((d, day))
                if progress:
                    print(f"  {d} 完成（{len(out)}/{n}）", flush=True)
        d -= timedelta(days=1)
    return out[::-1]


def load_ex_rights(start, end):
    """除權息日的「開盤競價基準 ÷ 前一日收盤」：{(代號, date): 比例}。用來調整爆量低點，避免除息被誤判成跌破。
    用開盤競價基準而不是「除權息參考價」：官方漲跌幅、看盤軟體都用前者，現金增資時兩者不同。"""
    out = {}

    def add(code, roc_date, prev, ref):
        y, m, d = (int(x) for x in roc_date.replace("年", "/").replace("月", "/").replace("日", "").split("/"))
        if num(prev) and num(ref):
            out[(code, date(y + 1911, m, d))] = num(ref) / num(prev)

    j = get_json(f"{TWSE}/exRight/TWT49U",
                 {"startDate": f"{start:%Y%m%d}", "endDate": f"{end:%Y%m%d}", "response": "json"})
    tse = j.get("data") or []
    for r in tse:
        add(r[1], r[0], r[3], r[9])
    j = get_json(f"{TPEX}/bulletin/exDailyQ",
                 {"startDate": f"{start:%Y/%m/%d}", "endDate": f"{end:%Y/%m/%d}", "response": "json"})
    otc = (j.get("tables") or [{}])[0].get("data") or []
    for r in otc:
        add(r[1], r[0], r[3], r[11])
    if not tse or not otc:  # 一個月內一定有股票或 ETF 除息，全空就是沒抓到
        raise RuntimeError("除權息表是空的")
    return out


def fetch_realtime(stocks):
    """盤中即時報價。stocks: [(代號, 市場)]。回傳 {代號: dict}，量的單位換成股"""
    out = {}
    for i in range(0, len(stocks), 40):
        ch = "|".join(f"{m}_{c}.tw" for c, m in stocks[i:i + 40])
        for q in get_json(MIS, {"ex_ch": ch, "json": 1, "delay": 0}).get("msgArray", []):
            if not q.get("d") or not q.get("c"):
                continue  # 停牌、下市、轉市場的股票會回空白資料
            # z 是最新成交價，剛好沒撮合時是 "-"，改用最佳買價、再不行用最佳賣價
            last = next((p for p in (num(q.get("z")), num(q.get("b", "").split("_")[0]),
                                     num(q.get("a", "").split("_")[0])) if p), None)
            low, high = num(q.get("l")), num(q.get("h"))
            if last and low and high:
                last = min(max(last, low), high)  # 掛單價不是成交價，不能讓它「跌破」今天的最低價
            out[q["c"]] = {
                "date": datetime.strptime(q["d"], "%Y%m%d").date(), "time": q.get("t", ""),
                "open": num(q.get("o")), "high": high, "low": low,
                "close": last, "ref": num(q.get("y")), "volume": (num(q.get("v")) or 0) * 1000,
            }
    return out
