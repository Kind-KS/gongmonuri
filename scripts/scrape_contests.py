#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""공모누리 정적 데이터 수집기.

위비티 · 콘테스트코리아 · 씽굿 · 슈퍼루키 · 금융위원회 · 금융감독원 · 한국금융연수원에서
접수중인 공모전을 모아 `data/contests.json` 한 파일로 만든다.
웹사이트(`index.html`)는 이 파일만 fetch 해서 그리므로 서버·DB·API 키가 필요 없다.

    python3 scripts/scrape_contests.py                # 전체 수집 후 data/contests.json 갱신
    python3 scripts/scrape_contests.py --sources contestkorea,thinkgood
    python3 scripts/scrape_contests.py --no-enrich --pages 1   # 빠른 확인용
    python3 scripts/scrape_contests.py --out /tmp/t.json --keep-days 45

이전 실행에서 받아 둔 공고는 마감일이 지나기 전까지 지우지 않고 합쳐 둔다
(목록 페이지에서 잠깐 빠져도 사이트에서 사라지지 않게).
개인정보·API 키·비밀번호는 쓰지 않는다. 표준 라이브러리 + requests 만 쓴다.
"""
import argparse
import datetime
import json
import os
import sys
import time

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(BASE_DIR)
sys.path.insert(0, BASE_DIR)

import crawler  # noqa: E402  (같은 폴더의 수집기)

KST = crawler.KST
DEFAULT_OUT = os.path.join(ROOT_DIR, "data", "contests.json")

# 수집 순서: 중복 제거에서 먼저 들어온 쪽이 대표가 된다(상세가 잘 채워지는 곳을 앞에).
SOURCE_ORDER = list(crawler.SOURCE_PRIORITY)
DEFAULT_PAGES = {"contestkorea": 3, "thinkgood": 3, "wevity": 4, "superookie": 3}

# 짧은 키(data/contests.json)에서 중복 항목의 값을 옮길 때 보는 칸
STATIC_FIELDS = {"organizer": ("o",), "target": ("x",), "award": ("aw",),
                 "summary": ("sm",), "image_url": ("img",), "officialUrl": ("ou",),
                 "source_url": ("u",)}


def today():
    return datetime.datetime.now(KST).date()


def parse_iso(s):
    try:
        return datetime.date.fromisoformat(str(s)[:10])
    except Exception:                       # noqa: BLE001
        return None


def cut(v, n):
    if v is None:
        return None
    v = " ".join(str(v).split())
    if not v:
        return None
    return v if len(v) <= n else v[:n].rstrip()


def secure_url(raw):
    """이미지는 https 로만 남긴다(https 사이트에서 http 이미지는 차단된다)."""
    if not raw:
        return None
    u = str(raw).strip()
    if u.startswith("//"):
        u = "https:" + u
    if u.startswith("http://"):
        u = "https://" + u[7:]
    return u if u.startswith("https://") else None


def to_static(item, first_seen=None):
    """수집기 항목(DB 열 이름) → 사이트가 쓰는 짧은 키."""
    return {
        "id": item["id"],
        "t": cut(item.get("title"), 300),
        "o": cut(item.get("organizer"), 80),
        "sk": item.get("source_key"),
        "sn": item.get("source_name"),
        "f": item.get("field") or "ETC",
        "sf": item.get("sub"),
        "sd": item.get("start"),
        "ed": item.get("end"),
        "st": cut(item.get("status"), 20),
        "u": item.get("source_url"),
        "ou": item.get("officialUrl") or item.get("official_url"),
        "img": secure_url(item.get("image_url")),
        "x": cut(crawler.tidy_list(item.get("target")), 200),
        "aw": cut(item.get("award"), 160),
        "sm": cut(item.get("summary"), crawler.SUMMARY_MAX),
        "fs": first_seen or today().isoformat(),
    }


def load_previous(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return []
    except Exception as e:                  # noqa: BLE001
        print("[warn] 이전 데이터를 읽지 못했습니다: %r" % (e,), flush=True)
        return []
    items = data.get("items") if isinstance(data, dict) else None
    return scrub(items or [])


def scrub(items):
    """예전 수집분에 섞여 들어간 문자열 'None'/'null' 같은 빈 값을 지운다."""
    for it in items:
        if not isinstance(it, dict):
            continue
        for k in ("t", "o", "x", "aw", "sm", "ou", "img", "sd", "ed", "st", "u"):
            v = it.get(k)
            if isinstance(v, str):
                v = v.strip()
                if not v or v.lower() in crawler.EMPTY_TEXT:
                    it[k] = None
    return items


def keep_item(it, today_iso, keep_days):
    """마감이 지난 공고는 빼고, 마감일이 없는 공고는 처음 본 날부터 keep_days 동안만 둔다."""
    ed = parse_iso(it.get("ed"))
    if ed:
        return ed.isoformat() >= today_iso
    fs = parse_iso(it.get("fs"))
    if not fs:
        return False
    return (today().toordinal() - fs.toordinal()) <= keep_days


def _filled(it):
    """상세 칸이 얼마나 채워졌는지 — 같은 공모전이면 더 채워진 쪽을 남긴다."""
    return sum(1 for k in ("o", "ou", "img", "x", "aw", "sm") if it.get(k))


def absorb_static(target, other):
    """버릴 중복 공고에만 있는 값으로 남길 공고의 빈 칸을 채운다(짧은 키)."""
    crawler.absorb_fields(target, other, aliases=STATIC_FIELDS, start_key="sd", end_key="ed")
    if other.get("fs") and (not target.get("fs") or other["fs"] < target["fs"]):
        target["fs"] = other["fs"]                 # 처음 본 날은 이른 쪽
    if other.get("ea") and (not target.get("ea") or other["ea"] > target["ea"]):
        target["ea"] = other["ea"]                 # 상세 보강은 최근 시도 기준
    tries = max(int(target.get("et") or 0), int(other.get("et") or 0))
    if tries:
        target["et"] = tries
    return target


def merge(previous, fresh, keep_days):
    """새로 수집한 것 우선, 이전 데이터는 빈 칸만 채우고 마감 전까지 유지.

    마지막에 같은 공모전이 사이트만 바뀐 채 두 번 들어온 것을 한 건으로 합친다
    (제목·공식 주소가 같거나, 마감이 같고 제목 알맹이가 같은 경우).
    """
    by_id = {}
    for it in previous:
        if isinstance(it, dict) and it.get("id"):
            by_id[it["id"]] = dict(it)
    for it in fresh:
        old = by_id.get(it["id"])
        if old:
            for key in ("o", "u", "ou", "img", "x", "aw", "sm", "sd", "ed", "ea", "et"):
                if not it.get(key) and old.get(key):
                    it[key] = old[key]
            it["fs"] = old.get("fs") or it["fs"]
        by_id[it["id"]] = it

    today_iso = today().isoformat()
    items = [it for it in by_id.values() if keep_item(it, today_iso, keep_days)]
    items.sort(key=lambda x: (x.get("ed") or "9999-12-31", x.get("t") or ""))

    # 같은 공모전이 사이트만 바뀐 채 두 번 들어오는 경우를 한 건으로 걸러 낸다
    kept, merged = crawler.dedupe_items(
        items,
        view=crawler.static_view,
        rank=lambda it: (crawler.source_rank(it.get("sk")), -_filled(it)),
        absorb=absorb_static,
        label=lambda it: it.get("id"),
    )
    if merged:
        print("같은 공모전 %d건을 한 건으로 합쳤습니다" % len(merged), flush=True)
    kept.sort(key=lambda x: (x.get("ed") or "9999-12-31", x.get("t") or ""))
    return kept


def build_payload(items):
    counts = {}
    for it in items:
        key = it.get("sk") or "etc"
        row = counts.setdefault(key, {"key": key, "name": it.get("sn") or crawler.SOURCE_NAMES.get(key, key),
                                      "count": 0})
        row["count"] += 1
    sources = sorted(counts.values(), key=lambda s: -s["count"])
    return {
        "generated": datetime.datetime.now(KST).strftime("%Y-%m-%d %H:%M"),
        "total": len(items),
        "sources": sources,
        "items": items,
    }


def apply_patch(it, patch):
    """상세 페이지에서 읽은 값을 정적 항목의 빈 칸에만 채운다."""
    if not patch:
        return False
    changed = False
    if not it.get("o") and patch.get("organizer"):
        it["o"] = cut(patch["organizer"], 80); changed = True
    if not it.get("x") and patch.get("target"):
        it["x"] = cut(patch["target"], 200); changed = True
    if not it.get("aw") and patch.get("award"):
        it["aw"] = cut(patch["award"], 160); changed = True
    sm = cut(patch.get("summary"), crawler.SUMMARY_MAX)
    if sm and (not it.get("sm") or len(sm) > len(it["sm"]) + 10):
        it["sm"] = sm; changed = True
    if not it.get("img") and patch.get("image_url"):
        it["img"] = secure_url(patch["image_url"]); changed = True
    if not it.get("ou") and patch.get("officialUrl"):
        it["ou"] = patch["officialUrl"]; changed = True
    if patch.get("start") and not it.get("sd"):
        it["sd"] = patch["start"]; changed = True
    if patch.get("end") and patch["end"] != it.get("ed"):
        it["ed"] = patch["end"]; changed = True
    return changed


DETAIL_KEYS = ("sm", "x", "aw", "img")


def missing_detail(it):
    return [k for k in DETAIL_KEYS if not it.get(k)]


def attempt_enrich(items, limit):
    """상세(본문·대상·시상·포스터)가 덜 채워진 공고만 상세 페이지를 열어 채운다.

    하루 한 번만 시도하고, 상세 본문(sm)이 들어온 뒤에도 부가 항목이 비어 있으면
    몇 번 더 시도하되 같은 공고를 계속 붙잡지 않는다(et 횟수 제한).
    """
    done = 0
    today_iso = today().isoformat()
    for it in items:
        if done >= limit:
            break
        sk = it.get("sk")
        if sk not in crawler.ENRICHERS:
            continue
        if it.get("ea") == today_iso:
            continue
        missing = missing_detail(it)
        if not missing and it.get("ou"):
            continue
        tries = int(it.get("et") or 0)
        if it.get("sm") and tries >= 3:
            continue                      # 본문은 있는데 대상·시상만 비어 있는 공고는 3회에서 멈춘다
        patch = crawler.enrich_item({"source_key": sk, "source_url": it.get("u"),
                                     "id": it.get("id"), "title": it.get("t")})
        apply_patch(it, patch)
        it["ea"] = today_iso
        it["et"] = tries + 1
        done += 1
        time.sleep(0.2)
    return done


def write_payload(payload, path):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    head = ["{",
            ' "generated": %s,' % json.dumps(payload["generated"], ensure_ascii=False),
            ' "total": %d,' % payload["total"],
            ' "sources": %s,' % json.dumps(payload["sources"], ensure_ascii=False),
            ' "items": [']
    body = ",\n  ".join(json.dumps(it, ensure_ascii=False, separators=(",", ":")) for it in payload["items"])
    text = "\n".join(head) + ("\n  " + body if body else "") + "\n ]\n}\n"
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def main(argv=None):
    ap = argparse.ArgumentParser(description="공모누리 공모전 수집 → data/contests.json")
    ap.add_argument("--out", default=DEFAULT_OUT, help="출력 JSON 경로")
    ap.add_argument("--sources", default="", help="쉼표로 구분한 소스 키(기본: 전체)")
    ap.add_argument("--pages", type=int, default=0, help="소스당 목록 페이지 수(기본: 소스별 3~4)")
    ap.add_argument("--no-enrich", action="store_true", help="상세 페이지 보강 생략")
    ap.add_argument("--enrich-only", action="store_true",
                    help="수집 없이 기존 data/contests.json 의 빈 상세만 채운다")
    ap.add_argument("--enrich-limit", type=int, default=300, help="한 번에 상세 보강할 최대 건수")
    ap.add_argument("--keep-days", type=int, default=45, help="마감일 없는 공고를 유지할 일수")
    ap.add_argument("--report", default="", help="수집 결과 요약을 JSON 으로 남길 경로")
    args = ap.parse_args(argv)

    keys = [k.strip() for k in args.sources.split(",") if k.strip()] or SOURCE_ORDER
    unknown = [k for k in keys if k not in crawler.SOURCE_NAMES]
    if unknown:
        ap.error("알 수 없는 소스: %s" % ", ".join(unknown))

    if args.enrich_only:
        items = load_previous(args.out)
        if not items:
            print("[warn] %s 에 채울 자료가 없습니다" % args.out, flush=True)
            return 1
        started = time.time()
        done = 0 if args.no_enrich else attempt_enrich(items, args.enrich_limit)
        payload = build_payload(items)
        write_payload(payload, args.out)
        print("상세 보강 %d건 · 저장 %s — 접수중 %d건 / %.1f초"
              % (done, args.out, payload["total"], time.time() - started), flush=True)
        return 0

    started = time.time()
    pool, report = [], []
    for key in keys:
        pages = args.pages or DEFAULT_PAGES.get(key, 2)
        items, rep = crawler.collect_source(key, pages=pages, search=True, detail=True)
        rep["items"] = len(items)
        pool.extend(items)
        report.append(rep)

    # 사이트만 바뀐 같은 공모전은 한 건으로 모은다(소스 순서가 앞인 쪽이 대표)
    kept, merged = crawler.dedupe_items(
        pool,
        view=crawler.item_view,
        rank=lambda it: (crawler.source_rank(it.get("source_key")), -crawler.item_filled(it)),
        absorb=crawler.absorb_fields,
        label=lambda it: it.get("id"),
    )
    counts = {}
    for it in kept:
        counts[it.get("source_key")] = counts.get(it.get("source_key"), 0) + 1
    for rep in report:
        rep["added"] = counts.get(rep.get("source"), 0)
        print("수집 %-12s %3d건(중복 제외 후 %3d건) %5.1fs%s"
              % (crawler.SOURCE_NAMES.get(rep["source"], rep["source"]), rep["items"],
                 rep["added"], rep.get("elapsed") or 0,
                 (" / " + rep["error"]) if rep.get("error") else ""), flush=True)
    if merged:
        print("사이트만 바뀐 같은 공모전 %d건을 한 건으로 합쳤습니다" % len(merged), flush=True)

    fresh = kept

    # 상세 보강으로 주최·기간이 바뀌었을 수 있어 분류를 다시 계산한다
    for it in fresh:
        it["field"] = crawler.classify_field(it["title"], it.get("category_text"), it.get("organizer"))
        it["sub"] = (crawler.classify_finance_sub(it["title"], it.get("organizer"), it.get("target"),
                                                  it.get("summary"))
                     if it["field"] == "FINANCE" else None)

    previous = load_previous(args.out)
    static_items = [to_static(it) for it in fresh]
    items = merge(previous, static_items, args.keep_days)
    done = 0 if args.no_enrich else attempt_enrich(items, args.enrich_limit)
    if done:
        print("상세 보강 %d건" % done, flush=True)
    payload = build_payload(items)
    write_payload(payload, args.out)

    elapsed = round(time.time() - started, 1)
    print("저장 %s — 접수중 %d건 / %d초 (이전 %d건)" % (args.out, payload["total"], elapsed, len(previous)),
          flush=True)
    for src in payload["sources"]:
        print("  - %-14s %3d건" % (src["name"], src["count"]), flush=True)
    if args.report:
        with open(args.report, "w", encoding="utf-8") as f:
            json.dump({"generated": payload["generated"], "total": payload["total"],
                       "elapsed": elapsed, "sources": payload["sources"], "report": report},
                      f, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
