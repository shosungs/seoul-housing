"""빌라 거래 지번 → 좌표 캐시 (data/geo.json). 새 주소만 브이월드에 묻는다."""
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sources  # noqa: E402

GEO = Path(__file__).resolve().parent.parent / "data" / "geo.json"


def gkey(t):
    return f"{t['gu']}|{t['dong']}|{t['jibun']}"


def load():
    return json.loads(GEO.read_text("utf-8")) if GEO.exists() else {}


def fill(key, trades, limit=30000):
    """trades 중 좌표 없는 주소를 채워 캐시에 저장하고 전체 캐시를 돌려준다. 못 찾은 주소는 null."""
    geo = load()
    todo = sorted({gkey(t) for t in trades if t["jibun"]} - geo.keys())[:limit]
    if not todo or not key:
        return geo

    def one(k):
        try:
            return k, sources.geocode(key, *k.split("|"))
        except Exception as e:  # 일시 오류는 다음 실행 때 다시 시도
            return k, e

    fails = 0
    with ThreadPoolExecutor(8) as ex:
        for i, (k, v) in enumerate(ex.map(one, todo), 1):
            if isinstance(v, Exception):
                fails += 1
                if fails <= 3:
                    print(f"[좌표 실패] {k}: {v}", file=sys.stderr)
            else:
                geo[k] = v
            if i % 2000 == 0:
                print(f"좌표 {i:,}/{len(todo):,}", flush=True)
    GEO.write_text(json.dumps(geo, ensure_ascii=False, separators=(",", ":")), "utf-8")
    print(f"좌표: 새로 {len(todo) - fails:,} · 실패 {fails:,} · 전체 {len(geo):,}", flush=True)
    return geo


if __name__ == "__main__":
    import glob
    import os
    rows = []
    for f in glob.glob(str(GEO.parent / "cache" / "rh" / "*.json")):
        rows += json.loads(Path(f).read_text("utf-8"))
    fill(os.environ["VWORLD_KEY"], rows)
