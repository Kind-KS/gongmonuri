#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""공모누리(GongmoNuri) 수집기.

위비티 · 콘테스트코리아 · 씽굿 · 슈퍼루키 · 금융위원회 · 금융감독원 · 한국금융연수원에서
접수중인 공모전을 모아 하나의 목록으로 만든다.

표준 라이브러리 + requests 만 쓴다(BeautifulSoup·lxml 없음).
기존 자바 레이더(contest-radar)의 수집·분류 규칙을 파이썬으로 옮긴 것이며,
분류 규칙(FieldClassifier / FinanceSubClassifier)과 날짜 해석(Dates)은 원본과 같은 값을 낸다.

공개 함수
    collect_all(pages=None, deadline=None, enrich=True) -> (items, report)
    collect_source(key, ...) -> (items, report)
"""
import datetime
import functools
import html as html_mod
from html import unescape as _html_unescape
import json
import re
import time
import unicodedata
import urllib.parse

import requests

KST = datetime.timezone(datetime.timedelta(hours=9))
# 상세 팝업에 보여 줄 본문 길이(한 줄로 이어 붙인 텍스트 기준)
SUMMARY_MAX = 700
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")

SOURCE_NAMES = {
    "wevity": "위비티",
    "contestkorea": "콘테스트코리아",
    "thinkgood": "씽굿",
    "superookie": "슈퍼루키",
    "fsc": "금융위원회",
    "fss": "금융감독원",
    "kbi": "한국금융연수원",
}

SOURCE_KEYS = ["contestkorea", "thinkgood", "wevity", "superookie", "fsc", "fss", "kbi"]

# 중복 제거에서 대표가 되는 순서(앞일수록 대표) — 상세가 잘 채워지는 곳을 앞에 둔다
SOURCE_PRIORITY = list(SOURCE_KEYS)

# 새로고침(10초 제한)에서 소스 묶음으로 부를 때 쓰는 이름
SOURCE_GROUPS = {
    "wevity": ["wevity"],
    "contestkorea": ["contestkorea"],
    "thinkgood": ["thinkgood"],
    "superookie": ["superookie"],
    "finance": ["fsc", "fss", "kbi"],
}


def today():
    return datetime.datetime.now(KST).date()


# =====================================================================
#  날짜
# =====================================================================

def parse_ymd(s):
    """"2026.12.09" / "2026-12-09" / "2026/12/09" → date"""
    if not s:
        return None
    m = re.search(r"(20\d{2})[.\-/](\d{1,2})[.\-/](\d{1,2})", s)
    if not m:
        return None
    try:
        return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def parse_month_day(s, base=None):
    """"11.24" 처럼 연도 없는 월·일을 기준 연도와 결합한다(연도가 있으면 그대로)."""
    if not s:
        return None
    base = base or today()
    full = parse_ymd(s)
    if full:
        return full
    m = re.search(r"(\d{1,2})\s*[.\-/]\s*(\d{1,2})", s)
    if not m:
        return None
    try:
        d = datetime.date(base.year, int(m.group(1)), int(m.group(2)))
    except ValueError:
        return None
    if d < base - datetime.timedelta(days=180):
        try:
            d = d.replace(year=d.year + 1)
        except ValueError:
            return None
    return d


def parse_range(raw, base=None):
    """"11.24~12.09" 또는 "2026-11-24 ~ 2026-12-09" 형태의 접수기간 → (시작일, 마감일)"""
    if not raw:
        return None, None
    base = base or today()
    v = re.sub(r"^\s*(접수|응모|모집)\s*:?\s*", "", str(raw)).strip()
    # 연도가 붙은 날짜가 먼저 오면 그대로 읽는다 ("2026-12-03 ~ 2026-12-28")
    fulls = re.findall(r"20\d{2}\s*[.\-/]\s*\d{1,2}\s*[.\-/]\s*\d{1,2}", v)
    if fulls:
        start = parse_ymd(fulls[0])
        end = parse_ymd(fulls[1]) if len(fulls) > 1 else None
        if end is None and len(fulls) == 1:
            tail = re.split(r"~|∼|～|–|—", v, maxsplit=1)
            if len(tail) > 1:
                end = parse_month_day(tail[1], start or base)
        return start, end or start
    parts = re.split(r"~|∼|～|-{1,2}(?=\s*\d)|–|—", v)
    if not parts:
        return None, None
    start = parse_month_day(parts[0], base)
    end = parse_month_day(parts[1], base) if len(parts) > 1 else start
    if start and end and end < start:
        try:
            end = end.replace(year=end.year + 1)
        except ValueError:
            pass
        if start > end:
            try:
                start = start.replace(year=start.year - 1)
            except ValueError:
                pass
    return start, end


def parse_dday(raw):
    """"D-5" / "D-DAY" / "D-0" → 남은 일수"""
    if not raw:
        return None
    v = re.sub(r"\s+", "", str(raw)).upper()
    if "D-DAY" in v or "DDAY" in v:
        return 0
    m = re.search(r"D-?\s*(\d+)", v)
    if m:
        return int(m.group(1))
    return None


def iso(d):
    return d.isoformat() if d else None


# =====================================================================
#  분야 분류 (FieldClassifier 이식)
# =====================================================================

FINANCE_STRONG = [
    "금융", "경제", "은행", "증권", "보험", "핀테크", "투자", "자산관리", "카드", "여신",
    "통화", "금리", "환율", "가상자산", "디지털자산", "재무", "회계", "세무", "대출",
    "예금", "적금", "펀드", "재테크", "주식", "채권", "결제", "송금", "증권사",
    "저축은행", "은행연합회", "금융투자협회", "한국은행", "금융위원회", "금융위", "금감원",
    "금융감독원", "서민금융", "주택금융", "신용정보", "마이데이터", "오픈뱅킹",
    "토큰증권", "크라우드펀딩", "간편결제", "인터넷은행", "보험사", "자본시장", "파생상품",
    "공제", "신탁", "외환", "무역금융", "정책금융", "금융공학",
]
FINANCE_WEAK = [
    "경영", "연금", "퇴직연금", "자산운용", "비즈니스모델", "수익모델", "상장",
    "지분", "밸류에이션", "핀테크기업", "은행권", "금융소비자", "금융교육", "경제교육",
]
FIELD_KEYWORDS = [
    ["아이디어", "기획", "창업", "마케팅", "광고", "네이밍", "제안", "슬로건", "브랜딩", "비즈니스",
     "정책", "스타트업", "리빙랩"],
    ["IT", "인공지능", "AI", "소프트웨어", "SW", "웹", "모바일", "앱", "데이터", "과학", "공학",
     "로봇", "게임", "해커톤", "코딩", "프로그래밍", "빅데이터", "메타버스", "클라우드", "보안",
     "정보보호", "반도체", "전자", "드론", "블록체인"],
    ["영상", "UCC", "사진", "디자인", "미술", "음악", "웹툰", "캐릭터", "애니", "예체능", "영화",
     "공연", "패션", "일러스트", "만화", "숏폼", "릴스"],
    ["문학", "시나리오", "논문", "리포트", "수기", "에세이", "소설", "독후감",
     "신춘문예", "스토리", "웹소설", "칼럼", "기사"],
    [],
]
CODE_OF_KEYWORDS = ["IDEA", "IT", "MEDIA", "WRITING", "ETC"]


def _norm_text(text):
    t = text or ""
    return (t.replace("주식회사", " ").replace("(주)", " ").replace("㈜", " ")
             .replace("창조경제혁신센터", " ").replace("창조경제", " "))


def _count_matches(keywords, text, upper):
    score = 0
    for kw in keywords:
        if not kw:
            continue
        if re.fullmatch(r"[A-Z]+", kw):
            if re.search(r"(?<![A-Z])" + re.escape(kw) + r"(?![A-Z])", upper):
                score += 1
        elif kw in text:
            score += 1
    return score


def classify_field(*texts):
    text = _norm_text(" ".join(t for t in texts if t and str(t).strip()))
    if not text.strip():
        return "ETC"
    upper = text.upper()
    if _count_matches(FINANCE_STRONG, text, upper) > 0:
        return "FINANCE"
    best, best_score = -1, 0
    for i, kws in enumerate(FIELD_KEYWORDS):
        score = _count_matches(kws, text, upper)
        if score > best_score:
            best, best_score = i, score
    weak = _count_matches(FINANCE_WEAK, text, upper)
    if weak > 0 and weak >= best_score:
        return "FINANCE"
    return "ETC" if best < 0 else CODE_OF_KEYWORDS[best]


def has_finance_keyword(*texts):
    text = _norm_text(" ".join(t for t in texts if t and str(t).strip()))
    if not text.strip():
        return False
    upper = text.upper()
    return (_count_matches(FINANCE_STRONG, text, upper) > 0
            or _count_matches(FINANCE_WEAK, text, upper) > 0)


FIELD_LABELS = {"FINANCE": "금융/경제", "IDEA": "기획/아이디어", "IT": "AI/IT/데이터",
                "MEDIA": "디자인/영상", "WRITING": "문학/글쓰기", "ETC": "기타"}

# =====================================================================
#  금융/경제 세부 분류 (FinanceSubClassifier 이식)
# =====================================================================

SUB_CODES = ["BANK", "SECURITIES", "INSURANCE", "PUBLIC", "ECONOMY"]
SUB_LABELS = {"BANK": "은행", "SECURITIES": "증권/투자", "INSURANCE": "보험/카드",
              "PUBLIC": "금융당국/공공", "ECONOMY": "경제/기타"}

PUBLIC_AUTHORITY = [
    "금융위원회", "금융위", "금융감독원", "금감원", "한국은행", "예금보험공사", "예보",
    "한국자산관리공사", "캠코", "서민금융진흥원", "신용회복위원회", "한국주택금융공사",
    "한국수출입은행", "수출입은행", "공정거래위원회", "공정위", "금융정보분석원", "한국핀테크지원센터",
    "기획재정부", "산업통상자원부", "농림축산식품부", "중소벤처기업부", "고용노동부",
    "보건복지부", "행정안전부", "과학기술정보통신부", "교육부", "외교부", "통일부",
    "법무부", "국방부", "문화체육관광부", "환경부", "여성가족부", "국토교통부", "해양수산부",
    "소방청", "경찰청", "통계청",
    "특별시", "광역시", "특별자치시", "특별자치도", "도청", "시청", "군청", "구청",
    "경기도", "강원도", "충청북도", "충청남도", "전라북도", "전북특별자치도", "전라남도",
    "경상북도", "경상남도", "제주특별자치도", "제주도", "교육청", "지방정부",
]
INSURANCE_ORGS = ["생명보험", "손해보험", "화재보험", "화재해상", "해상보험", "보험", "건강보험",
                  "카드", "캐피탈", "공제", "여신금융"]
BANK_ORGS = ["은행", "뱅크", "저축은행", "수협", "농협", "신협", "산림조합", "은행연합회"]
SECURITIES_ORGS = [
    "증권", "자산운용", "투자운용", "금융투자", "한국거래소", "거래소", "코스콤",
    "인베스트먼트", "벤처캐피탈", "창업투자",
    "미래에셋", "한국투자", "NH투자", "키움", "대신증권", "유안타", "메리츠증권",
    "교보증권", "하나증권", "KB증권", "신한투자", "한화투자", "다올투자", "IBK투자",
    "현대차증권", "DB금융투자", "부국증권", "이베스트투자",
]
PUBLIC_BODIES = ["진흥원", "진흥공단", "진흥공사", "보증기금", "공단", "공사", "연수원", "지원센터",
                 "주택도시보증공사", "주택금융공사"]
ECONOMY_ORGS = [
    "금융지주", "금융그룹", "하나금융", "KB금융", "신한금융", "우리금융", "NH농협금융",
    "농협금융지주", "IBK금융",
    "매일경제", "한국경제", "서울경제", "현대경제신문", "머니투데이", "이데일리",
    "헤럴드경제", "아시아경제", "연합인포맥스", "조선비즈", "이코노미스트", "경제신문",
]
SUB_STRONG = [
    ("은행", "BANK"), ("뱅크", "BANK"), ("예금", "BANK"), ("적금", "BANK"), ("대출", "BANK"),
    ("증권", "SECURITIES"), ("주식", "SECURITIES"), ("펀드", "SECURITIES"), ("채권", "SECURITIES"),
    ("자본시장", "SECURITIES"), ("파생상품", "SECURITIES"), ("자산운용", "SECURITIES"),
    ("공모주", "SECURITIES"), ("모의투자", "SECURITIES"), ("트레이딩", "SECURITIES"),
    ("퀀트", "SECURITIES"), ("IPO", "SECURITIES"), ("ETF", "SECURITIES"),
    ("보험", "INSURANCE"), ("카드", "INSURANCE"), ("캐피탈", "INSURANCE"), ("공제", "INSURANCE"),
    ("금융위", "PUBLIC"), ("금감원", "PUBLIC"), ("금융감독원", "PUBLIC"), ("한국은행", "PUBLIC"),
    ("서민금융", "PUBLIC"), ("정책금융", "PUBLIC"), ("사회연대경제", "PUBLIC"), ("지역경제", "PUBLIC"),
    ("지방정부", "PUBLIC"), ("기본소득", "PUBLIC"), ("공공금융", "PUBLIC"),
    ("창업", "ECONOMY"), ("스타트업", "ECONOMY"), ("소상공인", "ECONOMY"),
]
SUB_WEAK = [
    ("투자", "SECURITIES"), ("자산관리", "SECURITIES"), ("리서치", "SECURITIES"),
    ("연금", "SECURITIES"), ("퇴직연금", "SECURITIES"),
    ("경제", "ECONOMY"), ("금융", "ECONOMY"), ("핀테크", "ECONOMY"), ("무역", "ECONOMY"),
    ("수출", "ECONOMY"), ("재무", "ECONOMY"), ("회계", "ECONOMY"), ("세무", "ECONOMY"), ("자산", "ECONOMY"),
]


def _has_any(text, keywords):
    if not text:
        return False
    return any(k and k in text for k in keywords)


def _sub_contains(keyword, text):
    if not text:
        return False
    if re.fullmatch(r"[A-Z]+", keyword):
        return re.search(r"(?<![A-Z])" + re.escape(keyword) + r"(?![A-Z])", text.upper()) is not None
    return keyword in text


def _sub_best(head, body):
    scores = {c: 0 for c in SUB_CODES}
    for table, hp, bp in ((SUB_STRONG, 3, 1), (SUB_WEAK, 2, 1)):
        for kw, code in table:
            if _sub_contains(kw, head):
                scores[code] += hp
            if _sub_contains(kw, body):
                scores[code] += bp
    best, best_score = None, 0
    for code in SUB_CODES:
        if scores[code] > best_score:
            best, best_score = code, scores[code]
    return best


def classify_finance_sub(title, organizer, target, summary):
    org = _norm_text(organizer)
    if _has_any(org, PUBLIC_AUTHORITY):
        return "PUBLIC"
    if _has_any(org, INSURANCE_ORGS):
        return "INSURANCE"
    if _has_any(org, BANK_ORGS):
        return "BANK"
    if _has_any(org, SECURITIES_ORGS):
        return "SECURITIES"
    if _has_any(org, PUBLIC_BODIES):
        return "PUBLIC"
    if _has_any(org, ECONOMY_ORGS):
        return "ECONOMY"
    head = _norm_text((title or "") + " " + (organizer or ""))
    body = _norm_text(target or "")
    best = _sub_best(head, body)
    if best:
        return best
    best = _sub_best("", _norm_text(summary or ""))
    return best or "ECONOMY"


# =====================================================================
#  공모전 글 판별 (ContestKeywords 이식)
# =====================================================================

INCLUDE_RE = re.compile(
    r"(공모전|경진대회|해커톤|콘테스트|아이디어\s*공모|논문\s*공모|주제\s*공모|작품\s*공모"
    r"|체험수기\s*공모|영상\s*공모|디자인\s*공모|사진\s*공모|슬로건\s*공모|공모\s*대회"
    r"|공모\s*전|캠프|아이디어\s*경진|기획\s*공모)")
EXCLUDE_RE = re.compile(r"(공모직위|공모펀드|공모가|공모주|수상자\s*발표|입찰\s*공모|공모채|수요예측)")


def is_contest_title(title):
    return bool(title) and INCLUDE_RE.search(title) is not None and EXCLUDE_RE.search(title) is None


# =====================================================================
#  아주 작은 HTML 파서 (html.parser 기반, 필요한 만큼만)
# =====================================================================

from html.parser import HTMLParser

VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
             "meta", "param", "source", "track", "wbr"}


class Node:
    __slots__ = ("tag", "attrs", "children", "parent")

    def __init__(self, tag="", attrs=None, parent=None):
        self.tag = tag
        self.attrs = dict(attrs or {})
        self.children = []
        self.parent = parent

    def cls(self):
        return self.attrs.get("class", "") or ""

    def has_cls(self, name):
        return name in self.cls().split()

    def own_text(self):
        return _clean(" ".join(c for c in self.children if isinstance(c, str)))

    def text(self):
        out = []
        for c in self.children:
            out.append(c if isinstance(c, str) else c.text())
        return _clean(" ".join(out))

    def walk(self):
        for c in self.children:
            if not isinstance(c, str):
                yield c
                for g in c.walk():
                    yield g

    def find_all(self, tag=None, cls=None, id=None, attrs=None, limit=None):
        hits = []
        for n in self.walk():
            if tag and n.tag != tag:
                continue
            if cls and not n.has_cls(cls):
                continue
            if id and n.attrs.get("id") != id:
                continue
            if attrs and any(n.attrs.get(k) != v for k, v in attrs.items()):
                continue
            hits.append(n)
            if limit and len(hits) >= limit:
                break
        return hits

    def find(self, tag=None, cls=None, id=None, attrs=None):
        hits = self.find_all(tag=tag, cls=cls, id=id, attrs=attrs, limit=1)
        return hits[0] if hits else None

    def closest(self, tag=None, cls=None):
        n = self
        while n is not None:
            if (not tag or n.tag == tag) and (not cls or n.has_cls(cls)):
                return n
            n = n.parent
        return None

    def next_element(self):
        if not self.parent:
            return None
        kids = self.parent.children
        try:
            i = kids.index(self)
        except ValueError:
            return None
        for c in kids[i + 1:]:
            if not isinstance(c, str):
                return c
        return None

    def attr(self, name, default=""):
        return self.attrs.get(name, default) or default


class _TreeBuilder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#document")
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs, self.stack[-1])
        self.stack[-1].children.append(node)
        if tag not in VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        node = Node(tag, attrs, self.stack[-1])
        self.stack[-1].children.append(node)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        if self.stack[-1].tag in ("script", "style"):
            return
        self.stack[-1].children.append(data)


def parse_html(text):
    b = _TreeBuilder()
    try:
        b.feed(text or "")
        b.close()
    except Exception:
        pass
    return b.root


def _clean(s):
    if s is None:
        return ""
    v = str(s).replace("\ufeff", "").replace("\u200b", "")
    return re.sub(r"[\s\u00a0]+", " ", v).strip()


# Next.js flight(자체 JSON) 조각이 본문 문자열 안에 섞여 들어오는 경우가 있다
# (예: 시상내역 끝에 "}}]}]}],"$L4c"]}… ). 그 앞까지만 남긴다.
_FLIGHT_ARTIFACT = re.compile(
    r'(?:\\?"\}\}|\}\}\]|\]\}\]|\\?"\$L[0-9a-z]{0,3}|[0-9a-z]{1,3}:\[\\?"\$)')


def _deflight(s):
    if s is None:
        return ""                        # str(None)='None' 이 값으로 저장되던 버그 방지
    v = str(s)
    m = _FLIGHT_ARTIFACT.search(v)
    if m:
        v = v[: m.start()]
    return v.replace('\\"', '"').replace('\\/', '/').replace('\\n', ' ')


# 값이 없다는 뜻으로 사이트가 찍어 두는 문자열(그대로 저장되면 화면에 'None'이 보인다)
EMPTY_TEXT = {"없음", "없슴", "미정", "미상", "-", "--", "n/a", "none", "null", "undefined", "nan"}


def cut(s, n):
    if s is None:
        return None
    v = _clean(_deflight(s))
    if not v or v.lower() in EMPTY_TEXT:
        return None
    return v[:n].rstrip() if len(v) > n else v


def tidy_list(s):
    """'누구나 , 유치원 , 초등학생' 처럼 벌어진 쉼표를 다듬는다."""
    v = cut(s, 400)
    if not v:
        return None
    v = re.sub(r"\s*,\s*", ", ", v)
    return re.sub(r"(?:,\s*)+$", "", v).strip() or None


# =====================================================================
#  HTTP
# =====================================================================

_session = requests.Session()

# 새로고침(요청당 10초 제한) 중에는 호출부가 긴 타임아웃을 넘겨도 여기서 잘라 준다.
TIMEOUT_CAP = None
# 남은 시간(절대 시각). 이 시각을 넘기면 요청 타임아웃을 남은 시간에 맞춰 줄인다.
DEADLINE = None


def _timeout(t):
    t = t or 20
    if TIMEOUT_CAP:
        t = min(t, TIMEOUT_CAP)
    if DEADLINE:
        left = DEADLINE - time.time()
        t = min(t, max(0.7, left))
    return t


def http_get(url, referer=None, timeout=20, retries=2):
    headers = {
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "ko-KR,ko;q=0.9",
        "Referer": referer or "https://www.google.com/",
    }
    last = None
    for attempt in range(1, retries + 1):
        try:
            r = _session.get(url, headers=headers, timeout=_timeout(timeout))
            r.encoding = r.encoding or "utf-8"
            return r.text
        except Exception as e:            # noqa: BLE001
            last = e
            if attempt < retries:
                time.sleep(0.7 * attempt)
    raise RuntimeError("GET 실패 %s: %r" % (url, last))


def http_post(url, data=None, json_body=None, referer=None, timeout=20, retries=2):
    headers = {
        "User-Agent": UA,
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "Accept-Language": "ko-KR,ko;q=0.9",
        "Referer": referer or url,
        "X-Requested-With": "XMLHttpRequest",
    }
    if json_body is not None:
        headers["Content-Type"] = "application/json; charset=UTF-8"
    last = None
    for attempt in range(1, retries + 1):
        try:
            r = _session.post(url, data=data, json=json_body, headers=headers, timeout=_timeout(timeout))
            r.encoding = r.encoding or "utf-8"
            return r.text
        except Exception as e:            # noqa: BLE001
            last = e
            if attempt < retries:
                time.sleep(0.7 * attempt)
    raise RuntimeError("POST 실패 %s: %r" % (url, last))


# =====================================================================
#  항목 만들기
# =====================================================================

def make_item(source_key, cid, title, organizer=None, source_url=None, field_texts=(),
              start=None, end=None, target=None, award=None, summary=None,
              official_url=None, image_url=None, status=None):
    sk = source_key
    field_code = classify_field(title, *field_texts, organizer)
    item = {
        "id": cid,
        "title": cut(title, 300) or "",
        "organizer": cut(organizer, 120),
        "source_key": sk,
        "source_name": SOURCE_NAMES.get(sk, sk),
        "source_url": source_url,
        "officialUrl": normalize_url(official_url) if official_url else None,
        "category_text": cut(" ".join(str(t) for t in field_texts if t), 120),
        "target": cut(tidy_list(target), 160),
        "award": cut(award, 160),
        "summary": cut(summary, SUMMARY_MAX),
        "image_url": image_url,
        "start": iso(start),
        "end": iso(end),
        "status": cut(status, 30),
        "field": field_code,
        "sub": None,
    }
    if field_code == "FINANCE":
        item["sub"] = classify_finance_sub(item["title"], item["organizer"], item["target"], item["summary"])
    return item


# =====================================================================
#  위비티
# =====================================================================

WEVITY_BASE = "https://www.wevity.com/"
WEVITY_IX = re.compile(r"ix=(\d+)")


def _wevity_list(url, out, finance_only=False, base_day=None):
    root = parse_html(http_get(url, referer=WEVITY_BASE, timeout=20))
    box = root.find("div", cls="ms-list")
    if box is None:
        return 0
    added = 0
    for li in box.find_all("li"):
        if li.has_cls("top"):
            continue
        tit = li.find("div", cls="tit")
        a = tit.find("a") if tit else None
        if a is None:
            continue
        m = WEVITY_IX.search(a.attr("href"))
        if not m:
            continue
        ix = m.group(1)
        title = cut(a.own_text(), 300)
        if not title:
            continue
        day_el = li.find("div", cls="day")
        day_text = day_el.text() if day_el else ""
        dday = parse_dday(day_text)
        if finance_only and dday is None:
            continue
        if ("마감" in day_text) and ("마감임박" not in day_text):
            continue                     # 이미 끝난 공고
        organ = li.find("div", cls="organ")
        sub = li.find("div", cls="sub-tit")
        fields = _clean(re.sub(r"^\s*분야\s*:\s*", "", sub.text())) if sub else ""
        if finance_only and not has_finance_keyword(title, fields, organ.text() if organ else ""):
            continue
        primary = fields.split(",")[0].strip() if fields else ""
        end = None
        if dday is not None:
            end = (base_day or today()) + datetime.timedelta(days=dday)
        status = ("마감임박" if "마감임박" in day_text else
                  ("오늘마감" if dday == 0 else ("접수예정" if "접수예정" in day_text else "접수중")))
        item = make_item(
            "wevity", "wevity:" + ix, title,
            organizer=organ.text() if organ else None,
            source_url=WEVITY_BASE + a.attr("href").replace("&amp;", "&"),
            field_texts=[primary, fields],
            start=None, end=end, status=status,
        )
        out[item["id"]] = item
        added += 1
    return added


def collect_wevity(pages=4, search=True, deadline=None):
    out = {}
    base_day = today()
    for page in range(1, max(1, pages) + 1):
        if deadline and time.time() > deadline:
            break
        before = len(out)
        try:
            _wevity_list(WEVITY_BASE + "?c=find&s=1&gub=&cidx=&gp=%d" % page, out, False, base_day)
        except Exception:
            break
        if len(out) == before:
            break
    if search:
        for kw in ["금융", "경제", "은행", "증권", "보험", "핀테크", "투자", "자산관리", "금융투자"]:
            if deadline and time.time() > deadline:
                break
            enc = urllib.parse.quote(kw)
            try:
                _wevity_list(WEVITY_BASE + "?c=find&s=1&gub=&cidx=&sp=contents&sw=%s&gbn=list&gp=1" % enc,
                             out, True, base_day)
            except Exception:
                continue
    return list(out.values())


def enrich_wevity(item):
    m = WEVITY_IX.search(item.get("source_url") or "")
    if not m:
        return {}
    page = "https://www.wevity.com/?c=find&s=1&gbn=view&ix=" + m.group(1)
    root = parse_html(http_get(page, referer=WEVITY_BASE, timeout=20))
    info, homepage = {}, None
    ul = root.find("ul", cls="cd-info-list")
    if ul:
        for li in ul.find_all("li"):
            lab = li.find("span", cls="tit")
            if not lab:
                continue
            label = _clean(lab.text())
            value = li.text()
            if value.startswith(label):
                value = value[len(label):]
            dd = li.find("span", cls="cil-dday")
            if dd and dd.text():
                value = value.replace(dd.text(), " ")
            value = _clean(value)
            if homepage is None and label in ("홈페이지", "홈페이지주소", "공식홈페이지", "접수사이트", "접수처", "웹사이트"):
                a = li.find("a")
                homepage = normalize_url(a.attr("href")) if a else _first_url(value)
            if label and value and label not in info:
                info[label] = value
    body = root.find(id="viewContents")
    img = root.find("div", cls="thumb")
    img_src = None
    if img:
        im = img.find("img")
        if im and im.attr("src"):
            img_src = urllib.parse.urljoin(WEVITY_BASE, im.attr("src"))
    start, end = parse_range(info.get("접수기간") or info.get("모집기간"))
    award = " · ".join(v for v in (info.get("총 상금"), info.get("1등 상금")) if v and v != "0원")
    summary = body.text() if body else None
    if summary and summary.startswith(item.get("title") or "\x00"):
        summary = summary[len(item["title"]):]      # 본문이 제목으로 시작하면 중복을 덜어낸다
    return {
        "organizer": cut(info.get("주최/주관") or info.get("주최"), 120),
        "target": cut(tidy_list(info.get("응모대상")), 160),
        "award": cut(award, 160),
        "summary": cut(summary, SUMMARY_MAX),
        "start": iso(start),
        "end": iso(end),
        "officialUrl": homepage,
        "image_url": img_src,
    }


# =====================================================================
#  콘테스트코리아
# =====================================================================

CK_BASE = "https://www.contestkorea.com"
CK_STR = re.compile(r"str_no=(\d+)")


def _ck_list(url, out, base_day=None):
    root = parse_html(http_get(url, referer=CK_BASE, timeout=20))
    box = root.find("div", cls="list_style_2")
    if box is None:
        return 0
    added = 0
    for li in box.find_all("li"):
        title_div = li.find("div", cls="title")
        if not title_div:
            continue
        a = None
        for cand in title_div.find_all("a"):
            if CK_STR.search(cand.attr("href")):
                a = cand
                break
        if a is None:
            continue
        m = CK_STR.search(a.attr("href"))
        str_no = m.group(1)
        span = a.find("span", cls="txt")
        title = cut(span.text() if span else a.text(), 300)
        if not title:
            continue
        cat_el = title_div.find("span", cls="category")
        category = _clean(cat_el.text()) if cat_el else ""
        date_div = li.find("div", cls="date")
        period = ""
        cond = ""
        if date_div:
            st = date_div.find("span", cls="step-1")
            period = st.text() if st else ""
        dd = li.find("div", cls="d-day")
        if dd:
            c = dd.find("span", cls="condition")
            cond = _clean(c.text()) if c else ""
        if cond and ("접수" not in cond) and ("마감임박" not in cond):
            continue
        start, end = parse_range(period, base_day or today())
        if end and end < (base_day or today()):
            continue
        host = li.find("ul", cls="host")
        organ = target = None
        if host:
            o = host.find("li", cls="icon_1")
            t = host.find("li", cls="icon_2")
            organ = re.sub(r"^\s*주최\s*[.:·]?\s*", "", o.text()) if o else None
            target = re.sub(r"^\s*대상\s*[.:·]?\s*", "", t.text()) if t else None
        href = a.attr("href").replace("&amp;", "&")
        url = href if href.startswith("http") else (CK_BASE + href if href.startswith("/") else CK_BASE + "/sub/" + href)
        item = make_item("contestkorea", "contestkorea:" + str_no, title, organizer=organ,
                         source_url=url, field_texts=[category], start=start, end=end,
                         target=target, status=cond)
        out[item["id"]] = item
        added += 1
    return added


def collect_contestkorea(pages=3, search=True, deadline=None):
    out = {}
    base_day = today()
    for page in range(1, max(1, pages) + 1):
        if deadline and time.time() > deadline:
            break
        before = len(out)
        try:
            _ck_list(CK_BASE + "/sub/list.php?int_gbn=1&page=%d" % page, out, base_day)
        except Exception:
            break
        if len(out) == before:
            break
    if search:
        for kw in ["금융", "경제", "은행", "증권", "보험", "핀테크", "투자"]:
            if deadline and time.time() > deadline:
                break
            enc = urllib.parse.quote(kw)
            try:
                _ck_list(CK_BASE + "/sub/list.php?int_gbn=1&page=1&Txt_word=%s&Txt_key=str_meeting" % enc,
                         out, base_day)
            except Exception:
                continue
    return list(out.values())


def enrich_contestkorea(item):
    url = item.get("source_url")
    if not url:
        return {}
    root = parse_html(http_get(url, referer=CK_BASE, timeout=20))
    info, homepage = {}, None
    area = root.find("div", cls="txt_area")
    if area:
        for tr in area.find_all("tr"):
            th, td = tr.find("th"), tr.find("td")
            if not th or not td:
                continue
            label = _clean(th.text())
            if homepage is None and label in ("홈페이지", "홈페이지주소", "공식홈페이지", "접수사이트", "접수처", "웹사이트", "주최사 공고 바로가기"):
                a2 = td.find("a")
                if a2 is not None:
                    v2 = a2.attr("val2")
                    if v2:
                        homepage = normalize_url(v2)
                    elif not re.match(r"(?i)\s*javascript:", a2.attr("href")):
                        homepage = normalize_url(a2.attr("href"))
                if homepage is None:
                    homepage = _first_url(td.text())
            value = _clean(td.text())
            if label and value and label not in info:
                info[label] = value
    image = None
    top = root.find("div", cls="img_area")
    if top:
        im = top.find("img")
        if im and im.attr("src"):
            image = urllib.parse.urljoin(CK_BASE, im.attr("src"))
    summary = (_ck_section(root, "3줄 요약") or _ck_section(root, "공모주제")
               or _ck_section(root, "공모 내용"))
    if not summary:
        body = root.find("div", cls="txt")
        summary = body.text() if body else None
    start, end = parse_range(info.get("접수기간") or info.get("모집기간"))
    return {
        "organizer": cut(info.get("주최 . 주관") or info.get("주최·주관") or info.get("주최"), 120),
        "target": cut(tidy_list(info.get("참가대상") or info.get("응모대상")), 160),
        "award": cut(info.get("시상내역"), 160),
        "summary": cut(summary, SUMMARY_MAX),
        "start": iso(start),
        "end": iso(end),
        "officialUrl": homepage,
        "image_url": image,
    }


def _ck_section(root, label):
    area = root.find("div", cls="view_detail_area")
    if not area:
        return None
    h = None
    for cand in area.find_all():
        if cand.tag in ("h2", "h3", "strong") and label in cand.text():
            h = cand
            break
    if not h:
        return None
    parts = []
    n = h.next_element()
    while n is not None and n.tag not in ("h2", "h3"):
        if n.tag in ("p", "div", "ul", "ol", "span"):
            parts.append(n.text())
        n = n.next_element()
        if len(" ".join(parts)) > 600:
            break
    return _clean(" ".join(parts)) or None


# =====================================================================
#  씽굿
# =====================================================================

TG_API = "https://www.thinkcontest.com/thinkgood/user/contest/subList.do"
TG_REF = "https://www.thinkcontest.com/thinkgood/user/contest/index.do"
TG_VIEW = "https://www.thinkcontest.com/thinkgood/user/contest/view.do?contest_pk="
TG_NON_CONTEST = re.compile(r"(설문\s*조사|이벤트\s*$|경품\s*이벤트)")


def _tg_title(raw):
    if not raw:
        return None
    t = raw.strip()
    pos = t.rfind("//")
    if pos > 0 and len(t) - pos > 8:
        tail = t[pos + 2:].strip()
        if len(tail) >= 8:
            t = tail
    t = re.sub(r"\s*\(\s*~?\s*\d{1,2}\s*[./]\s*\d{1,2}\s*\)\s*$", "", t).strip()
    return cut(t, 300)


def _tg_page(body, out, base_day, finance_only=False):
    raw = http_post(TG_API, json_body=body, referer=TG_REF, timeout=20)
    data = json.loads(raw)
    rows = data.get("listJsonData")
    if not isinstance(rows, list):
        raise RuntimeError("씽굿 응답 형식이 바뀌었습니다(listJsonData 없음)")
    for n in rows:
        pk = str(n.get("contest_pk") or "").strip()
        title = _tg_title(n.get("program_nm"))
        if not pk or not title:
            continue
        if (n.get("process") or "") == "END":
            continue
        if TG_NON_CONTEST.search(title):
            continue
        raw_period = n.get("receive_period") or ""
        parts = re.split(r"~|∼", raw_period)
        start = parse_ymd(parts[0]) if parts else None
        end = parse_ymd(parts[1]) if len(parts) > 1 else start
        if start is None and end is None:
            start, end = parse_range(raw_period, base_day)
        if end and end < base_day:
            continue
        organ = n.get("host_company") or n.get("supervises_company")
        field_nm = n.get("contest_field_nm") or "공모전"
        tags = n.get("keyword") or ""
        if finance_only and not has_finance_keyword(title, organ, field_nm, tags):
            continue
        item = make_item("thinkgood", "thinkgood:" + pk, title, organizer=organ,
                         source_url=TG_VIEW + pk, field_texts=[field_nm, tags],
                         start=start, end=end, target=n.get("enter_qualified_nm"),
                         status=n.get("process_nm"))
        out[item["id"]] = item


def collect_thinkgood(pages=3, search=True, deadline=None):
    out = {}
    base_day = today()
    for page in range(1, max(1, pages) + 1):
        if deadline and time.time() > deadline:
            break
        before = len(out)
        try:
            _tg_page({"recordsPerPage": 10, "currentPageNo": page}, out, base_day, False)
        except Exception:
            break
        if len(out) == before:
            break
    if search:
        for kw in ["금융", "경제", "은행", "증권", "보험", "핀테크", "투자"]:
            if deadline and time.time() > deadline:
                break
            try:
                _tg_page({"searchKeyword": kw, "recordsPerPage": 10, "currentPageNo": 1},
                         out, base_day, True)
            except Exception:
                continue
    return list(out.values())


def enrich_thinkgood(item):
    url = item.get("source_url")
    if not url:
        return {}
    root = parse_html(http_get(url, referer=TG_REF, timeout=20))
    info, homepage = {}, None
    for lab in root.find_all("div", cls="tit"):
        label = _clean(lab.text())
        if not label or len(label) > 12:
            continue
        nxt = lab.next_element()
        if nxt is None or not nxt.has_cls("txt"):
            continue
        if homepage is None and label in ("홈페이지", "공식홈페이지", "접수사이트", "접수처", "웹사이트"):
            a = nxt.find("a")
            homepage = normalize_url(a.attr("href")) if a else _first_url(nxt.text())
        value = _clean(nxt.text())
        if value and label not in info:
            info[label] = value
    award_parts = []
    total = info.get("총상금") or info.get("총 상금")
    if total and total not in ("0", "-", "없음"):
        award_parts.append("상금 " + total if total[:1].isdigit() else total)
    kind = info.get("시상종류") or info.get("시상내역")
    if kind and "없음" not in kind:
        award_parts.append(kind)
    first_prize = info.get("시상금(1등)") or info.get("시상금(1등상)") or info.get("1등 상금")
    if first_prize and "없음" not in first_prize:
        award_parts.append("1등 " + first_prize)
    award = " · ".join(dict.fromkeys(award_parts)) or None
    body = root.find(id="contest_content")
    summary = body.text() if body else None
    title = item.get("title") or ""
    if summary and title and summary.startswith(title):
        summary = summary[len(title):]            # 본문 첫 줄이 제목과 겹치면 덜어낸다
    og = root.find("meta", attrs={"property": "og:image"})
    start, end = parse_range(info.get("접수기간") or info.get("모집기간"))
    return {
        "organizer": cut(info.get("주최"), 120),
        "target": cut(tidy_list(info.get("참가자격") or info.get("응모대상")), 160),
        "award": cut(award, 160),
        "summary": cut(summary, SUMMARY_MAX),
        "start": iso(start),
        "end": iso(end),
        "officialUrl": homepage,
        "image_url": og.attr("content") if og and og.attr("content").startswith("http") else None,
    }


# =====================================================================
#  슈퍼루키 (Next.js flight 페이로드)
# =====================================================================

SR_BASE = "https://www.superookie.com"
SR_LIST = SR_BASE + "/activities?category=contest&page=%d"
SR_DETAIL = SR_BASE + "/activities/%s"
SR_FLIGHT = re.compile(r'self\.__next_f\.push\(\[1,"((?:[^"\\]|\\.)*)"\]\)')
SR_ID = re.compile(r'"data-activity-id":"([0-9a-z]{8,64})"')
SR_TITLE = re.compile(r'"data-activity-title":"((?:[^"\\]|\\.)*)"')
# 2027-01 개편: 주최 줄의 글자 클래스가 text-body-small → text-body-medium, 상태·D-day 는
# 'mt-stack-sm flex items-start justify-between' 안의 <p class="flex min-w-0 flex-wrap ...">
# 첫 span 으로 옮겨졌다(지난 공고는 text-neutral-tertiary). 이전 마크업도 함께 받는다.
SR_HOST = re.compile(r'"className":"mt-[0-9.]+ truncate text-body-(?:small|medium) text-neutral-(?:secondary|tertiary)",'
                     r'"children":"((?:[^"\\]|\\.)*)"')
SR_STATUS = re.compile(r'"className":"(?:(?:mt-stack-sm )?flex (?:min-w-0 )?flex-wrap )items-baseline '
                       r'gap-x-inline-sm text-title-2extra-small","children":\[\["\$","span",null,'
                       r'\{"className":"[^"]+","children":"((?:[^"\\]|\\.)*)"')
# 유료 상단 광고 카드('AD' 배지, entry_point=paid_top_slot)는 공모전 목록에서 뺀다
SR_AD = re.compile(r'entry_point=paid_top_slot|"children":\["AD",')
SR_BODY_REF = re.compile(r'\],"(\$L[0-9a-f]+)"\]')
SR_LABEL_ROW = re.compile(r'(?m)^([0-9a-f]{1,4}):(\[.*)$')
SR_DDAY = re.compile(r"^D-(\d+)$")
SR_H3 = re.compile(r"<h3>(.*?)</h3>(.*?)(?=<h3>|$)", re.S)
SR_TAG = re.compile(r"<[^>]+>")
SR_OG = re.compile(r'<meta[^>]+property="og:image"[^>]+content="([^"]+)"')
SR_APPLY = re.compile(r'"apply":\{"kind":"link","href":"((?:[^"\\]|\\.)*)"')
SR_EVENT = re.compile(r"(수강후기|후기\s*작성|이벤트|경품|추첨|설문)")
SR_CONTEST = re.compile(r"(공모|대회|경진|해커톤|챌린지|콘테스트|아이디어|작품|캠프)")


def _unesc(raw):
    try:
        return json.loads('"' + raw + '"')
    except Exception:                      # noqa: BLE001
        return raw


def _flight_text(html_text):
    return "".join(_unesc(c) for c in SR_FLIGHT.findall(html_text))


def _sr_cards(html_text, base_day):
    payload = _flight_text(html_text)
    bodies = {m.group(1): m.group(2) for m in SR_LABEL_ROW.finditer(payload)}
    starts = [m.start() for m in SR_ID.finditer(payload)]
    cards = []
    for i, start in enumerate(starts):
        seg = payload[start: starts[i + 1] if i + 1 < len(starts) else len(payload)]
        idm = SR_ID.match(seg)
        tm = SR_TITLE.search(seg)
        if not idm or not tm:
            continue
        if SR_AD.search(seg):
            continue
        public_id = idm.group(1)
        title = cut(_unesc(tm.group(1)), 300)
        if not title:
            continue
        cands = [seg]
        for ref in SR_BODY_REF.findall(seg)[:3]:
            body = bodies.get(ref)
            if body:
                cands.append(body)
        host = status = None
        for body in cands:
            if host is None:
                m = SR_HOST.search(body)
                host = _clean(_unesc(m.group(1))) if m else None
            if status is None:
                m = SR_STATUS.search(body)
                if m:
                    status = _clean(_unesc(m.group(1)))
        dday, past = _sr_dday(status)
        cards.append({"id": public_id, "title": title, "organizer": host,
                      "status": status, "dday": dday, "past": past,
                      "url": SR_DETAIL % public_id,
                      "end": (base_day + datetime.timedelta(days=dday)) if dday is not None else None})
    return cards


def _sr_dday(text):
    if not text:
        return None, False
    v = text.replace(" ", "")
    if v in ("오늘마감", "D-DAY", "DDAY"):
        return 0, False
    m = SR_DDAY.match(v)
    if m:
        return int(m.group(1)), False
    if v in ("지난공고", "마감"):
        return None, True
    return None, False


def collect_superookie(pages=3, deadline=None):
    out = {}
    base_day = today()
    for page in range(1, max(1, pages) + 1):
        if deadline and time.time() > deadline:
            break
        try:
            html_text = http_get(SR_LIST % page, referer=SR_BASE + "/", timeout=25)
        except Exception:
            break
        cards = _sr_cards(html_text, base_day)
        if not cards:
            break
        if all(c["dday"] is None and not c["past"] for c in cards):
            # 카드는 읽혔는데 상태(D-day/마감)를 하나도 못 읽었다 = 마크업이 또 바뀌었다
            print("[warn] 슈퍼루키 목록 %d페이지 카드 %d장에서 상태를 읽지 못했습니다 — 마크업 확인 필요"
                  % (page, len(cards)), flush=True)
        for c in cards:
            if c["past"] or c["dday"] is None:
                continue
            if SR_EVENT.search(c["title"]) and not SR_CONTEST.search(c["title"]):
                continue                      # 수강후기·경품 이벤트는 공모전이 아니다
            if c["dday"] < 0:
                continue
            item = make_item("superookie", "superookie:" + c["id"], c["title"],
                             organizer=c["organizer"], source_url=c["url"],
                             field_texts=[], end=c["end"], status=c["status"])
            out[item["id"]] = item
    return list(out.values())


def enrich_superookie(item):
    pid = item["id"].split(":", 1)[-1]
    html_text = http_get(SR_DETAIL % pid, referer=SR_BASE + "/", timeout=20)
    payload = _flight_text(html_text)
    secs = {}
    for label, body in SR_H3.findall(payload):
        key = _plain(SR_TAG, label)
        val = _plain(SR_TAG, body)
        if key and val and key not in secs and len(key) <= 20:
            secs[key] = val
    def first(*labels):
        for lab in labels:
            if secs.get(lab):
                return secs[lab]
        return None
    # 공모주제만으로는 너무 짧아서, 내용을 설명하는 절을 이어 붙인다
    summary = " ".join(
        v for v in (first("공모주제"), first("공모내용"), first("활동내용"), first("모집내용"))
        if v) or None
    if not summary and secs:
        summary = " · ".join(list(secs.values())[:2])
    official = None
    for m in SR_APPLY.finditer(payload):
        u = normalize_url(_unesc(m.group(1)))
        if u and "superookie.com" not in u:
            official = u
            break
    og = SR_OG.search(html_text)
    period = first("접수기간", "모집기간", "모집일정", "접수일정", "신청기간")
    start, end = parse_range(period) if period else (None, None)
    return {
        "target": cut(tidy_list(first("모집대상", "응모대상", "참가대상", "참가자격")), 160),
        "award": cut(first("시상내역", "시상", "혜택", "지원내역"), 160),
        "summary": cut(summary, SUMMARY_MAX),
        "officialUrl": official,
        "image_url": og.group(1) if og and og.group(1).startswith("http") else None,
        "start": iso(start),
        "end": iso(end),
    }


def _plain(pattern, raw):
    txt = _deflight(html_mod.unescape(pattern.sub(" ", raw or "")))
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt or None


# =====================================================================
#  금융당국 공지 (금융위 · 금감원 · 금융연수원)
# =====================================================================

NOTICE_RANGE = re.compile(
    r"(20\d{2})\s*[.\-/]\s*(\d{1,2})\s*[.\-/]\s*(\d{1,2})\s*[~∼\-]\s*"
    r"(?:(20\d{2})\s*[.\-/]\s*)?(\d{1,2})\s*[.\-/]\s*(\d{1,2})")


def _notice_period(url, referer=None, timeout=20):
    """원문 공고에서 \'2026.11.20 ~ 2026.12.05\' 같은 접수기간을 찾는다."""
    try:
        root = parse_html(http_get(url, referer=referer, timeout=timeout))
        text = root.text()[:20000]
        m = NOTICE_RANGE.search(text)
        if not m:
            return None, None
        sy, sm, sd = int(m.group(1)), int(m.group(2)), int(m.group(3))
        ey = int(m.group(4)) if m.group(4) else sy
        em, ed = int(m.group(5)), int(m.group(6))
        start = datetime.date(sy, sm, sd)
        end = datetime.date(ey, em, ed)
        if end < start:
            end = end.replace(year=end.year + 1)
        if end < today():
            return None, None
        return start, end
    except Exception:
        return None, None


