"""외부 데이터 출처별 수집기. 모두 표준 라이브러리만 사용."""
import json
import math
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

UA = {"User-Agent": "seoul-housing-dashboard/1.0"}


def get(url, tries=4, timeout=40):
    for a in range(tries):
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout).read()
        except Exception:
            if a == tries - 1:
                raise
            time.sleep(2 + a * 3)


# ───────────── 국토교통부 실거래 (공공데이터포털) ─────────────
MOLIT = {
    "apt": "https://apis.data.go.kr/1613000/RTMSDataSvcAptTrade/getRTMSDataSvcAptTrade",
    "rh": "https://apis.data.go.kr/1613000/RTMSDataSvcRHTrade2/getRTMSDataSvcRHTrade2",
    "apt_rent": "https://apis.data.go.kr/1613000/RTMSDataSvcAptRent/getRTMSDataSvcAptRent",
    "rh_rent": "https://apis.data.go.kr/1613000/RTMSDataSvcRHRent/getRTMSDataSvcRHRent",
}


def molit_month(kind, lawd, ym, key):
    rows, page = [], 1
    skey = key if "%" in key else urllib.parse.quote(key, safe="")
    while True:
        q = urllib.parse.urlencode({"LAWD_CD": lawd, "DEAL_YMD": ym, "numOfRows": 1000, "pageNo": page})
        root = ET.fromstring(get(f"{MOLIT[kind]}?serviceKey={skey}&{q}"))
        code = (root.findtext(".//resultCode") or root.findtext(".//returnReasonCode") or "").strip()
        if code not in ("00", "000"):
            msg = root.findtext(".//resultMsg") or root.findtext(".//returnAuthMsg")
            raise RuntimeError(f"{kind} {lawd} {ym}: {code} {msg}")
        for it in root.findall(".//item"):
            rows.append({c.tag: (c.text or "").strip() for c in it})
        total = int(root.findtext(".//totalCount") or 0)
        if page * 1000 >= total:
            return rows
        page += 1


# ───────────── 한국은행 ECOS ─────────────
def ecos(key, stat, cycle, start, end, item):
    url = f"https://ecos.bok.or.kr/api/StatisticSearch/{key}/json/kr/1/1000/{stat}/{cycle}/{start}/{end}/{item}"
    d = json.loads(get(url))
    rows = d.get("StatisticSearch", {}).get("row")
    if not rows:
        raise RuntimeError(f"ECOS {stat}/{item}: {str(d)[:200]}")
    return [(r["TIME"], float(r["DATA_VALUE"])) for r in rows]


# ───────────── 한국부동산원 R-ONE ─────────────
RONE = "https://www.reb.or.kr/r-one/openapi/"


def rone(path, key, **params):
    q = urllib.parse.urlencode({"KEY": key, "Type": "json", **params})
    d = json.loads(get(f"{RONE}{path}?{q}"))
    blk = d.get(path.split(".")[0])
    if not blk:
        raise RuntimeError(f"R-ONE {path}: {str(d)[:200]}")
    total = blk[0]["head"][0]["list_total_count"]
    rows = blk[1]["row"] if len(blk) > 1 else []
    return total, rows


def rone_tables(key):
    """주간 아파트 매매가격지수·매매수급동향 통계표를 이름으로 찾는다."""
    rows, page = [], 1
    while True:
        total, r = rone("SttsApiTbl.do", key, pIndex=page, pSize=1000)
        rows += r
        if page * 1000 >= total or not r:
            break
        page += 1
    wk = [r for r in rows if "WK" in (r.get("DTACYCLE_CD") or "")]

    def pick(word):
        c = [r for r in wk if word in r["STATBL_NM"]]
        c.sort(key=lambda r: ("아파트" not in r["STATBL_NM"], "전세" in r["STATBL_NM"], len(r["STATBL_NM"])))
        return c[0]["STATBL_ID"] if c else None

    return {"price": pick("매매가격지수"), "supply": pick("매매수급")}


