#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""로컬 점검 — ① 중복 제거 규칙(서버 없이) ② 정적 웹앱이 data/contests.json 으로 그려지는지.

    python3 tests/local_check.py --dedupe-only   # 중복 제거 규칙만(서버·브라우저 불필요)
    python3 -m http.server 8787                  # 이 폴더에서
    python3 tests/local_check.py                 # 중복 규칙 + 화면 점검

화면 점검은 Playwright(Chromium)를 쓴다. 저장소 배포에는 영향이 없다.
"""
import datetime
import json
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.environ.get("SHOT_DIR", "/workspace/browser")
URL = os.environ.get("SITE_URL", "http://127.0.0.1:8787/")

sys.path.insert(0, os.path.join(BASE, "scripts"))
import crawler  # noqa: E402  (같은 저장소의 수집기)

ok, fail = [], []


def check(name, cond, detail=""):
    (ok if cond else fail).append(name + ((" — " + str(detail)) if (detail and not cond) else ""))
    print(("  ok   " if cond else "  FAIL ") + name + ((" — " + str(detail)) if not cond else ""))


def rec(title, ed=None, ou=None, org=None, sk="contestkorea", **extra):
    """data/contests.json 과 같은 짧은 키 항목."""
    it = {"id": sk + ":" + str(abs(hash(title)) % 10 ** 8), "t": title, "ed": ed,
          "ou": ou, "o": org, "sk": sk}
    it.update(extra)
    return it


def same(a, b):
    """같은 공모전인가(제목·마감·공식주소·주최)."""
    return crawler.same_contest(crawler.static_view(a), crawler.static_view(b))


# ---------------------------------------------------------------------------
# ① 중복 제거 규칙
# ---------------------------------------------------------------------------

# 사이트만 바뀐 같은 공모전 — 합쳐져야 한다
DUPLICATES = [
    # 공식 주소가 같은 경우(영문·국문 제목, 부제가 붙은 경우)
    ("LOTTE Design Challenge 2027", "2027-02-03", "https://www.lottedesignchallenge.com/", "롯데지주",
     "롯데 디자인 챌린지 2027", "2027-02-03", "https://www.lottedesignchallenge.com/", "롯데지주"),
    ("롯데 디자인 챌린지 2027", "2027-02-03", "https://www.lottedesignchallenge.com/", "롯데지주",
     "롯데 디자인 챌린지 2027 대학생 공모전", "2027-02-03", "https://www.lottedesignchallenge.com/", "롯데지주"),
    ("뉴테이크 AI 영상 공모전", "2027-01-05", "https://aikive.com/event/801d4e8cf26949ddba0ed968517f1e05", None,
     "뉴테이크 AI 영상 공모전 - NEW TAKE ON AI", "2027-01-06", "https://aikive.com/event/801d4e8cf26949ddba0ed968517f1e05", None),
    ("2026 자뎅 까페모리 숏폼 공모전", "2026-12-27", "http://www.jardin.co.kr/main/", None,
     "[자뎅] 2026 까페모리 대학생 말차 숏폼 영상 공모전", "2026-12-28", "http://www.jardin.co.kr/main/", None),
    ("「우리 동네 무명(無名) 공간」 명칭 아이디어 공모", "2026-12-14", "https://www.gp.go.kr/portal/selectGosiData.do?key=2148&not_ancmt_mgt_no=57702", None,
     "우리 동네 무명(無名) 공간 명칭 공모", "2026-12-14", "http://www.gp.go.kr/portal/selectGosiData.do?key=2148&not_ancmt_mgt_no=57702", None),
    ("YBM 부스터 AI영상 공모전", "2026-12-20", "https://www.ybmbooksam.com/html/event/booster_ai_2027/index.html?eventSeq=10116", None,
     "수능 영어 부스터 AI영상 공모전", "2026-12-20", "http://www.ybmbooksam.com/html/event/booster_ai_2027/index.html?eventSeq=10116", None),
    # 제목 뼈대가 같은 경우(연도·회차·'참가자 모집'·'개최'·띄어쓰기만 다름)
    ("2026 경기도한의사회 한의약 컨텐츠 공모전", "2026-12-18", None, None,
     "경기도한의사회 한의약 콘텐츠 공모전 2026", "2026-12-18", "https://forms.gle/pwyevrwCoSeYQP2A9", None),
    ("제 2회 모두의 보스 온라인 가요제 개최!!", "2026-12-26", "https://cafe.naver.com/f-e/cafes/30830609/articles/1906", None,
     "제 2회 모두의 보스 온라인 가요제 모집", "2026-12-26", None, None),
    ("통합 진에어 항공기 디자인 & 음원 공모전", "2026-12-31", "http://www.jinair.com/promotion/eventView?evntSeq=15806", None,
     "통합 진에어 항공기 디자인·음원 공모전 2026", "2026-12-31", "https://www.jinair.com/", None),
    ("달리 그림책 동화책 공모전 2026", "2026-12-31", "https://www.instagram.com/dahli_books/", None,
     "제2회 달리 그림책&동화책 공모전", "2026-12-31", "http://tr.ee/1piZUvVYXa", None),
    ("2026-2027 전국건축작품자랑 공모전", "2026-12-31", "http://koreanarch.com/competition", "감도",
     "전국건축작품자랑 공모전 2026-2027", "2027-01-27", "https://koreanarch.com/", "전건작"),
    ("한중일 사진 공모전", "2027-01-04", "http://tcs-asia.org/ko/board/upcoming_view.php?idx=165", None,
     "한중일 사진공모전 참가자 모집", "2027-01-04", "https://forms.cloud.microsoft/r/zVtCrVLXNz", None),
    # 덧붙은 주최·부제·괄호를 걷어 내면 같은 제목
    ("제6회 하나금융그룹 발달장애인 미술공모전 <하나아트버스>", "2027-01-24", "https://springshine.co.kr/", None,
     "제6회 하나금융그룹 하나아트버스 발달장애인 미술공모전", "2027-01-25", "https://springshine.co.kr/notice/?idx=175763222", None),
    ("(18만원-돈의 설계자 시즌1) 웹툰 캐릭터 & 네이밍 공모전", "2027-02-25", "http://slssp.co.kr/contest", None,
     "웹툰캐릭터 & 네이밍 공모전 (18만원-돈의 설계자 시즌1)", "2027-02-25", "http://slssp.co.kr", None),
    ("(18만원-돈의 설계자 시즌1) 웹툰 캐릭터 & 네이밍 공모전", "2027-02-25", "http://slssp.co.kr/contest", None,
     "(18만원-돈의 설계자 시즌1)을 위한 캐릭터 및 네이밍 공모전 (참가비 있음)", "2027-02-26", "https://slssp.co.kr/contest", None),
    ("‘코로나 피해 소상공인 특별채무조정 프로그램’ 명칭 공모전", "2026-12-29", None, None,
     "코로나 피해 소상공인 특별채무조정 명칭 공모전 2026", "2026-12-29", "https://m.site.naver.com/2mHRv", None),
    ("2027 제17회 DB보험금융공모전(IFC)", "2027-02-28", "https://www.dbifc.co.kr/", "DB김준기문화재단",
     "DB보험금융공모전 17회 대학생 참가자 모집", "2027-02-28", "https://www.dbifc.co.kr/fec/competition/apply/apply", "DB김준기문화재단"),
    # 초성 약어(ㅂㅇㅅㅁ)처럼 그 공모전에만 쓰는 낱말
    ("밝은성모 스마일라식체 ㅂㅇㅅㅁ 디자인 공모전", "2027-01-22", "https://www.oklasik.com/font_grandopen", None,
     "폰트 출시 기념 ㅂㅇㅅㅁ 디자인 공모전", "2027-01-22", "https://www.oklasik.com/font/", "밝은성모안과의원"),
    # 띄어쓰기가 달라 낱말이 갈린 경우
    ("2027 원코리아 유스챌린지 공모전", "2027-01-31", None, None,
     "원코리아 유스 챌린지 2027 청년 공모전", "2027-01-31", "https://forms.gle/oRXrDFfo16pH9rmw9", None),
    ("해양안전 마일리지앱 서비스 기획 공모전", "2026-12-15", "https://docs.google.com/forms/d/e/1FAIpQLSdH0WiNblrJTTlQ6GK6glqW05YFxTqYnTFaM-sfSsZLmRnSrw/viewform", None,
     "해양안전 마일리지앱 서비스기획 2026 대학생 공모전", "2026-12-15", "https://m.site.naver.com/2lZiP", None),
    ("2026 서울대 소형 자율드론 챌린지", "2026-12-14", None, "서울대학교 ANCHOR 사업단",
     "소형 자율드론 미션 챌린지 2027 참가팀 모집", "2026-12-14", "https://m.site.naver.com/2m5LF", "서울대학교 ANCHOR 사업단"),
    ("2027 Beyond Your Imagination AI 숏폼 콘테스트", "2027-01-10", "https://aigc.adobaro.com/events", "아도바 주식회사",
     "adobaRo AI 숏폼 공모전 2027", "2027-01-10", "https://m.site.naver.com/2mBJj", "adobaRo"),
]

# 다른 공모전 — 절대 합치면 안 된다(이름이 비슷하다는 것만으로 합치지 않는다)
DIFFERENT = [
    # 같은 '국제음악콩쿠르'지만 주최·대회가 모두 다르다
    ("제13회 부암국제음악콩쿠르", "2026-12-15", None, None,
     "2027 빈국제음악콩쿠르", "2026-12-31", "https://grounz.net/announcement/view/7212", None),
    ("2027 빈국제음악콩쿠르", "2026-12-31", "https://grounz.net/announcement/view/7212", "소리아트공연기획",
     "2027 뉴욕미래써밋 국제음악콩쿠르", "2027-02-17", "https://grounz.net/announcement/view/7213", "소리아트공연기획"),
    ("제22회 서울국제음악콩쿠르", "2027-01-03", None, None,
     "56회 동백대상국제음악콩쿠르", "2027-02-24", None, None),
    ("제13회 부암국제음악콩쿠르", "2026-12-15", None, None,
     "제22회 서울국제음악콩쿠르", "2027-01-03", None, None),
    ("2027 빈국제음악콩쿠르", "2026-12-31", None, None,
     "제3회 ISAC 국제 주니어 음악 콩쿠르", "2027-01-31", None, None),
    # 같은 '신인상'이지만 문학동아와 5·18문학상은 다른 공모전
    ("2027 문학동아 신인상 공모", "2026-12-31", "http://newsedition.kr/news/view.php?no=830", None,
     "2027 5·18문학상 신인상 공모", "2027-03-11", None, None),
    ("2027 문학동아 신인상 공모", "2026-12-31", "http://newsedition.kr/news/view.php?no=830", None,
     "제7회 계간 파란 신인상 공모", "2027-01-11", None, None),
    # 같은 '패널조사 학술대회'지만 다른 조사·다른 공고
    ("고용패널조사 학술대회 논문 공모전 2027", "2027-01-29", None, None,
     "「제11회 국민노후보장패널조사 학술대회」 연구계획서 공모", "2026-12-27", None, None),
    # 같은 회사 홈페이지에 올라온 다른 공고
    ("[Jansport] Young Creator Crew", "2026-12-24", "https://app.catchsecu.com/url/ec3362c74619e9d", "잔스포츠",
     "[DICKIES] 디키즈 스타일 챌린저스(DICKIES STYLE CHALLENGERS) 모집", "2026-12-28", "https://app.catchsecu.com/projects/69ba9cd6f7f17cf/form", "잔스포츠"),
    ("BANDAI NAMCO X Mnet 글로벌 버추얼 보이그룹 서바이벌 오디션", "2027-02-28", "https://mnetplus.world/event/ko/virtual-idol-apply", None,
     "슈퍼스타K : 새로운 기적을 노래하라 공개 모집", "2027-03-31", "https://mnetplus.world/event/ko/superstark", None),
    # 마감이 비슷하고 '숏폼'이 겹쳐도 다른 공모전
    ("곤충요리 숏폼 공모전", "2026-12-28", None, None,
     "2026 여성정책 숏폼 공모전 (~12/31)", "2026-12-31", None, None),
    ("곤충요리 숏폼 공모전", "2026-12-28", None, None,
     "2026 자뎅 까페모리 숏폼 공모전", "2026-12-28", None, None),
    ("2027 Beyond Your Imagination AI 숏폼 콘테스트", "2027-01-10", None, None,
     "adobaRo AI 숏폼 공모전 2027", "2027-01-10", None, None),
    # 같은 마감의 다른 전시 공모
    ("2027년 화순군립최상준미술관 전시 작가 선정 공모", "2026-12-16", None, None,
     "[해외 사진 전시] 2027 태국 파야오 포토 비엔날레 참여 작가 모집", "2026-12-16", None, None),
    # 같은 주최지만 다른 사업(단독으로는 합치지 않는다 — 공식 주소도 마감도 다르다)
    ("2026 호서대학교 지역문제 해결 청년창업 리빙랩 참여자 모집", "2026-12-20", "https://forms.gle/zziMGLmTNeZjZqwPA", "호서대학교",
     "2026 호서대학교 충남 신성장동력산업 혁신스타트업 러닝랩 참여기업 모집", "2026-12-21", "https://forms.gle/ctCaGFmTu94XAhyk9", "호서대학교"),
]


def dedupe_suite():
    print("[중복 제거 규칙]")
    for i, (t1, e1, u1, o1, t2, e2, u2, o2) in enumerate(DUPLICATES, 1):
        reason = same(rec(t1, e1, u1, o1), rec(t2, e2, u2, o2))
        check("같은 공모전 %02d — %s ↔ %s" % (i, t1[:34], t2[:34]), bool(reason), reason)
    for i, (t1, e1, u1, o1, t2, e2, u2, o2) in enumerate(DIFFERENT, 1):
        reason = same(rec(t1, e1, u1, o1), rec(t2, e2, u2, o2))
        check("다른 공모전 %02d — %s ↔ %s" % (i, t1[:30], t2[:30]), reason is None, reason)

    # 여러 건을 한꺼번에 넘겼을 때 한 건만 남고, 버린 쪽에만 있던 값이 채워지는지
    pool = [
        rec("2026 자뎅 까페모리 숏폼 공모전", "2026-12-27", None, "쟈뎅", sm="짧은 소개"),
        rec("쟈뎅 까페모리 숏폼 2026 대학생 공모전", "2026-12-28", "https://docs.google.com/forms/d/1i3Try8", None,
            img="https://example.com/a.jpg"),
        rec("[자뎅] 2026 까페모리 대학생 말차 숏폼 영상 공모전", "2026-12-28", "http://www.jardin.co.kr/main/", None,
            aw="총상금 500만원"),
        rec("제22회 서울국제음악콩쿠르", "2027-01-03", None, None),
        rec("2027 빈국제음악콩쿠르", "2026-12-31", None, None),
        rec("2027 5·18문학상 신인상 공모", "2027-03-11", None, None),
        rec("2027 문학동아 신인상 공모", "2026-12-31", None, None),
    ]
    kept, merged = crawler.dedupe_items(pool, view=crawler.static_view,
                                       rank=lambda it: (crawler.source_rank(it.get("sk")), 0),
                                       absorb=lambda t, o: crawler.absorb_fields(
                                           t, o, aliases={"officialUrl": ("ou",), "image_url": ("img",),
                                                          "award": ("aw",), "summary": ("sm",)},
                                           start_key="sd", end_key="ed"),
                                       label=lambda it: it["t"])
    check("묶음 중복 제거 — 7건 → 5건", len(kept) == 5, [it["t"] for it in kept])
    check("묶음 중복 제거 — 합친 기록 2건", len(merged) == 2, merged)
    jeden = next((it for it in kept if "자뎅" in it["t"] or "쟈뎅" in it["t"]), None)
    check("합친 항목에 포스터·공식주소·마감(늦은 쪽) 채움",
          bool(jeden) and jeden.get("img") and jeden.get("ou") and jeden.get("ed") == "2026-12-28",
          jeden)

    # 실제 데이터 — 남은 중복이 없고, 다른 공모전이 사라지지 않았는지
    path = os.path.join(BASE, "data", "contests.json")
    try:
        items = json.load(open(path, encoding="utf-8"))["items"]
    except Exception as e:                     # noqa: BLE001
        check("data/contests.json 읽기", False, e)
        return
    print("[data/contests.json — 실제 데이터]")
    seen, dup = {}, []
    for it in items:
        key = crawler.official_url_key(it.get("ou"))
        if not key:
            continue
        if key in seen:
            dup.append((seen[key], it.get("t")))
        seen[key] = it.get("t")
    check("같은 공식 주소를 가진 공고가 남아 있지 않음", not dup, dup[:3])

    titles = [" ".join((it.get("t") or "").split()) for it in items]
    for t in ("제13회 부암국제음악콩쿠르", "2027 빈국제음악콩쿠르", "제22회 서울국제음악콩쿠르",
              "56회 동백대상국제음악콩쿠르", "2027 문학동아 신인상 공모", "2027 5·18문학상 신인상 공모"):
        check("다른 공모전이 지워지지 않음 — " + t, any(t == x for x in titles), t)

    pairs = [("까페모리", ["까페모리"]),
             ("돈의 설계자", ["돈의 설계자"]),
             ("전국건축작품자랑", ["건축작품자랑"]),
             ("뉴테이크", ["뉴테이크"]),
             ("롯데 디자인 챌린지", ["LOTTE Design Challenge", "롯데 디자인 챌린지"]),
             ("한중일 사진", ["한중일"]),
             ("DB보험금융", ["DB보험금융"]),
             ("코로나 특별채무조정", ["특별채무조정"]),
             ("하나아트버스", ["하나아트버스"])]
    for family, needles in pairs:
        n = sum(1 for x in titles if any(nd in x for nd in needles))
        check("중복이 한 건으로 합쳐짐 — " + family, n == 1, "%d건: %s" % (
            n, [x for x in titles if any(nd in x for nd in needles)]))


def browser_suite():
    from playwright.sync_api import sync_playwright  # noqa: E402

    data = json.load(open(os.path.join(BASE, "data", "contests.json"), encoding="utf-8"))
    items = data["items"]
    total = len(items)
    today_iso = datetime.datetime.now(crawler.KST).date().isoformat()
    today = sum(1 for it in items if it.get("ed") == today_iso)
    fin = sum(1 for it in items if it.get("f") == "FINANCE")
    src_wv = sum(1 for it in items if it.get("sk") == "wevity")
    sample = next(it for it in items if it.get("ou"))
    os.makedirs(SHOTS, exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch()
        errors, bad_img = [], []
        page = browser.new_page(viewport={"width": 1280, "height": 1000}, locale="ko-KR")
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("response",
                lambda r: bad_img.append(r.url) if r.request.resource_type == "image" and r.status >= 400 else None)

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
        month_title = "%d년 %d월" % (datetime.datetime.now(crawler.KST).year,
                                     datetime.datetime.now(crawler.KST).month)
        check("달력 제목", month_title in page.inner_text("#calTitle"), page.inner_text("#calTitle"))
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


def main():
    dedupe_suite()
    if "--dedupe-only" not in sys.argv:
        print("\n[화면 점검]")
        try:
            browser_suite()
        except Exception as e:                 # noqa: BLE001
            check("화면 점검 실행", False, "%s: %s" % (type(e).__name__, e))

    print("\n통과 %d · 실패 %d" % (len(ok), len(fail)))
    if fail:
        print("실패 항목:")
        for f in fail:
            print("  - " + f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