def collect_fsc(deadline=None, detail=True, pages=3):
    out = []
    base = "https://www.fsc.go.kr"
    for board, label in (("no010101", "금융위원회 보도자료"), ("no010104", "금융위원회 알림·채용·입찰")):
        if deadline and time.time() > deadline:
            break
        seen = set()
        link = re.compile(r'<a[^>]+href="(/' + board + r'/(\d+)[^"]*)"[^>]*>(.*?)</a>', re.S)
        for page in range(1, max(1, pages) + 1):
          if deadline and time.time() > deadline:
            break
          page_url = base + "/" + board + (("?curPage=%d" % page) if page > 1 else "")
          try:
            html_text = http_get(page_url, referer=base + "/", timeout=30, retries=1)
          except Exception:
            break
          found_this_page = 0
          for m in link.finditer(html_text):
            seq = m.group(2)
            title = _clean(_html_unescape(SR_TAG.sub(" ", m.group(3))))
            if seq in seen or not is_contest_title(title):
                continue
            seen.add(seq)
            detail_url = base + m.group(1).split("?")[0]
            start = end = None
            if detail:
                start, end = _notice_period(detail_url, referer=base + "/" + board, timeout=30)
            if not end or end < today():
                continue                      # 접수기간을 확인하지 못했거나 이미 끝난 공고
            item = make_item("fsc", "fsc:" + board + ":" + seq, title, organizer="금융위원회",
                             source_url=detail_url, field_texts=[], start=start, end=end,
                             summary=label + (" · 접수기간은 원문 공고에서 확인" if not end else ""),
                             status="공고")
            item["field"] = "FINANCE"
            item["sub"] = classify_finance_sub(item["title"], item["organizer"], None, item["summary"])
            out.append(item)
            found_this_page += 1
          if not found_this_page:
            break
    return out


