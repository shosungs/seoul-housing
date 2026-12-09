"""서울 집값 데이터 수집·집계 → data/summary.json

  python scripts/build.py            실데이터 (환경변수 키 필요)
  python scripts/build.py --sample   키 없이 샘플

키 (MOLIT_KEY만 필수, 나머지는 없으면 그 출처만 건너뜀)
  MOLIT_KEY  공공데이터포털: 아파트·연립다세대 매매/전월세 실거래가
  ECOS_KEY   한국은행 ECOS: 기준금리, 주택담보대출 금리
  RONE_KEY   한국부동산원 R-ONE: 주간 매매가격지수, 매매수급지수
  SEOUL_KEY  서울 열린데이터광장: 정비구역(upisRebuild)
  APPLY_KEY  공공데이터포털: 청약홈 분양정보·경쟁률 (없으면 MOLIT_KEY로 시도)
  VWORLD_KEY 브이월드: 빌라 지번 → 좌표 (정비구역 경계 안 거래만 골라내는 데 사용)
"""
import argparse
import datetime as dt
import json
import math
import os
import random
import re
import statistics
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sources  # noqa: E402
import geo as geomod  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "cache"
OUT = ROOT / "data" / "summary.json"
ZONES = ROOT / "data" / "zones.json"
SHP = ROOT / "data" / "shp" / "UD602_seoul.shp"

PY = 3.3058
WEEKS = 52
INCOMPLETE = 4

GU = {
    "11110": "종로", "11140": "중구", "11170": "용산", "11200": "성동", "11215": "광진",
    "11230": "동대문", "11260": "중랑", "11290": "성북", "11305": "강북", "11320": "도봉",
    "11350": "노원", "11380": "은평", "11410": "서대문", "11440": "마포", "11470": "양천",
    "11500": "강서", "11530": "구로", "11545": "금천", "11560": "영등포", "11590": "동작",
    "11620": "관악", "11650": "서초", "11680": "강남", "11710": "송파", "11740": "강동",
}
REGIONS = {
    "강남3구": ["강남", "서초", "송파"],
    "마용성": ["마포", "용산", "성동"],
    "도심": ["종로", "중구"],
    "동북": ["광진", "동대문", "중랑", "성북"],
    "노도강": ["노원", "도봉", "강북"],
    "서북": ["은평", "서대문"],
    "서남": ["양천", "강서", "영등포", "동작"],
    "금관구": ["금천", "관악", "구로"],
    "강동": ["강동"],
}
BANDS = [(5, 10, "5~10억"), (10, 20, "10~20억"), (20, 30, "20~30억"), (30, 10**6, "30억 이상")]
ZONE_TYPES = ["재개발", "재건축", "신속통합기획", "모아타운"]
AGES = [(0, 5, "5년 이내"), (6, 15, "6~15년"), (16, 30, "16~30년"), (31, 999, "30년 초과")]
SIZES = [(0, 60, "60㎡ 이하"), (60, 85, "60~85㎡"), (85, 135, "85~135㎡"), (135, 10**6, "135㎡ 초과")]
STAGES = ["후보지", "구역지정", "조합설립", "사업시행", "관리처분", "이주·착공"]


def gu_full(g):
    return g if g.endswith("구") else g + "구"


# ───────────────────────── 실데이터 수집 ─────────────────────────
def months_back(n, today):
    y, m, out = today.year, today.month, []
    for _ in range(n):
        out.append(f"{y}{m:02d}")
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return out


def fnum(v):
    try:
        return float(str(v).replace(",", "").strip())
    except ValueError:
        return 0.0


