# fetch-lrc 테스트 기록

실행일: 2026-11-18
환경: Apple M1, RAM 8GB, macOS, Python 3.15.2, ffmpeg/ffprobe (`/opt/homebrew/bin`)
네트워크: LRCLIB 공개 API (`https://lrclib.net/api`)

## 테스트 곡

| 역할 | 곡 | 로컬 파일 | 길이 | 출처 |
|------|-----|-----------|------|------|
| 한국어, 앨범 버전 | IU - Celebrity | `IU - Celebrity.m4a` (AAC, 태그 없음) | 195.7초 | YouTube 공식 오디오 |
| 영어, 태그 없음 | Imagine Dragons - Thunder | `Imagine Dragons - Thunder.m4a` (AAC, 태그 없음) | 183.4초 | YouTube `GtEvysh1654` |
| 한국어, MV 버전 | IU - Celebrity | `IU - Celebrity.m4a` (MV, 198.1초) | 198.1초 | YouTube `0-q1KafFCLU` |

두 곡 모두 태그를 비웠다. 파일명 `아티스트 - 제목` 파싱 경로를 검증하기 위해서다. MV 버전은 길이 불일치 케이스용이다.

## 결과 요약

| 케이스 | 기대 | 실제 | 판정 |
|--------|------|------|------|
| IU 앨범 버전 (195.7초) | 길이 일치 → synced `.lrc` 생성 | `lrclib-synced`, id 2116041, 51줄, exit 0 | 통과 |
| Thunder (183.4초) | 태그 없이 파일명 파싱 후 생성 | `lrclib-synced`, id 3721096, 54줄, exit 0 | 통과 |
| IU MV 버전 (198.1초) | 길이 불일치 → 저장 안 함 | `196.0초` vs `198.1초` 2.1초 차이 메시지, exit 4, `.lrc` 미생성 | 통과 |
| IU 재실행 | `.lrc.bak` 백업 | `IU - Celebrity.lrc.bak` 생성, 내용 보존 | 통과 |
| `--lyrics` 일반 가사(타임스탬프 없음) | 거부, 파일 미생성 | `타임스탬프가 없음... 저장하지 않는다.`, exit 2 | 통과 |
| 감소 타임스탬프 `--lyrics` | 중단, 파일 미생성 | `타임스탬프가 감소하는 줄: [00:05.00] b`, exit 3 | 통과 |
| 마지막 타임스탬프가 곡 길이 초과 | 중단 | 길이(198.1초) 1초 초과 메시지, exit 3 | 통과 |
| 메타데이터 없는 미등록 곡 | 중단, 가사 요청 | exit 2, `.lrc` 미생성 | 통과 |

## 타이밍 대조: 곡 전체 길이만

줄별 오프셋은 재지 않는다. 아래 길이 비교가 유일한 타이밍 검증이다.

| 곡 | 로컬 길이 | LRCLIB 길이 | 차이 | 저장 |
|----|-----------|-------------|------|------|
| IU - Celebrity (앨범) | 195.7초 | 196.0초 | 0.3초 | 함 |
| Imagine Dragons - Thunder | 183.4초 | 183.0초 | 0.4초 | 함 |
| IU - Celebrity (MV) | 198.1초 | 196.0초 | 2.1초 | 거부 |

## 구조 검증 (자체 파서)

| 곡 | 타임스탬프 줄 수 | 단조 증가 | 마지막 타임스탬프 | 곡 길이 | CRLF |
|----|------------------|-----------|-------------------|---------|------|
| IU - Celebrity | 51 | True | 191.37초 | 195.7초 | 없음 |
| Imagine Dragons - Thunder | 54 | True | 170.67초 | 183.4초 | 없음 |

## 가사 내용 대조

`.lrc`에서 뽑은 줄이 실제 곡 가사와 일치하는지만 눈으로 확인했다. 시각 대조는 하지 않았다.

IU - Celebrity: `세상의 모서리` / `You are my celebrity` / `보이니 그 유일함이 얼마나` / `발자국마다 이어진 별자리`
Imagine Dragons - Thunder: `Just a young gun with a quick fuse` / `Fit the box, fit the mold, have a seat` / `Thunder, feel the thunder` / `Lightning then the thunder`

두 곡 모두 후렴 반복 구간이 각 위치에 맞게 들어갔고, 가사 전문이 원곡과 일치한다.

## 처리 시간

LRCLIB 조회만 하므로 곡당 1초 미만이다.

```
IU - Celebrity: 0.73초 total (0.10 user)
```

## 조회 적중률 개선 (#23) 재검증

실행일: 2026-12-08. 원본 테스트 음원은 임시 폴더 정리로 사라져, 정확한 길이·태그의 합성 m4a 픽스처로 재측정했다. LRCLIB 조회는 태그·길이만 보므로 음원 내용은 무관하다.

하네스: 15케이스, **15/15 통과**.