def collect_fss(deadline=None, detail=True, pages=2):
    out = []
    base = "https://www.fss.or.kr"
    boards = [
        ("/fss/bbs/B0000188/list.do?menuNo=200218", "금융감독원 보도자료", "bodo"),
        ("/fss/bbs/B0000190/list.do?menuNo=200220", "금융감독원 공지사항", "notice"),
        ("/edu/bbs/B0000273/list.do?menuNo=300054", "금감원 e-금융교육 공모전·행사", "edu_event"),
        ("/edu/bbs/B0000269/list.do?menuNo=300062", "금감원 e-금융교육 공지", "edu_notice"),
    ]
    link = re.compile(r'<a[^>]+href="([^"]*view\.do\?[^"]*nttId=(\d+)[^"]*)"[^>]*>(.*?)</a>', re.S)
    for path, label, bkey in boards:
        if deadline and time.time() > deadline:
            break
        seen = set()
        for page in range(1, max(1, pages) + 1):
          if deadline and time.time() > deadline:
            break
          page_url = base + path + (("&pageIndex=%d" % page) if page > 1 else "")
          try:
            html_text = http_get(page_url, referer=base + "/", timeout=25, retries=1)
          except Exception:
            break
          found_this_page = 0
          for m in link.finditer(html_text):
            href = m.group(1).replace("&amp;", "&")
            ntt = m.group(2)
            title = _clean(_html_unescape(SR_TAG.sub(" ", m.group(3))))
            if ntt in seen or not is_contest_title(title):
                continue
            seen.add(ntt)
            if href.startswith("http"):
                url = href
            elif href.startswith("/"):
                url = base + href
            else:
                url = base + path[:path.rfind("/") + 1] + href
            start = end = None
            if detail:
                start, end = _notice_period(url, referer=base + path, timeout=25)
            if not end or end < today():
                continue                      # 접수기간을 확인하지 못했거나 이미 끝난 공고
            item = make_item("fss", "fss:" + bkey + ":" + ntt, title, organizer="금융감독원",
                             source_url=url, field_texts=[], start=start, end=end,
                             summary=label + (" · 접수기간은 원문 공고에서 확인" if not end else ""),
                             status="공고")
            item["field"] = "FINANCE"
            item["sub"] = classify_finance_sub(item["title"], item["organizer"], None, item["summary"])
            out.append(item)
            found_this_page += 1
          if not found_this_page:
            break
    return out