def rone_weekly(key, tbl, targets, n=60):
    """targets: {표시이름: 분류이름(예: '서울', '강남구')} → {표시이름: [(주차, 값)]}"""
    _, items = rone("SttsApiTblItm.do", key, STATBL_ID=tbl, pIndex=1, pSize=1000)
    cls, itm = {}, None
    for r in items:
        if r.get("ITM_TAG") == "분류":
            full = r.get("ITM_FULLNM") or r["ITM_NM"]
            for label, nm in targets.items():
                if r["ITM_NM"] == nm and "서울" in full and label not in cls:
                    cls[label] = r["ITM_ID"]
        elif itm is None:
            itm = r["ITM_ID"]
    out = {}
    for label, cid in cls.items():
        base = dict(STATBL_ID=tbl, DTACYCLE_CD="WK", CLS_ID=cid, ITM_ID=itm)
        total, _ = rone("SttsApiTblData.do", key, pIndex=1, pSize=1, **base)
        last = max(1, math.ceil(total / n))
        rows = []
        for p in {max(1, last - 1), last}:
            rows += rone("SttsApiTblData.do", key, pIndex=p, pSize=n, **base)[1]
        rows.sort(key=lambda r: r["WRTTIME_IDTFR_ID"])
        out[label] = [(r["WRTTIME_IDTFR_ID"], float(r["DTA_VAL"])) for r in rows[-n:] if r["DTA_VAL"] is not None]
    return out


# ───────────── 서울 열린데이터광장: 도시계획 정비구역 ─────────────
def seoul_upis(key):
    rows, start = [], 1
    while True:
        d = json.loads(get(f"http://openapi.seoul.go.kr:8088/{key}/json/upisRebuild/{start}/{start + 999}/"))
        blk = d.get("upisRebuild")
        if not blk:
            break
        rows += blk["row"]
        start += 1000
        if start > blk["list_total_count"]:
            break
    return rows


def upis_zones(rows, dong_gu, since=2015):
    """정비구역 결정 이력 → 살아 있는 재개발·재건축 구역을 (구, 동, 유형)으로 묶는다."""
    latest = {}
    for r in rows:
        name = (r.get("RGN_NM") or "").strip()
        if not name:
            continue
        date = re.sub(r"\D", "", r.get("DCSN_ANCMNT_MNG_CD", ""))[5:13]
        if name not in latest or date > latest[name][0]:
            latest[name] = (date, r)
    groups, singles = {}, []
    for name, (date, r) in latest.items():
        if not date or int(date[:4]) < since or re.search("해제|폐지|실효", r.get("RPT_TYPE", "")):
            continue
        kind = r.get("SCLSF", "")
        t = "재건축" if "재건축" in kind else "재개발" if re.search("재개발|도시환경|재정비", kind) else None
        if not t:
            continue
        toks = (r.get("PSTN_NM") or "").split()
        gu = next((x[:-1] if x != "중구" else "중구" for x in toks if x.endswith("구") and len(x) <= 4), None)
        dong = None
        for x in toks:
            x = re.sub(r"\(.*$", "", x)
            if re.fullmatch(r"[가-힣]+\d*가", x):  # 충무로3가 (법정동 그대로)
                dong = x
                break
            if re.fullmatch(r"[가-힣]+\d*동", x):  # 상계1동 → 상계동
                dong = re.sub(r"\d+동$", "동", x)
                break
        if not dong:
            continue
        gu = gu or dong_gu.get(dong)
        if not gu:
            continue
        if t == "재건축":  # 단지 단위: 구역명에서 단지명 추출
            apts = apt_names(name)
            if apts and not any(s["dong"] == dong and s["apts"] == apts for s in singles):
                singles.append({"name": apts[0] if len(apts) == 1 else name[:20], "gu": gu, "dong": dong,
                                "type": t, "stage": 1, "apts": apts, "sub": dong})
            continue
        g = groups.setdefault((gu, dong, t), {"names": [], "date": date, "members": []})
        g["names"].append(name)
        g["date"] = max(g["date"], date)
        jb = re.search(r"(산\s*)?(\d+(?:-\d+)?)\s*(?:번지|일대|일원|외|$)", (r.get("PSTN_NM") or "").split(dong[:-1])[-1])
        g["members"].append({"name": name, "date": date,
                             "jibun": (("산" if jb.group(1) else "") + jb.group(2)) if jb else None})
    return singles + [
        {"name": f"{dong} 일대", "gu": gu, "dong": dong, "type": t, "stage": 1,
         "sub": " · ".join(sorted(v["names"])[:4]), "members": v["members"]}
        for (gu, dong, t), v in sorted(groups.items())
    ]


