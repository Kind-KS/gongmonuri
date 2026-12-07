# 공모누리 · 공모전 레이더 (정적 웹앱)

위비티 · 콘테스트코리아 · 씽굿 · 슈퍼루키 · 금융위원회 · 금융감독원 · 한국금융연수원에 공개된
접수중 공모전을 모아 보여 주는 정적 웹사이트입니다. 서버·DB 없이 `data/contests.json` 한 파일만 읽고,
GitHub Actions 가 하루 3번 목록을 갱신하면 Vercel 이 자동으로 다시 배포합니다. 비용 0원.

## 구성

```
index.html                     화면 (전체 목록 · 공고달력 · 관심 · 상세 ?id=)
data/contests.json             수집 결과 (이 파일만 갱신하면 화면이 바뀐다)
scripts/crawler.py             수집기 (위비티·콘테스트코리아·씽굿·슈퍼루키·금융당국)
scripts/scrape_contests.py     수집 실행 + 이전 자료와 병합 → data/contests.json
.github/workflows/scrape.yml   매일 06:00·14:00·20:00(KST) 자동 수집·커밋
vercel.json                    캐시·보안 헤더
tests/local_check.py           로컬 화면 점검(Playwright, 선택)
```

데이터 항목은 짧은 키를 씁니다: `t` 제목, `o` 주최, `f` 분야, `sf` 금융 세부, `sd`/`ed` 접수 시작/마감,
`st` 상태, `u` 수집 사이트 주소, `ou` 공식 원문, `img` 포스터, `x` 대상, `aw` 시상, `sm` 요약.

## 로컬에서 보기

```bash
python3 -m http.server 8787      # 이 폴더에서
# 브라우저에서 http://127.0.0.1:8787/
```

`index.html` 을 파일로 바로 열면 `fetch` 가 막히므로 위처럼 간이 서버로 엽니다.

## 데이터 갱신

```bash
pip install -r requirements.txt
python3 scripts/scrape_contests.py                  # 전체 수집(약 3~5분)
python3 scripts/scrape_contests.py --enrich-only     # 수집 없이 빈 상세만 마저 채우기
python3 scripts/scrape_contests.py --sources thinkgood --pages 1 --no-enrich   # 빠른 확인
```

- 이미 마감된 공고는 빼고, **이전 실행에서 받아 둔 공고는 마감 전까지 유지**합니다(목록에서 잠깐 빠져도 사라지지 않게).
- 상세 페이지(요약·대상·시상·포스터)는 하루 한 번까지만 다시 열어 채웁니다.
- 개인정보·API 키·비밀번호는 쓰지 않습니다. 공개된 공고 페이지만 읽습니다.

## GitHub 에 올리기

이 폴더는 이미 `git init` 과 첫 커밋이 되어 있습니다(원격은 아직 없음).

```bash
git remote add origin https://github.com/<계정>/<저장소>.git
git branch -M main
git push -u origin main
```

- **Public 저장소**로 두면 Actions 실행 시간이 무제한 무료입니다(Private 은 월 2,000분, 이 작업은 월 100~200분).
- 공개 저장소에 올려도 되는 것은 공개 공고 정보와 코드뿐입니다. 키·토큰은 이 저장소에 없습니다.
- 올린 뒤 저장소 **Actions** 탭에서 `공모전 수집 → Vercel 재배포` 를 한 번 `Run workflow` 로 실행해 보세요.
- 스케줄은 UTC 기준 `0 21,5,11 * * *` = 한국시간 06:00 · 14:00 · 20:00 입니다. GitHub 사정으로 수 분~수십 분 늦을 수 있습니다.

## Vercel 에 배포

1. [vercel.com](https://vercel.com) → **Add New… → Project** → 방금 만든 GitHub 저장소 선택
2. Framework Preset **Other**, Build Command·Output Directory **비워 두기** (정적 파일 그대로 배포)
3. **Deploy** → `https://<프로젝트>.vercel.app` 주소가 나옵니다
4. 이후 Actions 가 `data/contests.json` 을 커밋하면 Vercel 이 자동으로 다시 배포합니다

Vercel 무료(Hobby) 플랜은 개인·비상업용입니다. 이 사이트는 광고·결제 없이 개인이 쓰는 용도입니다.

## 화면 기능

- **전체 목록**: 기간(D-3·오늘 마감) · 분야(금융/경제 5개 세부 포함) · 출처 · 키워드 필터, 24건씩 더 보기
- **공고달력**: 마감일 기준 월간 달력, 날짜를 누르면 그날 마감 목록
- **관심 공모전**: 별표를 누르면 브라우저 `localStorage` 에 저장(기기별)
- **상세**: `?id=` 주소로 바로 열립니다. 공유·북마크 가능. 공식 원문 링크와 주소 복사

## 알아 둘 점

- 포스터는 각 사이트 이미지 주소를 그대로 불러옵니다(핫링크). 사이트가 막거나 지우면 타일이 주최명으로 대체됩니다.
- 금융위원회·금융감독원·한국금융연수원은 공모전 공고가 있을 때만 목록에 나옵니다(현재 0건).
- 분류·마감일은 자동 추정이라 틀릴 수 있습니다. 지원 전에 원문 공고를 확인하세요.
- 공고 내용·포스터의 권리는 각 주최와 수집 사이트에 있습니다.