def collect_kbi(deadline=None, detail=True, pages=2):
    out = []
    all_rows = []
    for page in range(1, max(1, pages) + 1):
        form = {"l_pageno": str(page), "l_listscale": "30", "p_sortorder": "2", "p_board_type": "N",
                "p_board_id": "", "board_id": "", "p_searchtype": "all", "p_searchword": "",
                "p_asp_seq": ""}
        try:
            raw = http_post("https://www.kbi.or.kr/platformWeb/Customer.do?cmd=selectBoardList",
                            data=form, referer="https://www.kbi.or.kr/", timeout=25, retries=1)
            all_rows.extend(json.loads(raw).get("ds") or [])
        except Exception:
            break
    view = ("https://www.kbi.or.kr/platformWeb/Customer.do?cmd=openPage"
            "&pageName=customerNoticeView&seq=")
    for row in all_rows:
        if deadline and time.time() > deadline:
            break
        seq = str(row.get("SEQ") or "").strip()
        title = _clean(row.get("TITLE"))
        if not seq or not title or not is_contest_title(title):
            continue
        url = view + seq
        start = end = None
        if detail:
            start, end = _notice_period(url, referer="https://www.kbi.or.kr/", timeout=25)
        if not end or end < today():
            continue                          # 접수기간을 확인하지 못했거나 이미 끝난 공고
        item = make_item("kbi", "kbi:" + seq, title, organizer="한국금융연수원",
                         source_url=url, field_texts=[], start=start, end=end,
                         summary="한국금융연수원 공지사항"
                                 + (" · 접수기간은 원문 공고에서 확인" if not end else ""),
                         status="공고")
        item["field"] = "FINANCE"
        item["sub"] = classify_finance_sub(item["title"], item["organizer"], None, item["summary"])
        out.append(item)
    return out