def norm_trade(kind, r, gu):
    try:
        d = dt.date(int(r["dealYear"]), int(r["dealMonth"]), int(r["dealDay"]))
    except (KeyError, ValueError):
        return None
    area = fnum(r.get("excluUseAr"))
    if area <= 0:
        return None
    name = r.get("aptNm") or r.get("mhouseNm") or ""
    dong = r.get("umdNm", "").strip()
    jibun = r.get("jibun", "").strip()
    base = {
        "k": "rh" if kind.startswith("rh") else "apt",
        "gu": gu, "dong": dong, "jibun": jibun, "name": name,
        "id": f"{gu}|{dong}|{name}" if kind.startswith("apt") else f"{gu}|{dong}|{jibun}|{name}",
        "d": d.isoformat(), "area": area, "floor": int(fnum(r.get("floor"))),
    }
    if kind.endswith("rent"):
        dep, mon = int(fnum(r.get("deposit"))), int(fnum(r.get("monthlyRent")))
        if dep <= 0 and mon <= 0:
            return None
        ct = r.get("contractType", "").strip()
        return {**base, "deposit": dep, "mon": mon, "ct": ct[:2], "pre": int(fnum(r.get("preDeposit"))),
                "premon": int(fnum(r.get("preMonthlyRent")))}
    price = int(fnum(r.get("dealAmount")))
    if price <= 0:
        return None
    return {
        **base, "price": price, "land": fnum(r.get("landAr")), "built": int(fnum(r.get("buildYear"))),
        "cancel": bool(r.get("cdealType", "").strip()), "direct": r.get("dealingGbn", "").strip() == "직거래",
        "corp": r.get("buyerGbn", "").strip() == "법인", "rgst": bool(r.get("rgstDate", "").strip()),
    }


def collect_molit(key, today):
    """매매 14개월, 전월세 8개월. 매매는 최근 7개월(해제·등기 반영), 전월세는 3개월을 매번 갱신."""
    plan = {"apt": 14, "rh": 14, "apt_rent": 8, "rh_rent": 8}
    out = {"trades": [], "rents": []}
    for kind, n in plan.items():
        for i, ym in enumerate(months_back(n, today)):
            f = CACHE / kind / f"{ym}.json"
            fresh = 7 if kind in ("apt", "rh") else 3
            if (i >= fresh or os.environ.get("CACHE_ONLY")) and f.exists():
                rows = json.loads(f.read_text("utf-8"))
            else:
                rows = []
                try:
                    for lawd, gu in GU.items():
                        for r in sources.molit_month(kind, lawd, ym, key):
                            t = norm_trade(kind, r, gu)
                            if t:
                                rows.append(t)
                except Exception as e:  # 승인 전 API 등은 그 종류만 건너뜀
                    print(f"[건너뜀] {kind}: {e}", file=sys.stderr)
                    if kind == "apt":
                        raise
                    break
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text(json.dumps(rows, ensure_ascii=False, separators=(",", ":")), "utf-8")
                print(f"{kind} {ym}: {len(rows):,}", flush=True)
            out["rents" if kind.endswith("rent") else "trades"] += rows
    for t in out["trades"] + out["rents"]:
        t["d"] = dt.date.fromisoformat(t["d"])
    return out


def collect_rates(key, today):
    start = (today.replace(day=1) - dt.timedelta(days=365 * 3)).strftime("%Y%m")
    end = today.strftime("%Y%m")
    return {
        "base": sources.ecos(key, "722Y001", "M", start, end, "0101000"),
        "mortgage": sources.ecos(key, "121Y006", "M", start, end, "BECBLA0302"),
    }


def collect_rone(key):
    tbl = sources.rone_tables(key)
    targets = {"서울": "서울", **{g: gu_full(g) for g in GU.values()}}
    out = {}
    if tbl["price"]:
        # 표 값은 지수 → 주간 변동률(%)로 변환
        out["price"] = {
            k: [(s[i][0], round((s[i][1] / s[i - 1][1] - 1) * 100, 4)) for i in range(1, len(s))]
            for k, s in sources.rone_weekly(key, tbl["price"], targets, n=61).items() if len(s) > 1
        }
    if tbl["supply"]:
        out["supply"] = sources.rone_weekly(key, tbl["supply"], {"서울": "서울"})
    return out


def collect_apply(key, today):
    since = (today - dt.timedelta(days=365 * 3)).isoformat()
    rows = sources.applyhome(key, since)
    if not rows:
        raise RuntimeError("청약 공고 0건")
    return rows


def try_source(name, fn, *a):
    try:
        return fn(*a)
    except Exception as e:  # 보조 출처 실패는 전체를 막지 않음
        print(f"[건너뜀] {name}: {e}", file=sys.stderr)
        return None


# ───────────────────────── 샘플 ─────────────────────────
SAMPLE_BASE = {
    "강남": 8800, "서초": 8400, "송파": 6800, "용산": 6900, "성동": 5800, "마포": 5300, "광진": 5000,
    "종로": 4600, "중구": 4700, "동작": 4800, "양천": 4700, "영등포": 4500, "강동": 4700, "서대문": 4000,
    "동대문": 3800, "성북": 3600, "은평": 3400, "강서": 3700, "구로": 3200, "관악": 3400, "노원": 3000,
    "도봉": 2600, "강북": 2700, "중랑": 2900, "금천": 2900,
}


