#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""로컬 미리보기 점검 — 정적 웹앱이 data/contests.json 으로 제대로 그려지는지 확인한다.

    python3 -m http.server 8787          # 이 폴더에서
    python3 tests/local_check.py         # 다른 터미널에서

브라우저는 Playwright(Chromium)를 쓴다. 저장소 배포에는 영향이 없다.
"""
import json
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.environ.get("SHOT_DIR", "/workspace/browser")
URL = os.environ.get("SITE_URL", "http://127.0.0.1:8787/")

from playwright.sync_api import sync_playwright  # noqa: E402

ok, fail = [], []


def check(name, cond, detail=""):
    (ok if cond else fail).append(name + ((" — " + str(detail)) if (detail and not cond) else ""))
    print(("  ok   " if cond else "  FAIL ") + name + ((" — " + str(detail)) if not cond else ""))


def main():
    data = json.load(open(os.path.join(BASE, "data", "contests.json"), encoding="utf-8"))
    items = data["items"]
    total = len(items)
    today = sum(1 for it in items if it.get("ed") == "2026-12-08")
    fin = sum(1 for it in items if it.get("f") == "FINANCE")
    src_wv = sum(1 for it in items if it.get("sk") == "wevity")
    sample = next(it for it in items if it.get("ou"))
    os.makedirs(SHOTS, exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch()
        errors, bad_img = [], []
        page = browser.new_page(viewport={"width": 1280, "height": 1000}, locale="ko-KR")
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("response", lambda r: bad_img.append(r.url) if r.request.resource_type == "image" and r.status >= 400 else None)

        page.goto(URL, wait_until="networkidle")
        check("페이지 제목", "공모누리" in page.title(), page.title())
        page.wait_for_selector(".card")
        cards = page.locator("#grid .card")
        check("첫 화면 카드 24장", cards.count() == 24, cards.count())
        check("접수중 통계 = JSON", page.inner_text("#stActive") == str(total),
              (page.inner_text("#stActive"), total))
        check("오늘마감 통계 = JSON", page.inner_text("#stToday") == str(today),
              (page.inner_text("#stToday"), today))
        check("업데이트 표시", page.inner_text("#updated").startswith("업데이트"), page.inner_text("#updated"))
        check("결과 문구", page.inner_text("#resultText") == "공모전 %d건" % total, page.inner_text("#resultText"))

        page.wait_for_timeout(2500)
        loaded = page.evaluate("""() => {
            const imgs = [...document.querySelectorAll('#grid .thumb img')];
            return {n: imgs.length, ok: imgs.filter(i => i.naturalWidth > 0).length};
        }""")
        check("목록 포스터 로드", loaded["ok"] >= max(1, loaded["n"] - 1), loaded)

        # 기간 필터 · 더 보기
        page.click('#periodChips button[data-period="today"]')
        page.wait_for_timeout(200)
        check("오늘 마감 필터", page.inner_text("#resultText") == "공모전 %d건" % today,
              (page.inner_text("#resultText"), today))
        page.click("#clearFilters")
        page.wait_for_timeout(200)
        check("더 보기 버튼 노출", page.locator("#more").is_visible())
        page.click("#more")
        page.wait_for_timeout(300)
        check("더 보기 후 48장", page.locator("#grid .card").count() == 48,
              page.locator("#grid .card").count())

        # 분야 필터
        page.click('#fieldChips button[data-field="FINANCE"]')
        page.wait_for_timeout(200)
        check("금융/경제 필터 건수", page.inner_text("#resultText") == "공모전 %d건" % fin,
              (page.inner_text("#resultText"), fin))
        check("세부 필터 노출", page.locator("#subRow").is_visible())
        subs = page.locator('#subChips button[data-sub]')
        check("세부 칩 5개+전체", subs.count() == 6, subs.count())
        page.screenshot(path=os.path.join(SHOTS, "gm-filter-finance.png"))

        # 출처 필터
        page.click('#fieldChips button[data-field="ALL"]')
        page.click('#sourceChips button[data-source="wevity"]')
        page.wait_for_timeout(200)
        check("위비티 출처 필터", page.inner_text("#resultText") == "공모전 %d건" % src_wv,
              (page.inner_text("#resultText"), src_wv))

        # 검색
        page.click("#clearFilters")
        page.fill("#q", "금융")
        page.wait_for_timeout(400)
        n_fin_q = int(page.inner_text("#resultText").replace("공모전 ", "").replace("건", ""))
        check("검색어로 좁혀짐", 0 < n_fin_q < total, n_fin_q)
        page.click("#clearFilters")
        page.wait_for_timeout(300)

        # 상세 모달
        first = page.locator("#grid .card").first
        first_title = first.locator(".ctitle").inner_text()
        first.click()
        page.wait_for_selector("#modal:not([hidden])")
        check("모달 제목", page.inner_text("#mTitle") == first_title, (page.inner_text("#mTitle"), first_title))
        check("모달 접수기간 행", page.locator(".prop").count() >= 2, page.locator(".prop").count())
        check("모달 ?id= 주소", "id=" in page.url, page.url)
        link = page.locator("#mLink")
        if link.count():
            href = link.get_attribute("href")
            check("원문 링크 href", href.startswith("http"), href)
        else:
            check("원문 링크 또는 없음 표시", page.locator(".mlink").count() == 1)
        check("모달 포스터", page.evaluate("""() => {
            const i = document.querySelector('.mhero img');
            return !i || i.naturalWidth > 0;
        }"""))
        page.screenshot(path=os.path.join(SHOTS, "gm-modal.png"))
        modal_url = page.url
        page.click("#modalX")
        page.wait_for_timeout(200)
        check("모달 닫으면 주소에서 id 제거", "id=" not in page.url, page.url)

        # ?id= 로 바로 열기
        page.goto(URL + "?id=" + sample["id"], wait_until="networkidle")
        page.wait_for_selector("#modal:not([hidden])", timeout=8000)
        check("?id= 딥링크 자동 열림", page.inner_text("#mTitle") == sample["t"],
              (page.inner_text("#mTitle"), sample["t"]))
        page.click("#modalX")

        # 관심
        page.goto(URL, wait_until="networkidle")
        page.wait_for_selector("#grid .card")
        page.locator("#grid .card .star").first.click()
        page.wait_for_timeout(150)
        check("관심 카운트 1", page.inner_text("#stFav") == "1", page.inner_text("#stFav"))
        page.click('#tabs button[data-tab="fav"]')
        page.wait_for_timeout(200)
        check("관심 탭에 1건", page.locator("#favGrid .card").count() == 1, page.locator("#favGrid .card").count())
        page.locator("#favGrid .card .star").first.click()
        page.wait_for_timeout(150)

        # 달력
        page.click('#tabs button[data-tab="cal"]')
        page.wait_for_timeout(300)
        cells = page.locator("#calGrid .cell[data-date]")
        check("달력 날짜 칸", cells.count() >= 28, cells.count())
        check("달력 제목", "2026년 12월" in page.inner_text("#calTitle"), page.inner_text("#calTitle"))
        check("달력 월 마감 합계", "건" in page.inner_text("#calCount"), page.inner_text("#calCount"))
        check("달력 하단 목록", page.locator("#dayList .drow").count() >= 1,
              page.locator("#dayList .drow").count())
        page.locator("#dayList .drow").first.click()
        page.wait_for_selector("#modal:not([hidden])")
        check("달력 목록에서 모달 열림", page.locator("#mTitle").count() == 1)
        page.click("#modalX")
        page.screenshot(path=os.path.join(SHOTS, "gm-calendar.png"), full_page=False)

        page.click('#tabs button[data-tab="list"]')
        page.wait_for_timeout(200)
        page.screenshot(path=os.path.join(SHOTS, "gm-desktop.png"))

        # 모바일
        mobile = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True,
                                  has_touch=True, device_scale_factor=3, locale="ko-KR")
        mobile.goto(URL, wait_until="networkidle")
        mobile.wait_for_selector(".card")
        mobile.screenshot(path=os.path.join(SHOTS, "gm-mobile.png"))
        mobile.locator("#grid .card").first.click()
        mobile.wait_for_selector("#modal:not([hidden])")
        mobile.screenshot(path=os.path.join(SHOTS, "gm-mobile-modal.png"))

        check("콘솔 오류 없음", not errors, errors[:3])
        check("깨진 이미지 요청 없음", not bad_img, bad_img[:3])
        browser.close()

    print("\n통과 %d · 실패 %d" % (len(ok), len(fail)))
    if fail:
        print("실패 항목:")
        for f in fail:
            print("  - " + f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