# =====================================================================
#  주소 다듬기 · 중복 제거
# =====================================================================

URL_TEXT = re.compile(r"(?i)https?://[^\s\"'<>]+")
BARE_URL_TEXT = re.compile(r"(?i)\b(?:[a-z0-9-]+\.)+[a-z]{2,}(?:/[^\s\"'<>]*)?")


# HTML 파서가 '&not_...' 같은 쿼리 값을 '¬_...' 로 바꾸는 경우를 되돌린다
_URL_ENTITY_FIX = {"\u00ac": "&not", "\u00a9": "&copy", "\u00ae": "&reg", "\u00a7": "&sect",
                   "\u00b6": "&para", "\u00d7": "&times", "\u00b0": "&deg", "\u00b1": "&plusmn"}


def normalize_url(raw, blocked_host=None, depth=0):
    if not raw or depth > 2:
        return None
    s = str(raw).replace("&amp;", "&")
    for bad, good in _URL_ENTITY_FIX.items():
        if bad in s:
            s = s.replace(bad, good)
    s = re.sub(r"\s+", "", s).strip()
    if not s or s.startswith("#") or re.search(r"(?i)javascript:", s):
        return None
    if s.startswith("//"):
        s = "https:" + s
    if not re.match(r"(?i)https?://", s):
        if not re.match(r"^([^\s/?#]+\.[^\s/?#]{2,})([/?#].*)?$", s):
            return None
        s = "https://" + s
    try:
        p = urllib.parse.urlsplit(s)
    except Exception:
        return None
    host = (p.hostname or "").lower()
    if not host or "." not in host:
        return None
    if blocked_host and (host == blocked_host or host.endswith("." + blocked_host)):
        q = urllib.parse.parse_qs(p.query)
        for key in ("url", "u", "link", "target"):
            for v in q.get(key, []):
                got = normalize_url(v, blocked_host, depth + 1)
                if got:
                    return got
        return None
    try:
        host_ascii = host.encode("idna").decode("ascii")
    except Exception:
        host_ascii = host
    # 화면에 xn--... 대신 한글 주소가 보이도록 되돌린다(브라우저는 둘 다 같은 곳으로 간다)
    try:
        host_show = host_ascii.encode("ascii").decode("idna")
    except Exception:
        host_show = host_ascii
    netloc = host_show + ((":" + str(p.port)) if p.port else "")
    return urllib.parse.urlunsplit((p.scheme.lower(), netloc, p.path, p.query, ""))[:1000]