def sample_zones():
    rows = [
        ("성수 샘플구역", "성동", "재개발", 3), ("한남 샘플구역", "용산", "재개발", 4),
        ("목동 샘플구역", "양천", "재건축", 2), ("압구정 샘플구역", "강남", "재건축", 2),
        ("신당 샘플구역", "중구", "신속통합기획", 1), ("창신 샘플구역", "종로", "신속통합기획", 0),
        ("상계 샘플구역", "노원", "신속통합기획", 0), ("면목 샘플구역", "중랑", "모아타운", 1),
        ("번동 샘플구역", "강북", "모아타운", 2), ("시흥 샘플구역", "금천", "모아타운", 0),
        ("흑석 샘플구역", "동작", "재개발", 5), ("수색 샘플구역", "은평", "재개발", 3),
    ]
    return [{"name": n, "gu": g, "dong": f"{n}동", "type": t, "stage": s} for n, g, t, s in rows]


def sample_all(today, seed=7):
    rnd = random.Random(seed)
    start = today - dt.timedelta(weeks=WEEKS + 60)
    days = (today - start).days
    trades, rents, levels = [], [], {}
    tiers = sorted(SAMPLE_BASE, key=lambda g: -SAMPLE_BASE[g])
    sizes = [39.9, 59.9, 84.9, 84.9, 114.9]
    for gu, base in SAMPLE_BASE.items():
        lag = tiers.index(gu) / len(tiers) * 120
        drift = rnd.uniform(0.04, 0.16)
        jr = rnd.uniform(0.42, 0.62)
        cplx = [(f"샘플{gu}{i + 1}단지", rnd.uniform(0.75, 1.3), rnd.randint(1985, 2022)) for i in range(14)]
        rate = int(9 * (3500 / base) ** 0.5)
        lv = {}
        for day in range(days):
            d = start + dt.timedelta(days=day)
            x = max(0.0, day - 300 - lag) / 365
            level = base * (1 + drift * x) * (1 + 0.015 * math.sin(day / 40))
            lv[d] = level
            for _ in range(rate):
                if rnd.random() < 0.16:
                    nm, prem, built = rnd.choice(cplx)
                    area = rnd.choice(sizes)
                    trades.append({
                        "k": "apt", "gu": gu, "dong": f"{gu}동", "jibun": "", "name": nm, "id": f"{gu}|{gu}동|{nm}",
                        "d": d, "price": int(level * prem * rnd.gauss(1, 0.035) * area / PY / 10) * 10,
                        "area": area, "land": 0, "floor": rnd.randint(1, 25), "built": built,
                        "cancel": rnd.random() < 0.02, "direct": rnd.random() < 0.06,
                        "corp": rnd.random() < 0.03, "rgst": day < days - 90 and rnd.random() < 0.97,
                    })
                if rnd.random() < 0.14 and day > days - 300:
                    nm, prem, _ = rnd.choice(cplx)
                    area = rnd.choice(sizes)
                    j = jr * (1 - 2.0 * drift * x)
                    rents.append({
                        "k": "apt", "gu": gu, "dong": f"{gu}동", "jibun": "", "name": nm, "id": f"{gu}|{gu}동|{nm}",
                        "d": d, "area": area, "floor": 5,
                        "deposit": int(level * prem * j * rnd.gauss(1, 0.04) * area / PY / 10) * 10,
                        "mon": 0, "ct": rnd.choice(["신규", "신규", "갱신"]), "pre": 0, "premon": 0,
                    })
                    if rnd.random() < 0.6:
                        r = rents[-1]
                        if r["ct"] == "갱신":
                            r["pre"] = int(r["deposit"] / rnd.uniform(1.0, 1.05))
                        if rnd.random() < 0.45:
                            r["mon"], r["deposit"] = int(r["deposit"] * 0.004), r["deposit"] // 4
        levels[gu] = lv
    for z in sample_zones():
        base = SAMPLE_BASE[z["gu"]] * rnd.uniform(1.3, 2.0)
        drift = rnd.uniform(-0.03, 0.25)
        for day in range(days):
            if rnd.random() > 0.35:
                continue
            d = start + dt.timedelta(days=day)
            land = rnd.uniform(9, 30)
            nm = f"{z['name']} 빌라{rnd.randint(1, 30)}"
            zid = f"{z['gu']}|{z['dong']}||{nm}"
            trades.append({
                "k": "rh", "gu": z["gu"], "dong": z["dong"], "jibun": "", "name": nm, "id": zid, "d": d,
                "price": int(base * (1 + drift * day / 365) * rnd.gauss(1, 0.08) * land / PY / 10) * 10,
                "area": 45.0, "land": land, "floor": rnd.randint(1, 4), "built": rnd.randint(1985, 2012),
                "cancel": False, "direct": rnd.random() < 0.1, "corp": False, "rgst": True,
            })
            if rnd.random() < 0.5 and day > days - 300:
                rents.append({"k": "rh", "gu": z["gu"], "dong": z["dong"], "jibun": "", "name": nm, "id": zid,
                              "d": d, "area": 45.0, "floor": 2,
                              "deposit": int(base * 0.25 * rnd.gauss(1, 0.1) * 45 / PY / 10) * 10,
                              "mon": 0, "ct": "", "pre": 0, "premon": 0})

    months = months_back(36, today)[::-1]
    base_rate, mort = [], []
    for i, ym in enumerate(months):
        b = 3.5 if i < 14 else 3.25 if i < 18 else 3.0 if i < 22 else 2.75 if i < 27 else 2.5
        base_rate.append((ym, b))
        mort.append((ym, round(b + 1.0 + rnd.uniform(-0.15, 0.15), 2)))

    wk = [week_start(today) - dt.timedelta(weeks=59 - i) for i in range(60)]
    wid = [f"{w.isocalendar()[0]}{w.isocalendar()[1]:02d}" for w in wk]
    price = {}
    for gu in ["서울", *SAMPLE_BASE]:
        lv = levels.get(gu, levels["마포"])
        ser = []
        for w in wk:
            a, c = lv.get(w), lv.get(w - dt.timedelta(weeks=1))
            ser.append(round((a / c - 1) * 100 + rnd.gauss(0, 0.03), 3) if a and c else 0.0)
        price[gu] = list(zip(wid, ser))
    supply = {"서울": [(w, round(85 + 20 * math.sin(i / 9) + rnd.gauss(0, 2), 1)) for i, w in enumerate(wid)]}
    subs = []
    for i in range(40):
        d = today - dt.timedelta(days=rnd.randint(0, 1000))
        g, units = rnd.choice(list(SAMPLE_BASE)), rnd.randint(80, 1500)
        sup = int(units * rnd.uniform(0.2, 0.5))
        mv = d + dt.timedelta(days=rnd.randint(500, 1100))
        subs.append({"name": f"샘플{g}자이{i}", "addr": f"서울특별시 {gu_full(g)} 샘플동", "date": d.isoformat(),
                     "units": units, "move": mv.strftime("%Y%m"), "supply": sup,
                     "req": int(sup * rnd.lognormvariate(3, 1.2))})
    return ({"trades": trades, "rents": rents}, {"base": base_rate, "mortgage": mort},
            {"price": price, "supply": supply}, sample_zones(), subs)