| 케이스 | 기대 | 결과 |
|--------|------|------|
| 태그 정확 (195.7초) | 0 | 0, id 2116041 |
| 재실행 | 0 | 0, `.lrc.bak` 생성 |
| NFD 한글 태그 | 0 | 0, 검색 폴백으로 id 36047219 |
| 태그 곡명 `05 - Celebrity` | 0 | 0, id 2116041 |
| 파일명 `IU - 05 - Celebrity` | 0 | 0, id 2116041 |
| 앨범 태그 불일치 | 0 | 0, 앨범 없이 재시도해 id 2116041 |
| 태그 없음, 파일명 파싱 | 0 | 0, id 3721096 |
| 길이 불일치 198.1초 | 4 | 4, 2.1초 차이 메시지 |
| 근접 후보 192.0초 | 4 | 4, 후보 3개(3.0초 차) 출력 |
| 미등록 곡 | 2 | 2 |
| `--lyrics` 싱크 가사 | 0 | 0, `--out` 파일 생성 |
| `--lyrics` 일반 가사 | 2 | 2 |
| `--lyrics` 감소 타임스탬프 | 3 | 3 |
| `--lyrics` 길이 초과 | 3 | 3 |
| 음원 없음 | 1 | 1 |

개선 항목: NFC 정규화, 트랙 번호 곡명 변형, 앨범 없는 `/api/get` 재시도, 검색 다전략(q 2종·구조화·곡명만) + id 중복 제거, 후보 점수화(싱크 우선·길이 근접순), ±2~5초 근접 후보 exit 4 보고, 429/503 `Retry-After` 준수, ffprobe stream 태그 폴백.

## 검증하지 못한 것

- **줄별 시각 오프셋은 확인하지 않았다.** 길이 비교만 한다는 방침에 따른 것이다. 정확도는 DB 값에 의존한다.
- LRCLIB이 plain만 제공하는 실제 곡, 검색 폴백이 다른 버전을 잡는 경우는 실측하지 않았다.
- Windows/Linux, ffprobe 미설치 환경은 확인하지 않았다.
- `Retry-After` 경로(429/503)는 실제로 응답을 받아 보지 못했다.

## LyricsDB 1순위 재검증 (#26)

실행일: 2026-12-14. 시스템 Python 3.9.6(`/usr/bin/python3`)으로 실제 라이브러리 곡 4곡을 임시 `--out`으로 실행했다.

| 곡 | 기대 | 실제 | 판정 |
|----|------|------|------|
| NCT DREAM - Dream After Dream (207.1초) | 로마자가 아닌 한글 원문 | `lyricsdb-lrc`, 58줄, exit 0, 첫 줄 `I say`, 한글 51줄 | 통과 |
| 예지 (ITZY) - Air (194.8초) | iTunes `YEJI` 경유 원문 | `lyricsdb-lrc`, 55줄, exit 0, 첫 줄 `Every last breath`, 마지막 `(Takin' my takin' my )` | 통과 |
| NEXZ (넥스지) - SAUCIN’ (182.4초) | 올바른 곡 가사 | `lyricsdb-lrc`, 88줄, exit 0, 첫 줄 `Yeah, we saucin'` | 통과 |
| KEYVITUP(키빗업) - KEYVITUP (166.1초) | 올바른 곡 가사 | `lyricsdb-lrc`, 57줄, exit 0, 첫 줄 `I'm a jet setter` | 통과 |

함정과 가드:

- LyricsDB `format=lrc`는 원문·중국어 번역·로마자 줄을 같은 타임스탬프로 섞어 준다. 로마자 줄은 원문보다 늦게 오거나 다음 원문 뒤에 끼어 오므로, 같은 시각 그룹에 한글 원문이 있으면 한글 없는 줄은 로마자로 본다. 타임스탬프가 거꾸로 가는 줄도 버린다.
- `예지 (ITZY)` 태그는 카탈로그의 `YEJI`로만 들어간다. `artist_variants`만으로는 못 찾고 iTunes Search(괄호 밖 이름, KR→US)로 라틴 표기를 보강한다.
- 제목 단독 질의는 다른 아티스트 곡을 ±2초에 잡을 수 있다(예: Shawn Mendes - Air). LRCLIB 폴백에서 아티스트 불일치 후보는 채택하지 않는다.

<<<<<<< HEAD

## 제목 괄호 변형 + 미보유 일괄 채우기 재검증 (#26 후속)

실행일: 2026-12-14. `title_variants`에 괄호 병기(`띠로리 (DDI RO RI)` → 괄호 밖·괄호 안·제거본)를 넣고, LyricsDB 조회를 곡명 변형까지 돌리도록 고쳤다.

- MEOVV (미야오) - 띠로리 (DDI RO RI) (199.0초): `lyricsdb-lrc`, 55줄, exit 0. 첫 줄 `What's the deal?`, 마지막 `You hear that DDI RO RI`.
- lrc 없던 39곡 일괄 재실행 결과: LyricsDB로 19곡 채움. 남은 20곡 중 3곡은 타 소스 길이가 파일과 달라(±2초 초과) 넣지 않았다: DAILY-DIRECTION - DOWN WITH IT(161.0초 vs 소스 169초·232초), IVE - Odd (GAEUL Solo)(90.1초 vs 162.8초 — 전곡/솔로 버전 차이로 추정). 나머지 17곡은 LyricsDB·LRCLIB 모두 싱크 가사 없음(plain만 있거나 미등록)이라 저장하지 않았다.
- 교훈: 파일 길이와 싱크 가사 길이가 어긋나면 억지로 붙이지 않는다. 맞는 버전을 받으면 그때 채운다.
=======
>>>>>>> origin/main