def _first_url(text):
    if not text:
        return None
    for m in URL_TEXT.finditer(text):
        u = normalize_url(m.group())
        if u:
            return u
    m = BARE_URL_TEXT.search(text)
    if m:
        return normalize_url(m.group())
    return None


def dedupe_key(title):
    if not title:
        return None
    v = "".join(ch.lower() for ch in title if ch.isalnum())
    return v if len(v) >= 4 else None


def find_owner(index, dk, self_id):
    if not dk:
        return None
    owner = index.get(dk)
    if owner and owner != self_id:
        return owner
    for k, oid in index.items():
        if k == dk or len(k) < 12 or len(dk) < 12:
            continue
        if (k in dk or dk in k) and oid != self_id:
            return oid
    return None


def years_of(title):
    return set(re.findall(r"20\d{2}", title or ""))


def loose_key(title):
    """회차(제1회)·연도·'참가자 모집' 같은 붙임말을 빼고 남긴 제목 키.

    슈퍼루키처럼 다른 사이트 공고를 모아 보여 주는 곳에서 같은 공모전을 걸러낼 때 쓴다.
    """
    if not title:
        return None
    v = title.lower()
    v = re.sub(r"제?\s*\d+\s*회", " ", v)
    v = re.sub(r"20\d{2}\s*년?", " ", v)
    v = re.sub(r"참가자\s*모집|참가\s*모집|모집\s*공고", " ", v)
    return dedupe_key(v)


def loose_match(a, ya, b, yb):
    if not a or not b:
        return False
    if ya and yb and not (ya & yb):
        return False                      # 연도가 다르면 다른 회차
    if a == b:
        return len(a) >= 8
    if len(a) >= 12 and len(b) >= 12 and (a in b or b in a):
        return True
    return False


def find_loose_owner(index, lk, years, self_id):
    if not lk:
        return None
    for other_lk, other_years, oid in index:
        if oid != self_id and loose_match(lk, years, other_lk, other_years):
            return oid
    return None


# =====================================================================
#  같은 공모전인지 견주기 — 사이트만 바뀐 같은 공고를 한 건으로 모은다
# =====================================================================

# 제목에서 빼고 견주는 말 — 어느 사이트에나 붙는 껍데기와 숫자 표기
_TITLE_NOISE = (
    re.compile(r"20\d{2}\s*[~～\-–—]\s*20\d{2}"),                        # 2026-2027
    re.compile(r"20\d{2}\s*년\s*\d{1,2}\s*월(?:\s*\d{1,2}\s*일)?"),       # 2026년 12월 20일
    re.compile(r"20\d{2}\s*[./\-]\s*\d{1,2}\s*[./\-]\s*\d{1,2}\s*일?"),  # 2026.12.20
    re.compile(r"['’`]?\s*\d{2}\s*[./\-]\s*\d{1,2}\s*[./\-]\s*\d{1,2}"),  # ~'26.12.20
    re.compile(r"20\d{2}\s*년?"),                                          # 2026, 2026년
    re.compile(r"제?\s*\d{1,4}\s*회"),                                      # 제6회, 6회
    re.compile(r"제\s*\d{1,3}\s*차"),                                       # 제1차
    re.compile(r"제?\s*\d{1,3}\s*기"),                                       # 제5기, 15기
    re.compile(r"참가비\s*있음"),
    re.compile(r"참가자\s*모집|참가팀\s*모집|참가\s*모집|모집\s*공고|모집|공고"),
    re.compile(r"공모전|공모|콘테스트|컨테스트"),
    re.compile(r"개최|진행|접수|신청|출품|응모|안내|선발"),
    re.compile(r"대학\(원\)생|대학생|대학원생"),
)