# ───────────────────────── 집계 ─────────────────────────
def week_start(d):
    return d - dt.timedelta(days=d.weekday())


def median(xs):
    return statistics.median(xs) if xs else None


def akey(t):
    return (t["id"], round(t["area"]))


def prepare(trades):
    """해제·직거래는 ok=False로 남김(비율 계산용). 동일평형 직전 대비 / 신고가 / 단지 고정효과용 상대가격."""
    for t in trades:
        t["ok"] = not t["cancel"] and not t["direct"]
        t["pair"], t["seen"], t["high"], t["rel"] = None, False, False, None
    clean = sorted((t for t in trades if t["ok"]), key=lambda t: t["d"])
    last, peak, logs = {}, {}, defaultdict(list)
    for t in clean:
        k = akey(t)
        # 2주 이상 앞선 가장 최근 거래와 비교 (같은 주 거래끼리는 비교하지 않음)
        prev = next((x for x in reversed(last.get(k, ())) if (t["d"] - x["d"]).days >= 14), None)
        t["pair"] = (t["price"] / prev["price"] - 1) if prev and (t["d"] - prev["d"]).days <= 730 else None
        t["seen"] = k in peak
        t["high"] = t["seen"] and t["price"] > peak[k]
        peak[k] = max(peak.get(k, 0), t["price"])
        last.setdefault(k, []).append(t)
        basis = t["land"] if t["k"] == "rh" and t["land"] > 0 else t["area"]
        t["ppp"] = t["price"] / (basis / PY)
        logs[k].append(math.log(t["ppp"]))
    for t in clean:
        ls = logs[akey(t)]
        t["rel"] = math.exp(math.log(t["ppp"]) - sum(ls) / len(ls)) if len(ls) >= 2 else None
    return trades