def short_zone(name):
    """'상도15구역 주택정비형 재개발구역' → '상도15구역'"""
    s = re.sub(GU_PREFIX, "", name.strip())
    s = re.sub(r"\s*\(.*$", "", s)
    s = re.sub(r"\s*(주택정비형|도시정비형|주택|도시환경)?\s*(공공)?\s*(재개발|정비).*$|\s*재정비촉진.*$", "", s).strip()
    return s if len(s) >= 2 else name.strip()


GU_PREFIX = r"^(서울(특별)?시)?\s*[가-힣]{1,3}구\s+"


def apt_names(zone):
    """'강남구 대치쌍용2차아파트 주택재건축사업' → ['대치쌍용2차'], '개포 통합(경남, 우성3차 아파트)' → ['경남','우성3차']"""
    s = re.sub(GU_PREFIX, "", zone.strip())
    inner = re.search(r"\(([^)]*)\)", s)
    parts = re.split(r"[,·]", inner.group(1)) if inner and "," in inner.group(1) else [re.sub(r"\(.*?\)", "", s)]
    out = []
    for p in parts:
        p = re.sub(r"(아파트|맨션|APT|apt).*$", "", p)
        p = re.sub(r"(주택)?재건축.*$|정비.*$|특별계획.*$|지구.*$|구역.*$", "", p)
        p = norm_apt(p)
        if len(p) >= 2 and not re.fullmatch(r"[\d\-]+(번지)?", p):
            out.append(p)
    return out


def norm_apt(s):
    return re.sub(r"[\s()\[\]·,.\-]|아파트|APT", "", s or "")


# ───────────── 한국부동산원 청약홈 (공공데이터포털, odcloud) ─────────────
APPLY = "https://api.odcloud.kr/api/"


def odcloud(path, key, cond=None, per=500, limit=20):
    rows, page = [], 1
    skey = key if "%" in key else urllib.parse.quote(key, safe="")
    while page <= limit:
        q = {"page": page, "perPage": per, **{f"cond[{k}]": v for k, v in (cond or {}).items()}}
        d = json.loads(get(f"{APPLY}{path}?serviceKey={skey}&{urllib.parse.urlencode(q)}"))
        if "data" not in d:
            raise RuntimeError(f"청약홈 {path}: {str(d)[:200]}")
        rows += d["data"]
        if page * per >= d.get("matchCount", d.get("totalCount", 0)) or not d["data"]:
            break
        page += 1
    return rows


def applyhome(key, since):
    """서울 아파트 분양 공고 + 1순위 경쟁률. since: 'YYYY-MM-DD'"""
    notices = odcloud("ApplyhomeInfoDetailSvc/v1/getAPTLttotPblancDetail", key, {
        "SUBSCRPT_AREA_CODE_NM::EQ": "서울", "RCRIT_PBLANC_DE::GTE": since})
    out = []
    for n in notices:
        hm = n.get("HOUSE_MANAGE_NO")
        try:
            rows = odcloud("ApplyhomeInfoCmpetRtSvc/v1/getAPTLttotPblancCmpet", key,
                           {"HOUSE_MANAGE_NO::EQ": hm}, per=200, limit=3)
        except Exception:
            rows = []
        first = [r for r in rows if str(r.get("SUBSCRPT_RANK_CODE", "1")) == "1"]
        sup = {}
        for r in first:  # 주택형별 공급수는 해당지역·기타지역 행에 중복으로 나온다
            sup[r.get("HOUSE_TY")] = int(fnum0(r.get("SUPLY_HSHLDCO")))
        req = sum(int(fnum0(r.get("REQ_CNT"))) for r in first)
        out.append({
            "name": n.get("HOUSE_NM", ""), "addr": n.get("HSSPLY_ADRES", ""),
            "date": n.get("RCRIT_PBLANC_DE", ""), "units": int(fnum0(n.get("TOT_SUPLY_HSHLDCO"))),
            "move": re.sub(r"\D", "", str(n.get("MVN_PREARNGE_YM", "")))[:6],
            "supply": sum(sup.values()), "req": req,
        })
    return out