# 견줄 때 의미가 없는 낱말(위 규칙으로 다 걷어내지 못한 것)
_TITLE_STOP = frozenset("""
    공모 공모전 콘테스트 모집 참가 참가자 참가팀 응모 출품 접수 신청 공고 개최 진행 안내 선발
    대학생 대학원생 참가비 있음 및 그리고 위한 대한 관련 통한 최대 총
    the and for with of in on a an to
""".split())

_JAMO_ONLY = re.compile(r"^[ㄱ-ㅎㅏ-ㅣ\u1100-\u11ff]+$")


def _title_tokens(title):
    s = unicodedata.normalize("NFKC", title or "").lower()
    s = s.replace("컨텐츠", "콘텐츠").replace("쟈", "자")
    s = re.sub(r"㈜|\(주\)|주식회사", " ", s)
    for pat in _TITLE_NOISE:
        s = pat.sub(" ", s)
    s = re.sub(r"[^0-9a-z가-힣ㄱ-ㅎㅏ-ㅣ\u1100-\u11ff]+", " ", s)
    out = []
    for t in s.split():
        if len(t) < 2 or t.isdigit() or t in _TITLE_STOP or t in out:
            continue
        out.append(t)
    return out


@functools.lru_cache(maxsize=8192)
def title_core(title):
    """제목에서 껍데기를 걷어낸 알맹이 — 낱말 묶음과 붙여 쓴 문자열.

    같은 공모전이라도 사이트마다 연도·회차·'참가자 모집'·'대학생'·'참가비 있음'을
    붙였다 뗐다 하고, '컨텐츠/콘텐츠'·'자뎅/쟈뎅'처럼 적는 법이 다르다.
    """
    toks = _title_tokens(title)
    return {"tokens": tuple(toks), "set": frozenset(toks), "compact": "".join(toks)}


# 공식 페이지 주소 비교 — 수집 사이트 자신의 주소는 공식 페이지가 아니다
_SOURCE_HOSTS = ("wevity.com", "contestkorea.com", "thinkgood.co.kr", "superookie.com")
# 한 곳에 여러 공모전이 올라가는 판(블로그·폼·SNS) — 주소만으로 같은 공고라 하지 않는다
_HUB_HOSTS = ("instagram.com", "blog.naver.com", "cafe.naver.com", "m.site.naver.com",
              "forms.gle", "docs.google.com", "cafe.daum.net", "youtube.com", "facebook.com",
              "x.com", "twitter.com", "tistory.com", "brunch.co.kr", "post.naver.com",
              "linktr.ee", "notion.site", "google.com", "naver.com", "daum.net")
_ROOTISH_PATH = re.compile(r"^/?(?:index|main|home|default)?(?:\.(?:html?|php|do|jsp|asp))?/?$")