def bucketize(items, weeks):
    idx = {w: i for i, w in enumerate(weeks)}
    b = [[] for _ in weeks]
    for t in items:
        i = idx.get(week_start(t["d"]))
        if i is not None:
            b[i].append(t)
    return b


def window(b, i, n):
    return [t for x in b[max(0, i - n + 1): i + 1] for t in x]


def share(xs, f, least=10):
    return round(sum(map(f, xs)) / len(xs), 4) if len(xs) >= least else None


def stats(raw, allrents, weeks, rent_start=None, span=4):
    trades = [t for t in raw if t["ok"]]
    rents = [r for r in allrents if r["mon"] == 0]  # 전세
    n, pre = len(weeks), 26
    ext = [weeks[0] - dt.timedelta(weeks=k) for k in range(pre, 0, -1)] + weeks
    eb, rb, ab = bucketize(trades, ext), bucketize(rents, ext), bucketize(allrents, ext)
    b = eb[pre:]

    vol = [len(x) for x in b]
    ppp, idx, high, jeonse, wolse = [], [], [], [], []
    for i in range(n):
        win = window(b, i, span)
        m = median([t["ppp"] for t in win])
        ppp.append(round(m) if m and len(win) >= 3 else None)
        rel = [t["rel"] for t in win if t["rel"] is not None]
        idx.append(median(rel) if len(rel) >= 3 else None)
        seen = [t for t in win if t["seen"]]
        high.append(round(sum(t["high"] for t in seen) / len(seen), 3) if len(seen) >= 5 else None)
        if rent_start is None or ext[i + pre - 12] < week_start(rent_start):  # 전세 13주 창이 다 차기 전
            jeonse.append(None)
            wolse.append(None)
            continue
        wolse.append(share(window(ab, i + pre, 13), lambda r: r["mon"] > 0, 20))
        sale, rent = defaultdict(list), defaultdict(list)
        for t in window(eb, i + pre, 26):
            sale[akey(t)].append(t["price"])
        for r in window(rb, i + pre, 13):
            rent[akey(r)].append(r["deposit"])
        ratios = [median(rent[k]) / median(sale[k]) for k in rent if k in sale]
        jeonse.append(round(median(ratios), 4) if len(ratios) >= 3 else None)

    base = next((v for v in idx if v), None)
    idx = [round(v / base * 100, 2) if v and base else None for v in idx]

    def chg(k):
        if len(idx) <= k:
            return None
        a, c = idx[-1], idx[-1 - k]
        return round(a / c - 1, 4) if a and c else None

    recent8 = window(b, n - 1, 8)
    pair = median([t["pair"] for t in recent8 if t["pair"] is not None])
    last4 = window(b, n - 1, 4)
    end = weeks[-1] + dt.timedelta(days=7)
    ago = lambda t, a, z: end - dt.timedelta(days=z) <= t["d"] < end - dt.timedelta(days=a)  # noqa: E731
    r13 = [r for r in allrents if ago(r, 0, 91)]
    typed = [r for r in r13 if r["ct"] in ("신규", "갱신")]
    ups = [r["deposit"] / r["pre"] - 1 for r in r13
           if r["ct"] == "갱신" and r["mon"] == 0 and r["premon"] == 0 and r["pre"] > 0]
    mature = [t for t in raw if ago(t, 30, 182)]  # 해제 신고가 늦게 들어오므로 최근 한 달 제외
    old = [t for t in raw if t["ok"] and ago(t, 120, 210)]  # 계약 후 4~7개월: 대부분 등기 끝남
    seen4 = [t for t in last4 if t["seen"]]
    c12 = chg(12)
    score = c12 if c12 is not None else (pair or 0)
    last_val = lambda s: next((v for v in reversed(s) if v is not None), None)  # noqa: E731
    return {
        "series": {"idx": idx, "ppp": ppp, "vol": vol, "high": high, "jeonse": jeonse, "wolse": wolse},
        "now": {
            "ppp": last_val(ppp),
            "chg4": chg(4), "chg12": c12, "chg52": chg(n - 1),
            "pair": round(pair, 4) if pair is not None else None,
            "vol4": len(last4),
            "thin": len(window(b, n - 1, span)) < 5,
            "high4": round(sum(t["high"] for t in seen4) / len(seen4), 3) if len(seen4) >= 5 else None,
            "jeonse": last_val(jeonse),
            "trend": "up" if score > 0.01 else "down" if score < -0.01 else "flat",
            "wolse": last_val(wolse),
            "renew": share(typed, lambda r: r["ct"] == "갱신"),
            "renewUp": round(median(ups), 4) if len(ups) >= 5 else None,
            "cancel": share(mature, lambda t: t["cancel"]),
            "unreg": share(old, lambda t: not t["rgst"]),
            "corp": share([t for t in trades if ago(t, 0, 91)], lambda t: t["corp"]),
        },
        "recent": [
            {"d": t["d"].isoformat(), "name": t["name"], "gu": t["gu"], "dong": t["dong"], "jibun": t["jibun"],
             "k": t["k"], "area": round(t["area"], 1),
             "land": round(t["land"], 1) if t.get("land") else None, "floor": t["floor"], "price": t["price"],
             "pair": round(t["pair"], 4) if t["pair"] is not None else None, "high": t["high"]}
            for t in sorted(trades, key=lambda t: t["d"], reverse=True)[:12]
        ],
    }