def fnum0(v):
    try:
        return float(str(v).replace(",", "").strip() or 0)
    except ValueError:
        return 0.0


# ───────────── 브이월드: 지번 주소 → 좌표 (WGS84) ─────────────
def geocode(key, gu, dong, jibun):
    """(경도, 위도) 또는 None"""
    addr = f"서울특별시 {gu if gu.endswith('구') else gu + '구'} {dong} {jibun}"
    q = urllib.parse.urlencode({"service": "address", "request": "getcoord", "version": "2.0", "crs": "epsg:4326",
                                "type": "parcel", "refine": "false", "simple": "true", "format": "json",
                                "address": addr, "key": key})
    d = json.loads(get(f"https://api.vworld.kr/req/address?{q}"))["response"]
    if d.get("status") != "OK":
        if d.get("status") == "NOT_FOUND":
            return None
        raise RuntimeError(f"브이월드 {addr}: {str(d)[:200]}")
    p = d["result"]["point"]
    return round(float(p["x"]), 6), round(float(p["y"]), 6)


# ───────────── 정비구역 경계 (국토교통부 연속주제도 UD602, EPSG:5186) ─────────────
def read_shp(path):
    """폴리곤 shp → [(xmin, ymin, xmax, ymax, [ring, ...])]. ring = [(x, y), ...]"""
    import struct
    b = open(path, "rb").read()
    out, o = [], 100
    while o < len(b):
        n = struct.unpack(">i", b[o + 4:o + 8])[0] * 2
        rec = b[o + 8:o + 8 + n]
        o += 8 + n
        if struct.unpack("<i", rec[:4])[0] != 5:
            out.append(None)
            continue
        box = struct.unpack("<4d", rec[4:36])
        parts, npts = struct.unpack("<2i", rec[36:44])
        idx = list(struct.unpack(f"<{parts}i", rec[44:44 + 4 * parts])) + [npts]
        pts = struct.unpack(f"<{npts * 2}d", rec[44 + 4 * parts:44 + 4 * parts + 16 * npts])
        rings = [[(pts[2 * k], pts[2 * k + 1]) for k in range(idx[i], idx[i + 1])] for i in range(parts)]
        out.append((*box, rings))
    return out


def tm5186(lon, lat):
    """WGS84 경위도 → 중부원점(EPSG:5186) 평면좌표"""
    a, f = 6378137.0, 1 / 298.257222101
    e2 = 2 * f - f * f
    ep2 = e2 / (1 - e2)
    phi, lam, phi0, lam0 = map(math.radians, (lat, lon, 38.0, 127.0))

    def m(p):
        return a * ((1 - e2 / 4 - 3 * e2 ** 2 / 64 - 5 * e2 ** 3 / 256) * p
                    - (3 * e2 / 8 + 3 * e2 ** 2 / 32 + 45 * e2 ** 3 / 1024) * math.sin(2 * p)
                    + (15 * e2 ** 2 / 256 + 45 * e2 ** 3 / 1024) * math.sin(4 * p)
                    - (35 * e2 ** 3 / 3072) * math.sin(6 * p))

    n = a / math.sqrt(1 - e2 * math.sin(phi) ** 2)
    t, c, aa = math.tan(phi) ** 2, ep2 * math.cos(phi) ** 2, (lam - lam0) * math.cos(phi)
    x = 200000 + n * (aa + (1 - t + c) * aa ** 3 / 6 + (5 - 18 * t + t * t + 72 * c - 58 * ep2) * aa ** 5 / 120)
    y = 600000 + m(phi) - m(phi0) + n * math.tan(phi) * (
        aa ** 2 / 2 + (5 - t + 9 * c + 4 * c * c) * aa ** 4 / 24 + (61 - 58 * t + t * t + 600 * c - 330 * ep2) * aa ** 6 / 720)
    return x, y


def inside(x, y, rings):
    hit = False
    for r in rings:
        j = len(r) - 1
        for i in range(len(r)):
            (xi, yi), (xj, yj) = r[i], r[j]
            if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
                hit = not hit
            j = i
    return hit


def polys_at(polys, lon, lat):
    x, y = tm5186(lon, lat)
    return [i for i, p in enumerate(polys) if p and p[0] <= x <= p[2] and p[1] <= y <= p[3] and inside(x, y, p[4])]