def _url_host(raw):
    s = str(raw or "").strip()
    if not s:
        return "", ""
    if not re.match(r"(?i)https?://", s):
        s = "https://" + s
    try:
        p = urllib.parse.urlsplit(s)
    except Exception:                          # noqa: BLE001
        return "", ""
    host = (p.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return host, p.path


def official_url_key(raw):
    """공식 페이지 주소를 견줄 수 있는 열쇠로 바꾼다.

    http/https·www·끝의 / 만 다듬고 물음표 뒤 값은 그대로 둔다(게시판 한 페이지에
    여러 공고가 있어 no=·idx= 같은 값이 다르면 다른 공고다).
    홈페이지 대문처럼 어느 공고인지 알 수 없는 주소는 None.
    """
    if not raw:
        return None
    host, path = _url_host(raw)
    if not host or "." not in host:
        return None
    if any(host == h or host.endswith("." + h) for h in _SOURCE_HOSTS):
        return None
    s = str(raw).strip()
    if not re.match(r"(?i)https?://", s):
        s = "https://" + s
    try:
        query = urllib.parse.urlsplit(s).query
    except Exception:                          # noqa: BLE001
        query = ""
    path = path.rstrip("/")
    if (not path or _ROOTISH_PATH.match(path)) and not query:
        return None
    return host + path + (("?" + query) if query else "")


def _brand_host(raw):
    """공모전 하나를 가리키는 회사·기관 홈페이지의 호스트(블로그·폼·SNS 는 None)."""
    host, _ = _url_host(raw)
    if not host or "." not in host:
        return None
    if any(host == h or host.endswith("." + h) for h in _SOURCE_HOSTS + _HUB_HOSTS):
        return None
    return host


def _org_key(raw):
    s = unicodedata.normalize("NFKC", raw or "").lower()
    s = re.sub(r"㈜|\(주\)|\(사\)|주식회사|사단법인|재단법인", "", s)
    s = re.sub(r"[^0-9a-z가-힣]", "", s)
    if len(s) < 2 or s in ("없음", "주최자", "미정", "기타", "주관", "주최"):
        return None
    return s


def _host_label(raw):
    """공식 페이지 호스트에서 딴 회사·브랜드 이름(adobaRo, eobooks 처럼)."""
    host = _brand_host(raw)
    if not host:
        return None
    parts = [p for p in host.split(".") if p]
    if len(parts) < 2:
        return None
    label = parts[-2]
    return label if len(label) >= 4 and label.isalnum() and not label.isdigit() else None


def _date_of(v):
    if not v:
        return None
    try:
        return datetime.date.fromisoformat(str(v)[:10])
    except Exception:                          # noqa: BLE001
        return None


def _day_gap(a, b):
    da, db = _date_of(a), _date_of(b)
    if not da or not db:
        return None
    return abs((da - db).days)


# 마감일이 이만큼 안쪽이면 같은 공모전으로 본다(사이트마다 하루이틀 다르게 적는다)
DEDUPE_DAY_GAP = 3
# 뼈대가 글자까지 같은데 마감이 이보다 벌어지면 다른 회차로 본다
DEDUPE_SAME_DAYS = 120


def same_contest(a, b):
    """두 공고가 같은 공모전이면 근거 이름을, 아니면 None 을 돌려준다.

    a·b 는 {'title','end','ou','org'} 를 담은 dict(item_view·static_view 참고).
    이름이 비슷하다는 것만으로는 합치지 않는다 — '부암국제음악콩쿠르'와
    '빈국제음악콩쿠르', '문학동아 신인상'과 '5·18문학상 신인상'은 다른 공모전이다.
    """
    ta, tb = a.get("title") or "", b.get("title") or ""
    if not ta or not tb:
        return None
    ya, yb = years_of(ta), years_of(tb)
    years_ok = not (ya and yb and not (ya & yb))
    org_ok = _same_org(a.get("org"), b.get("org"))
    gap = _day_gap(a.get("end"), b.get("end"))
    near = gap is not None and gap <= DEDUPE_DAY_GAP

    # 1) 공식 페이지 주소가 같다
    ka, kb = official_url_key(a.get("ou")), official_url_key(b.get("ou"))
    if ka and ka == kb and (years_ok or org_ok or gap is None or gap <= 30):
        return "official-url"
    # 2) 회사·기관 홈페이지가 같고 주최·마감까지 같다(영문·국문 제목이 다른 경우)
    ha = _brand_host(a.get("ou"))
    if ha and ha == _brand_host(b.get("ou")) and org_ok and gap == 0:
        return "official-host"

    if ya and yb and not (ya & yb) and not org_ok:
        return None                            # 연도가 다르면 다른 회차(주최가 같으면 예외)

    ca, cb = title_core(ta), title_core(tb)
    A, B = ca["set"], cb["set"]
    if not A or not B:
        return None

    # 3) 띄어쓰기만 다른 같은 제목
    if ca["compact"] == cb["compact"] and len(ca["compact"]) >= 6:
        if gap is None or gap <= DEDUPE_SAME_DAYS:
            return "title-equal"
    if len(ca["compact"]) <= len(cb["compact"]):
        small, big, cs, cl = A, B, ca["compact"], cb["compact"]
    else:
        small, big, cs, cl = B, A, cb["compact"], ca["compact"]

    # 4) 한쪽 제목이 다른 쪽을 통째로 담고 있다(부제·주최를 덧붙인 경우)
    if near and len(cs) >= 6 and len(small) >= 2 and cs in cl:
        return "title-contained"
    # 5) 낱말은 다 들어 있는데 순서만 다르다
    if near and small and small <= big and (len(small) >= 2 or max(len(t) for t in small) >= 5):
        return "title-tokens"
    # 6) 낱말 대부분이 겹친다(띄어쓰기·조사 차이)
    inter = A & B
    m = min(len(A), len(B))
    if near and m >= 3 and len(inter) >= 3 and len(inter) / m >= 0.7:
        return "title-overlap"
    # 7) 초성 약어(ㅂㅇㅅㅁ)처럼 그 공모전에만 쓰는 낱말이 겹친다
    if near and len(inter) >= 2 and any(_JAMO_ONLY.match(t) and len(t) >= 2 for t in inter):
        return "title-jamo"
    # 8) 한쪽 공식 주소의 회사 이름이 다른 쪽 제목·주최에 그대로 보인다
    #    (adobaRo AI 숏폼 공모전 ↔ 2027 Beyond Your Imagination AI 숏폼 콘테스트)
    if near:
        for raw, otitle, oorg in ((a.get("ou"), tb, b.get("org")),
                                  (b.get("ou"), ta, a.get("org"))):
            label = _host_label(raw)
            if not label:
                continue
            blob = title_core(otitle)["compact"] + (_org_key(oorg) or "")
            if label in blob:
                return "official-brand"
    return None


def _same_org(x, y):
    a, b = _org_key(x), _org_key(y)
    return bool(a and b and a == b)


def item_view(it):
    """수집기 항목 → 중복 판단에 쓰는 값(제목·마감·공식주소·주최)."""
    return {"title": it.get("title"), "end": it.get("end"),
            "ou": it.get("officialUrl") or it.get("official_url"),
            "org": it.get("organizer")}


def static_view(it):
    """data/contests.json 의 짧은 키 항목 → 중복 판단에 쓰는 값."""
    return {"title": it.get("t"), "end": it.get("ed"),
            "ou": it.get("ou"), "org": it.get("o")}


def source_rank(key):
    try:
        return SOURCE_PRIORITY.index(key)
    except ValueError:
        return len(SOURCE_PRIORITY)


# 남길 항목의 빈 칸을 버릴 항목의 값으로 채울 때 보는 칸
ITEM_FIELDS = {"organizer": ("organizer",), "target": ("target",), "award": ("award",),
               "summary": ("summary",), "image_url": ("image_url",),
               "officialUrl": ("officialUrl", "official_url"), "source_url": ("source_url",)}


def absorb_fields(target, other, aliases=None, start_key="start", end_key="end"):
    """버릴 중복 공고에만 있는 값으로 남길 공고의 빈 칸을 채운다.

    기간은 마감이 늦은 쪽, 시작이 빠른 쪽을 남긴다(한 사이트가 사전등록만 적어
    마감을 일찍 적는 경우가 있어, 늦은 쪽을 남겨야 접수중인 공고가 사라지지 않는다).
    """
    for name, keys in (aliases or ITEM_FIELDS).items():
        for k in keys:
            if not target.get(k) and other.get(k):
                target[k] = other[k]
                break
    ends = [str(target.get(end_key))[:10]] if target.get(end_key) else []
    if other.get(end_key):
        ends.append(str(other.get(end_key))[:10])
    if ends:
        target[end_key] = max(ends)
    starts = [str(target.get(start_key))[:10]] if target.get(start_key) else []
    if other.get(start_key):
        starts.append(str(other.get(start_key))[:10])
    if starts:
        target[start_key] = min(starts)
    return target


def dedupe_items(items, view=None, rank=None, absorb=None, label=None):
    """같은 공모전이면 한 건만 남긴다.

    rank(item) 이 작을수록 대표가 된다(같으면 먼저 온 항목). absorb(남길 항목, 버릴 항목)로
    버리는 쪽에만 있는 값(공식주소·포스터·상세)을 남기는 쪽에 채운다.
    돌려주는 값은 (남긴 목록, 합친 기록 목록).
    """
    view = view or item_view
    rank = rank or (lambda it: 0)
    label = label or (lambda it: it.get("id") or it.get("t"))
    ordered = sorted(items, key=rank)          # 안정 정렬이라 같은 순위는 먼저 온 쪽이 대표
    kept, seen, merged = [], [], []
    for it in ordered:
        v = view(it)
        hit = None
        for kv, owner in seen:
            reason = same_contest(v, kv)
            if reason:
                hit = (owner, reason)
                break
        if hit:
            owner, reason = hit
            if absorb:
                absorb(owner, it)
            merged.append({"kept": label(owner), "dropped": label(it), "reason": reason})
            continue
        kept.append(it)
        seen.append((v, it))
    return kept, merged


# =====================================================================
#  전체 수집
# =====================================================================

def collect_source(key, pages=None, search=True, detail=True, deadline=None):
    """소스 하나를 수집한다. key 는 SOURCE_GROUPS 의 묶음 이름도 받는다."""
    started = time.time()
    report = {"source": key, "items": 0, "error": None, "elapsed": 0}
    items = []
    try:
        if key == "wevity":
            items = collect_wevity(pages or 3, search=search, deadline=deadline)
        elif key == "contestkorea":
            items = collect_contestkorea(pages or 3, search=search, deadline=deadline)
        elif key == "thinkgood":
            items = collect_thinkgood(pages or 2, search=search, deadline=deadline)
        elif key == "superookie":
            items = collect_superookie(pages or 2, deadline=deadline)
        elif key == "fsc":
            items = collect_fsc(deadline=deadline, detail=detail, pages=pages or 3)
        elif key == "fss":
            items = collect_fss(deadline=deadline, detail=detail, pages=pages or 2)
        elif key == "kbi":
            items = collect_kbi(deadline=deadline, detail=detail, pages=pages or 2)
        elif key == "finance":
            items = (collect_fsc(deadline=deadline, detail=detail, pages=pages or 3)
                     + collect_fss(deadline=deadline, detail=detail, pages=pages or 2)
                     + collect_kbi(deadline=deadline, detail=detail, pages=pages or 2))
        elif key in SOURCE_GROUPS:
            for sub in SOURCE_GROUPS[key]:
                items.extend(collect_source(sub, pages, search, detail, deadline)[0])
        else:
            report["error"] = "알 수 없는 소스"
    except Exception as e:                  # noqa: BLE001
        report["error"] = "%s: %s" % (type(e).__name__, e)
    report["items"] = len(items)
    report["elapsed"] = round(time.time() - started, 1)
    return items, report


ENRICHERS = {
    "wevity": enrich_wevity,
    "contestkorea": enrich_contestkorea,
    "thinkgood": enrich_thinkgood,
    "superookie": enrich_superookie,
}


def enrich_item(item, timeout=20):
    fn = ENRICHERS.get(item["source_key"])
    if not fn:
        return {}
    try:
        return fn(item) or {}
    except Exception:
        return {}


def apply_detail(item, patch):
    """상세 페이지에서 읽은 값으로 빈 칸을 채운다(이미 있는 값은 유지)."""
    if not patch:
        return False
    changed = False
    for k in ("organizer", "target", "award", "summary", "image_url", "officialUrl"):
        v = patch.get(k)
        if not v:
            continue
        cur = item.get(k)
        if k in ("image_url", "officialUrl"):
            if not cur:
                item[k] = v
                changed = True
        else:
            # 요약은 상세 본문이 목록의 '분야 : ...' 보다 길고 실제 내용일 때만 교체
            if not cur or (k == "summary" and len(v) > len(cur) + 10):
                item[k] = v
                changed = True
    if patch.get("start") and not item.get("start"):
        item["start"] = patch["start"]
        changed = True
    if patch.get("end"):
        item["end"] = patch["end"]
        changed = True
    return changed


def item_filled(it):
    """상세 칸이 얼마나 채워졌는지 — 같은 공모전이면 더 채워진 쪽을 남긴다."""
    return sum(1 for k in ("organizer", "officialUrl", "image_url", "target", "award", "summary")
               if it.get(k))


def dedupe_collected(pool):
    """수집한 항목 전체에서 사이트만 바른 같은 공모전을 한 건으로 모은다."""
    return dedupe_items(pool, view=item_view,
                        rank=lambda it: (source_rank(it.get("source_key")), -item_filled(it)),
                        absorb=absorb_fields, label=lambda it: it.get("id"))


def collect_all(pages=None, search=True, enrich=True, enrich_limit=400, deadline=None,
                on_source=None, log=None):
    """모든 소스를 순서대로 수집하고 중복을 제거해 하나의 목록으로 돌려준다."""
    order = list(SOURCE_PRIORITY)
    pages_of = {"wevity": (pages or 4), "contestkorea": (pages or 3), "thinkgood": (pages or 3),
                "superookie": (pages or 3)}
    pool, report = [], []
    for key in order:
        if deadline and time.time() > deadline:
            break
        items, rep = collect_source(key, pages_of.get(key), search=search,
                                    detail=True, deadline=deadline)
        rep["items"] = len(items)
        pool.extend(items)
        report.append(rep)

    kept, merged = dedupe_collected(pool)
    counts = {}
    for it in kept:
        key = it.get("source_key")
        counts[key] = counts.get(key, 0) + 1
    for rep in report:
        rep["added"] = counts.get(rep["source"], 0)
        if log:
            log("수집 %s — %d건(중복 제외 후 %d건) %.1fs%s"
                % (SOURCE_NAMES.get(rep["source"], rep["source"]), rep["items"], rep["added"],
                   rep["elapsed"], (" / " + rep["error"]) if rep["error"] else ""))
        if on_source:
            on_source(rep["source"], rep)
    if merged and log:
        log("사이트만 바른 같은 공모전 %d건을 한 건으로 합쳤다" % len(merged))

    items = kept
    items.sort(key=lambda x: (x.get("end") or "9999-12-31", x.get("title") or ""))
    if enrich and enrich_limit > 0:
        done = 0
        for it in items:
            if deadline and time.time() > deadline:
                break
            if done >= enrich_limit:
                break
            if it["source_key"] not in ENRICHERS:
                continue
            patch = enrich_item(it)
            apply_detail(it, patch)
            it["detail_at"] = datetime.datetime.now(KST).strftime("%Y-%m-%d %H:%M")
            done += 1
            if log and done % 20 == 0:
                log("상세 보강 %d건 완료" % done)
            time.sleep(0.25)
        if log:
            log("상세 보강 마무리 — %d건" % done)

    # 상세 보강으로 주최·기간이 바뀌었을 수 있으니 분류를 다시 계산한다
    for it in items:
        it["field"] = classify_field(it["title"], it.get("category_text"), it.get("organizer"))
        it["sub"] = (classify_finance_sub(it["title"], it.get("organizer"), it.get("target"),
                                          it.get("summary"))
                     if it["field"] == "FINANCE" else None)
    return items, report


# =====================================================================
#  화면용 요약
# =====================================================================

def to_row(item):
    """SQLite 저장용 튜플"""
    return (
        item["id"], item["title"], item.get("organizer"), item["source_key"], item["source_name"],
        item.get("source_url"), item.get("officialUrl"), item.get("category_text"),
        item.get("target"), item.get("award"), item.get("summary"), item.get("image_url"),
        item.get("start"), item.get("end"), item.get("status"), item["field"], item.get("sub"),
        item.get("detail_at") or datetime.datetime.now(KST).strftime("%Y-%m-%d %H:%M"),
    )


if __name__ == "__main__":
    import sys
    log = lambda s: print(s, flush=True)
    t0 = time.time()
    items, rep = collect_all(log=log)
    log("총 %d건 · %.1f초" % (len(items), time.time() - t0))
    if "--json" in sys.argv:
        path = sys.argv[sys.argv.index("--json") + 1]
        with open(path, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, indent=1)
        log("저장 %s" % path)