def in_zone(t, z):
    if z.get("poly") is not None:  # 경계선 안에 있는 빌라만
        return t["k"] == "rh" and z["poly"] in t.get("pz", ())
    if t["gu"] != z["gu"] or t["dong"] != z["dong"]:
        return False
    if z.get("apts"):  # 재건축: 단지명 일치
        n = t.setdefault("nn", sources.norm_apt(t["name"]))
        # 같음 / 구역명이 '동네+단지명'으로 끝남 / 단지명에 한 글자 정도만 더 붙음
        return t["k"] == "apt" and len(n) >= 2 and any(
            n == a or a.endswith(n) or (a in n and len(n) - len(a) <= 1) for a in z["apts"])
    j = z.get("jibun")
    return not j or t["jibun"] in j or t["jibun"].split("-")[0] in j


def market(rates, rone, weeks, subs=None, today=None):
    m = {}
    if subs:
        ls = []
        for r in sorted(subs, key=lambda r: r["date"], reverse=True):
            tok = next((x for x in r["addr"].split() if x.endswith("구") and len(x) <= 4), "")
            ls.append({"name": r["name"], "gu": "중구" if tok == "중구" else tok[:-1],
                       "date": r["date"], "units": r["units"], "move": r["move"],
                       "rate": round(r["req"] / r["supply"], 1) if r["supply"] and r["req"] else None})
        m["subs"] = ls
        y, mo, months = today.year, today.month, []
        for _ in range(36):
            months.append(f"{y}{mo:02d}")
            y, mo = (y + 1, 1) if mo == 12 else (y, mo + 1)
        units = defaultdict(int)
        for r in subs:
            units[r["move"]] += r["units"]
        m["moveIn"] = {"months": months, "units": [units.get(ym, 0) for ym in months]}
    if rates:
        mort = dict(rates["mortgage"])
        m["rates"] = {
            "months": [ym for ym, _ in rates["base"]],
            "base": [v for _, v in rates["base"]],
            "mortgage": [mort.get(ym) for ym, _ in rates["base"]],
        }
        ev, prev = [], None
        for ym, v in rates["base"]:
            if prev is not None and v != prev:
                d = week_start(dt.date(int(ym[:4]), int(ym[4:]), 1))
                i = next((k for k, w in enumerate(weeks) if w >= d), None) if d >= weeks[0] else None
                if i is not None:
                    ev.append({"i": i, "label": f"{v:.2f}%"})
            prev = v
        m["events"] = ev
    if rone and rone.get("price"):
        m["rone"] = {k: [v for _, v in s] for k, s in rone["price"].items()}
    if rone and rone.get("supply", {}).get("서울"):
        m["supply"] = [v for _, v in rone["supply"]["서울"]]
    return m


def build(molit, rates, rone, zones, today, sample, subs=None):
    clean = prepare(molit["trades"])
    rents = molit["rents"]
    end = week_start(today)
    weeks = [end - dt.timedelta(weeks=WEEKS - 1 - i) for i in range(WEEKS)]
    apt = [t for t in clean if t["k"] == "apt"]
    rh = [t for t in clean if t["k"] == "rh"]
    apt_r = [r for r in rents if r["k"] == "apt"]
    rh_r = [r for r in rents if r["k"] == "rh"]
    mk = market(rates, rone, weeks, subs, today)
    rent_start = min((r["d"] for r in rents), default=None)
    weekly = mk.get("rone", {})

    gt, gr = defaultdict(list), defaultdict(list)
    for t in apt:
        gt[t["gu"]].append(t)
    for r in apt_r:
        gr[r["gu"]].append(r)

    def item(id_, name, ts, rs, rone_key=None, span=4, **extra):
        it = {"id": id_, "name": name, **extra, **stats(ts, rs, weeks, rent_start, span)}
        s = weekly.get(rone_key) if rone_key else None
        if s:
            it["now"]["rone1"] = round(s[-1] / 100, 5)
            it["now"]["rone12"] = round(math.prod(1 + v / 100 for v in s[-12:]) - 1, 4)
        return it

    region = [item("seoul", "서울", apt, apt_r, "서울")] + [
        item(f"r-{k}", k, [t for g in v for t in gt[g]], [r for g in v for r in gr[g]], sub=" · ".join(v))
        for k, v in REGIONS.items()
    ]
    gu = [item(f"g-{g}", g, gt[g], gr[g], g) for g in GU.values()]
    band = []
    for i, (lo, hi, label) in enumerate(BANDS):
        ts = [t for t in apt if lo * 10000 <= t["price"] < hi * 10000]
        keys = {akey(t) for t in ts}
        band.append(item(f"b-{i}", label, ts, [r for r in apt_r if akey(r) in keys]))
    kind = []
    for grp, cuts, f in (("연식", AGES, lambda t: today.year - t["built"] if t.get("built") else None),
                         ("평형", SIZES, lambda t: t["area"])):
        for i, (lo, hi, label) in enumerate(cuts):
            ok = lambda t: (v := f(t)) is not None and lo <= v <= hi if grp == "연식" else lo < f(t) <= hi  # noqa: E731
            ts = [t for t in apt if ok(t)]
            keys = {akey(t) for t in ts}
            kind.append(item(f"k-{grp}-{i}", label, ts, [r for r in apt_r if akey(r) in keys], group=grp))
    zone = []
    for i, z in enumerate(zones):
        vill = [] if z.get("apts") else [t for t in rh if in_zone(t, z)]
        # 재개발·모아·신통은 빌라 거래로만 본다 (동 전체 아파트는 그 구역 시세가 아님)
        ts = vill or ([t for t in apt if in_zone(t, z)] if z.get("apts") or z.get("jibun") else [])
        if len(ts) < 3:
            continue
        rs = [r for r in (rh_r if vill else apt_r) if in_zone(r, z)]
        extra = {"gu": z["gu"], "type": z["type"], "stage": z.get("stage", 0), "basis": "land" if vill else "area"}
        if z.get("sub"):
            extra["sub"] = z["sub"]
        zone.append(item(f"z-{i}", z["name"], ts, rs, span=13, **extra))

    by = defaultdict(list)
    for t in clean:
        if t["ok"]:
            by[t["id"]].append(t)
    search = []
    for ts in by.values():
        t0 = ts[0]
        villa = t0["k"] == "rh"
        if villa and len(ts) < 2:  # 거래 한 건뿐인 빌라는 더 보여 줄 것이 없음
            continue
        ts.sort(key=lambda t: t["d"], reverse=True)
        half = [t for t in ts if (today - t["d"]).days <= 182] or ts[:3]
        pairs = [t["pair"] for t in half if t["pair"] is not None]
        e = {
            "n": t0["name"], "g": t0["gu"], "d": t0["dong"], "y": t0.get("built") or None,
            "p": round(median([t["ppp"] for t in half])),
            "c": round(median(pairs), 4) if pairs else None,
            "v": sum(1 for t in ts if (today - t["d"]).days <= 365),
            "t": [[t["d"].isoformat(), round(t["land"] if villa and t["land"] > 0 else t["area"], 1), t["floor"],
                   t["price"], round(t["pair"], 4) if t["pair"] is not None else None, int(t["high"])]
                  for t in ts[:4 if villa else 6]],
        }
        if villa:
            e["k"], e["j"] = 1, t0["jibun"]
        search.append(e)
    search.sort(key=lambda x: -x["v"])

    return {
        "search": search,
        "updated": today.isoformat(),
        "sample": sample,
        "weeks": [w.isoformat() for w in weeks],
        "incomplete": INCOMPLETE,
        "stages": STAGES,
        "zoneTypes": ZONE_TYPES,
        "market": mk,
        "tabs": {"region": region, "gu": gu, "band": band, "kind": kind, "zone": zone},
    }


def split_by_boundary(auto, molit, vkey):
    """동 단위로 묶인 재개발 구역을 경계선으로 나눈다. 대표 번지가 들어 있는 경계 = 그 구역."""
    if not SHP.exists():
        return auto
    polys = sources.read_shp(SHP)
    rh = [t for t in molit["trades"] + molit["rents"] if t["k"] == "rh"]
    reps = [{"gu": z["gu"], "dong": z["dong"], "jibun": m["jibun"]}
            for z in auto for m in z.get("members", ()) if m["jibun"]]
    geo = geomod.fill(vkey, [t for t in molit["trades"] if t["k"] == "rh"] + reps)
    if not geo:
        return auto
    at = {}

    def where(t):
        k = geomod.gkey(t)
        if k not in at:
            at[k] = sources.polys_at(polys, *geo[k]) if geo.get(k) else ()
        return at[k]

    for t in rh:
        t["pz"] = where(t)
    out, found = [], {}
    for z in auto:
        if "members" not in z:
            out.append(z)
            continue
        for m in z["members"]:
            for i in where({"gu": z["gu"], "dong": z["dong"], "jibun": m["jibun"]}) if m["jibun"] else ():
                if i not in found or m["date"] > found[i]["date"]:
                    found[i] = {"name": sources.short_zone(m["name"]), "gu": z["gu"], "dong": z["dong"],
                                "type": z["type"], "stage": 1, "poly": i, "date": m["date"],
                                "sub": f"{z['dong']} · {m['name']}"}
    lost = sum(1 for z in auto for m in z.get("members", ())) - len(found)
    print(f"경계 연결: 구역 {len(found)} · 경계 못 찾음 {lost}", flush=True)
    return out + sorted(found.values(), key=lambda z: (z["gu"], z["name"]))


def load_zones(molit, seoul_key, vkey=None):
    manual = json.loads(ZONES.read_text("utf-8")) if ZONES.exists() else []
    auto = []
    if seoul_key:
        dong_gu = defaultdict(set)
        for t in molit["trades"]:
            dong_gu[t["dong"]].add(t["gu"])
        uniq = {d: next(iter(g)) for d, g in dong_gu.items() if len(g) == 1}
        rows = try_source("서울시 정비구역", sources.seoul_upis, seoul_key) or []
        auto = [z for z in sources.upis_zones(rows, uniq) if z["gu"] in GU.values()]
        auto = split_by_boundary(auto, molit, vkey)
    taken = {(z["gu"], z["dong"], z["type"]) for z in manual if not z.get("jibun")}
    return manual + [z for z in auto if z.get("poly") is not None or (z["gu"], z["dong"], z["type"]) not in taken]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", action="store_true")
    args = ap.parse_args()
    today = dt.date.today()
    if args.sample:
        molit, rates, rone, zones, subs = sample_all(today)
    else:
        key = os.environ.get("MOLIT_KEY")
        if not key:
            raise SystemExit("MOLIT_KEY 환경변수가 없습니다. 키 없이 보려면 --sample")
        molit = collect_molit(key, today)
        ek, rk = os.environ.get("ECOS_KEY"), os.environ.get("RONE_KEY")
        rates = try_source("한국은행", collect_rates, ek, today) if ek else None
        rone = try_source("부동산원", collect_rone, rk) if rk else None
        zones = load_zones(molit, os.environ.get("SEOUL_KEY"), os.environ.get("VWORLD_KEY"))
        subs = try_source("청약홈", collect_apply, os.environ.get("APPLY_KEY") or key, today)
    data = build(molit, rates, rone, zones, today, args.sample, subs)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    (OUT.parent / "search.json").write_text(
        json.dumps(data.pop("search"), ensure_ascii=False, separators=(",", ":")), "utf-8")
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), "utf-8")
    print(f"저장: {OUT} · 매매 {len(molit['trades']):,} · 전월세 {len(molit['rents']):,} · 정비구역 {len(data['tabs']['zone'])}")


if __name__ == "__main__":
    main()
