#!/usr/bin/env python3
"""오디오 옆에 Navidrome 사이드카 .lrc 파일을 만든다.

LRCLIB나 사용자가 준 가사를 그대로 옮겨 적기만 한다.
전사, 강제 정렬, 타임스탬프 생성은 하지 않는다.
"""
import argparse
import json
import random
import re
import shutil
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

FFPROBE = shutil.which("ffprobe") or "/opt/homebrew/bin/ffprobe"
API = "https://lrclib.net/api"
LYRICSDB_API = "https://lyricsdb.kollod.dev/api"
USER_AGENT = "fetch-lrc/1.0 (https://github.com/ludens/my-skills)"
TIME_TAG = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")
DURATION_TOLERANCE = 2.0
NEAR_MISS_TOLERANCE = 5.0


def die(code, message):
    print(message, file=sys.stderr)
    sys.exit(code)


def nfc(text):
    """LRCLIB 비교는 문자열 그대로라 macOS의 NFD 한글을 NFC로 맞춘다."""
    return unicodedata.normalize("NFC", text or "").strip()


def title_variants(title):
    """곡명 조회 변형. 원문이 항상 첫 번째다.

    '띠로리 (DDI RO RI)'처럼 괄호 병기가 붙으면 괄호 밖·괄호 안·괄호 제거본을 변형으로 만든다.
    카탈로그가 'DDI RO RI'만으로 등록된 곡을 찾기 위한 것.
    """
    variants = [title]
    cleaned = re.sub(r"^\s*\d{1,3}\s*[-–.]\s+", "", title).strip()
    if cleaned and cleaned not in variants:
        variants.append(cleaned)
    match = re.match(r"^(.*?)\s*\(([^()]*)\)\s*$", cleaned)
    if match:
        for candidate in (match.group(1).strip(), match.group(2).strip()):
            if candidate and candidate not in variants:
                variants.append(candidate)
        stripped = re.sub(r"\s*\([^()]*\)\s*$", "", cleaned).strip()
        if stripped and stripped not in variants:
            variants.append(stripped)
    return variants


def artist_variants(artist):
    """태그의 'MEOVV (미야오)'처럼 괄호가 붙은 아티스트명에서 검색용 변형을 만든다."""
    variants = [artist]
    match = re.match(r"^(.*?)\s*\(([^()]*)\)\s*$", artist)
    if match:
        for candidate in (match.group(1).strip(), match.group(2).strip()):
            if candidate and candidate not in variants:
                variants.append(candidate)
    return variants


def retry_delay(value, default=2.0):
    """Retry-After(초)를 1~60초로 제한한다."""
    try:
        return min(max(float(value), 1.0), 60.0)
    except (TypeError, ValueError):
        return default


def probe(audio):
    """ffprobe로 태그와 길이를 읽는다. 태그가 없으면 파일명에서 유추한다."""
    try:
        raw = subprocess.run(
            [FFPROBE, "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", str(audio)],
            capture_output=True, text=True, check=True,
        ).stdout
        data = json.loads(raw)
        fmt = data["format"]
    except (subprocess.CalledProcessError, json.JSONDecodeError, KeyError) as exc:
        die(1, f"ffprobe 실패: {audio}: {exc}")

    # stream 태그(m4a의 ©nam 등)도 읽고 format 태그가 우선한다.
    tags = {}
    for stream in data.get("streams") or []:
        for key, value in (stream.get("tags") or {}).items():
            tags.setdefault(key.lower(), value)
    for key, value in (fmt.get("tags") or {}).items():
        tags[key.lower()] = value
    title, artist = tags.get("title"), tags.get("artist") or tags.get("album_artist")
    if not title or not artist:
        parts = Path(audio).stem.split(" - ", 1)
        if len(parts) != 2 or not parts[0].strip() or not parts[1].strip():
            die(1, f"제목/아티스트 태그가 없고 파일명도 'Artist - Title' 형식이 아님: {audio.name}")
        artist = artist or parts[0].strip()
        title = title or parts[1].strip()

    duration = fmt.get("duration")
    if not duration:
        die(1, f"ffprobe 결과에 duration이 없음: {audio}")
    return {"title": nfc(title), "artist": nfc(artist), "album": nfc(tags.get("album")) or None,
            "duration": float(duration)}


def fetch_json(url, warnings):
    """LRCLIB GET. 404는 정상적인 '없음', 그 외 오류는 1회 재시도 후 포기."""
    error, delay = None, 2.0
    for attempt in (0, 1):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(request, timeout=20) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            error = f"HTTP {exc.code}"
            if exc.code in (429, 503):
                delay = retry_delay(exc.headers.get("Retry-After") if exc.headers else None)
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            error = str(exc)
        if attempt == 0:
            time.sleep(delay + random.uniform(0, delay * 0.3))
    warnings.append(f"LRCLIB 요청 실패({error})")
    return None


def fetch_text(url, warnings):
    """LyricsDB의 format=lrc 텍스트 GET. 실패 시 None."""
    try:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.read().decode("utf-8", "replace")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        warnings.append(f"LyricsDB 요청 실패({exc})")
        return None


def hangul_chars(text):
    return sum(1 for ch in text if "가" <= ch <= "힣")


def filter_original_lrc(text, want_hangul):
    """LyricsDB format=lrc는 원문·번역·로마자 줄을 같은 타임스탬프로 섞어 준다. 원문만 남긴다.

    같은 타임스탬프 그룹 안에서 판정한다. 한글 줄이 있는 그룹은 한글 줄만 남기고,
    없는 그룹은 중국어 번역 줄만 제외한다 — 그래서 영어 후렴/인트로가 통째로 사라지지 않는다.
    크레딧 줄(词：/曲：)은 항상 제외한다. 그룹 순서와 그룹 안 순서는 원문을 그대로 유지한다.
    """
    parsed = []
    for line in text.splitlines():
        line = line.rstrip()
        match = TIME_TAG.match(line)
        if not match:
            continue
        body = line[match.end():].strip()
        if not body or body.startswith(("词", "曲")) or re.match(r"^(作词|作曲|词|曲)\s*[:：]", body):
            continue
        parsed.append((timestamps(line)[0], line, body))

    def is_translation(body):
        return any("一" <= ch <= "鿿" for ch in body) and not hangul_chars(body)

    def romanized_like(body):
        """한국어 로마자 음절 분리 줄('ddo bu reo ...', 'zal bwa u rin ...')을 제외한다.

        영어 원문 줄('Yeah, we saucin'')은 살린다. 로마자 줄은 소문자 음절 조각이
        많고, 영어 단어로 보이는 토큰이 거의 없는 쪽으로 쏠린다.
        """
        if hangul_chars(body) or is_translation(body):
            return False
        words = [w for w in re.findall(r"[A-Za-z]+(?:'[A-Za-z]+)?", body)]
        if len(words) < 4:
            return False
        small = [w for w in words if w.islower() and len(w) <= 4]
        return len(small) >= len(words) * 2 // 3 and len(small) >= 3

    def junk_like(body):
        """한글 1~2글자 음절 조각('dwae', 'ge')과 로마자 분리 줄을 제외한다."""
        if hangul_chars(body) or is_translation(body):
            return False
        if romanized_like(body):
            return True
        stripped = body.replace(".", "").replace(",", "").strip()
        return bool(stripped) and len(stripped) <= 4 and stripped.islower() and stripped.isalpha()

    # LyricsDB 원문은 로마자 줄을 원문 줄보다 늦게, 때로는 다음 원문 뒤에 끼워 보낸다.
    # 그룹으로 묶어 고르면 늦은 로마자 줄이 다음 그룹 뒤에 떨어져 단조성이 깨진다.
    # 대신 줄 단위로 보면서, 이미 본 타임스탬프보다 거꾸로 가는 줄은 버린다.
    # (원문·번역 줄은 단조하므로 이 규칙은 로마자/늦은 줄만 건너뛴다.)
    # 같은 시각 그룹에 한글 원문이 같이 있으면 한글 없는 줄은 로마자로 보고 버린다.
    times_with_hangul = {ts for ts, _, body in parsed if hangul_chars(body)}
    out, last_ts = [], -1
    for ts, line, body in parsed:
        if ts < last_ts:
            continue
        last_ts = ts
        if junk_like(body):
            continue
        if is_translation(body):
            continue
        if ts in times_with_hangul and not hangul_chars(body):
            continue
        out.append(line)
    return "\n".join(out)


def itunes_artist(meta, warnings):
    """iTunes Search로 곡을 찾아 라틴 표기 아티스트명을 반환. '예지 (ITZY)' → YEJI 같은 경우.

    LyricsDB 카탈로그가 라틴 표기 아티스트로만 등록된 곡을 찾기 위한 것. 실패 시 None.
    KR 카탈로그는 국내 곡이 비는 경우가 있어(US로도 재시도) 양쪽을 보고,
    괄호 병기 아티스트는 괄호 밖 이름으로만 질의한다(예: "예지 (ITZY)" → "예지 Air").
    """
    base = re.sub(r"\s*\(.*?\)\s*$", "", meta["artist"]).strip()
    terms = [f"{meta['artist']} {meta['title']}"]
    if base != meta["artist"]:
        terms.append(f"{base} {meta['title']}")
    want = re.sub(r"[^0-9a-z가-힣]+", "", meta["title"].lower())
    for country in ("KR", "US"):
        for term in terms:
            url = ("https://itunes.apple.com/search?"
                   + urllib.parse.urlencode({"term": term, "entity": "song", "limit": 5, "country": country}))
            try:
                request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(request, timeout=20) as response:
                    data = json.load(response)
            except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
                warnings.append(f"iTunes 조회 실패({exc})")
                return None
            for item in data.get("results") or []:
                got = re.sub(r"[^0-9a-z가-힣]+", "", (item.get("trackName") or "").lower())
                if got == want and item.get("artistName"):
                    return item["artistName"]
    return None


def get_lyricsdb(meta, duration, warnings):
    """LyricsDB fuzzy. 원문 필터링 후 검증 통과 시 (text, source_str) 반환, 아니면 None.

    태그 아티스트가 '예지 (ITZY)'처럼 한글+영문 병기인 곡은 카탈로그에서 라틴 표기
    개인명으로만 들어가는 경우가 있어 artist_variants와 iTunes 아티스트명을 순서대로 시도한다.
    """
    artists = artist_variants(meta["artist"])
    latin = itunes_artist(meta, warnings)
    if latin and latin not in artists:
        artists.append(latin)
    for artist in artists:
        for title in title_variants(meta["title"]):
            params = {"title": title, "artist": artist, "format": "lrc"}
            text = fetch_text(f"{LYRICSDB_API}/lyrics/fuzzy?{urllib.parse.urlencode(params)}", warnings)
            if not text or not TIME_TAG.search(text):
                continue
            filtered = filter_original_lrc(text, hangul_chars(meta["artist"] + meta["title"]) > 0
                                             or hangul_chars(text) > 0)
            if not filtered or not TIME_TAG.search(filtered):
                continue
            bad, last, _ = validate(filtered, duration)
            if bad is not None:
                warnings.append("LyricsDB 가사 타임스탬프 검증 실패 — LRCLIB 폴백")
                return None
            return filtered, "lyricsdb-lrc"
    return None


def get_record(meta, warnings):
    """제목 변형마다 앨범 포함/제외로 /api/get을 시도한다. 동기화 가사가 있으면 바로 반환한다."""
    plain = None
    for title in title_variants(meta["title"]):
        params = {"track_name": title, "artist_name": meta["artist"],
                  "duration": str(round(meta["duration"]))}
        attempts = [dict(params, album_name=meta["album"])] if meta["album"] else []
        for attempt in attempts + [params]:
            record = fetch_json(f"{API}/get?{urllib.parse.urlencode(attempt)}", warnings)
            if not record:
                continue
            if record.get("instrumental"):
                print(f"LRCLIB가 연주곡(instrumental)으로 표시: {meta['artist']} - {meta['title']}")
                sys.exit(2)
            if record.get("syncedLyrics"):
                return record
            if record.get("plainLyrics") and plain is None:
                plain = record
    return plain


def search_queries(meta):
    """검색 질의를 순서대로 만들고 중복 질의는 건너뛴다."""
    titles = title_variants(meta["title"])
    artists = artist_variants(meta["artist"])
    raw = [{"q": f"{artist} {title}"} for title in titles for artist in artists]
    raw += [{"track_name": titles[0], "artist_name": artist} for artist in artists]
    raw += [{"track_name": title} for title in titles]
    return list({urllib.parse.urlencode(params): params for params in raw}.values())


def search_candidates(meta, duration, warnings):
    """검색 전략을 차례로 시도하며 id로 중복을 제거한다. ±2초 동기화 후보가 나오면 멈춘다."""
    candidates, seen = [], set()
    for params in search_queries(meta):
        hits = fetch_json(f"{API}/search?{urllib.parse.urlencode(params)}", warnings) or []
        for hit in hits:
            key = hit.get("id")
            if key is None or key not in seen:
                seen.add(key)
                candidates.append(hit)
        if any(hit.get("syncedLyrics") and hit.get("duration")
               and abs(float(hit["duration"]) - duration) <= DURATION_TOLERANCE
               for hit in candidates):
            break
    return candidates


def timestamps(line):
    """줄 앞에 붙은 모든 [mm:ss.xx] 타임스탬프를 밀리초로 변환한다."""
    found, position = [], 0
    while match := TIME_TAG.match(line, position):
        minute, second, fraction = match.group(1), match.group(2), match.group(3) or ""
        ms = int(minute) * 60000 + int(second) * 1000 + int(fraction.ljust(3, "0")[:3])
        found.append(ms)
        position = match.end()
    return found


def validate(text, duration):
    """(위반 줄 또는 None, 마지막 타임스탬프 ms, 타임스탬프 있는 줄 수)"""
    previous, counted, last, bad_line = -1, 0, None, None
    for line in text.splitlines():
        marks = timestamps(line)
        if not marks:
            continue
        counted += 1
        for mark in marks:
            if mark < previous:
                return line, None, counted
            previous = mark
            last = mark
    if last is not None and last > (duration + 1.0) * 1000:
        return "<마지막 타임스탬프>", last, counted
    return None, last, counted


def artist_match(hit_artist, meta):
    """후보 아티스트가 태그 변형 중 하나와 (NFC, 괄호 제거) 일치하는지."""
    if not hit_artist:
        return False

    def norm(s):
        s = nfc(s).lower()
        s = re.sub(r"\(.*?\)", "", s)
        return re.sub(r"[^0-9a-z가-힣]+", "", s)

    target = {norm(v) for v in artist_variants(meta["artist"])}
    return norm(hit_artist) in target and norm(hit_artist) != ""


def pick_search_result(hits, duration, meta=None):
    """±2.0초 안 후보 중 동기화 가사를 우선하고, 그다음 길이 차이가 작은 순으로 고른다.

    meta가 있으면 제목 단독 질의로 온 다른 아티스트 곡(예: Shawn Mendes - Air)을
    아티스트 불일치로 제외한다.
    """
    near = [hit for hit in hits or []
            if hit.get("duration") and (hit.get("syncedLyrics") or hit.get("plainLyrics"))
            and abs(float(hit["duration"]) - duration) <= DURATION_TOLERANCE
            and (meta is None or artist_match(hit.get("artistName"), meta))]
    return min(near, key=lambda hit: (not hit.get("syncedLyrics"),
                                      abs(float(hit["duration"]) - duration)), default=None)


def report_near_miss(hits, duration, meta=None):
    """±2초 밖 5초 안 후보를 보여 주고 4로 끝낸다. 해당 후보가 없으면 False를 돌려준다.

    meta가 있으면 아티스트가 일치하는 후보만 보고한다(제목 단독 질의 오염 방지는 pick 쪽),
    그렇지 않으면 다른 아티스트 후보만으로 거짓 보고를 하지 않도록 제외한다.
    """
    misses = sorted((hit for hit in hits or []
                     if hit.get("duration") and (hit.get("syncedLyrics") or hit.get("plainLyrics"))
                     and abs(float(hit["duration"]) - duration) <= NEAR_MISS_TOLERANCE
                     and (meta is None or artist_match(hit.get("artistName"), meta))),
                    key=lambda hit: abs(float(hit["duration"]) - duration))
    if not misses:
        return False
    for hit in misses[:3]:
        gap = abs(float(hit["duration"]) - duration)
        print(f"  id {hit.get('id')}: {hit.get('artistName')} - {hit.get('trackName')} / "
              f"앨범: {hit.get('albumName') or '(없음)'} / LRCLIB {float(hit['duration']):.1f}초 vs "
              f"파일 {duration:.1f}초 (차이 {gap:.1f}초)")
    sys.stdout.flush()
    die(4, f"가장 가까운 후보도 {abs(float(misses[0]['duration']) - duration):.1f}초 차이. "
           f"다른 버전(라이브·편집본·리마스터)일 수 있어 저장하지 않는다.")


def main():
    parser = argparse.ArgumentParser(description="LRCLIB 가사로 사이드카 .lrc 생성")
    parser.add_argument("audio_path")
    parser.add_argument("--lyrics", help="직접 준비한 가사 파일 (LRCLIB보다 우선)")
    parser.add_argument("--out", help="출력 .lrc 경로")
    args = parser.parse_args()

    audio = Path(args.audio_path)
    if not audio.is_file():
        die(1, f"오디오 파일 없음: {audio}")
    meta = probe(audio)
    duration = meta["duration"]
    warnings = []
    record, source, text = None, None, None

    if args.lyrics:
        try:
            text = Path(args.lyrics).read_text(encoding="utf-8-sig")
        except OSError as exc:
            die(1, f"가사 파일 읽기 실패: {exc}")
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        if not TIME_TAG.search(text):
            die(2, "가사 파일에 타임스탬프가 없음. 타이밍을 지어내지 않으므로 저장하지 않는다.")
        source = "local-file-synced"
    else:
        hit = get_lyricsdb(meta, duration, warnings)
        if hit:
            text, source = hit
        else:
            record = get_record(meta, warnings)
            if record and record.get("syncedLyrics"):
                source, text = "lrclib-synced", record["syncedLyrics"]

            if source is None:
                warnings.append("LRCLIB /api/get 결과 없음 → /api/search 대체 사용")
                candidates = search_candidates(meta, duration, warnings)
                best = pick_search_result(candidates, duration, meta)
                if best and best.get("syncedLyrics"):
                    record, source, text = best, "lrclib-synced", best["syncedLyrics"]
                elif best:
                    record = best
                else:
                    report_near_miss(candidates, duration, meta)

            if source is None:
                if record and record.get("plainLyrics"):
                    print("LRCLIB에 일반 가사만 있고 싱크 가사가 없습니다. 저장하지 않습니다.")
                else:
                    print("가사를 찾지 못했습니다.")
                print("타이밍을 지어내지 않는다. 준비한 싱크 가사(.lrc)가 있으면 --lyrics로 넘겨 주세요.")
                sys.exit(2)

    bad, _, line_count = validate(text, duration)
    if bad is not None:
        if bad == "<마지막 타임스탬프>":
            die(3, f"마지막 타임스탬프가 길이({duration:.1f}초)를 1초 넘게 초과함")
        die(3, f"타임스탬프가 감소하는 줄: {bad}")

    if record and record.get("duration"):
        gap = abs(float(record["duration"]) - duration)
        if gap > DURATION_TOLERANCE:
            die(4, f"LRCLIB 곡 길이({float(record['duration']):.1f}초)와 파일 길이({duration:.1f}초)가 "
                   f"{gap:.1f}초 다름. 다른 버전(라이브·편집본·리마스터)일 수 있어 저장하지 않는다.")

    target = Path(args.out) if args.out else audio.with_suffix(".lrc")
    target.parent.mkdir(parents=True, exist_ok=True)
    backup = None
    if target.exists():
        backup = target.with_name(target.name + ".bak")
        shutil.copyfile(target, backup)

    body = text.replace("\r\n", "\n").replace("\r", "\n")
    target.write_text(body.rstrip("\n") + "\n", encoding="utf-8")

    print(f"곡: {meta['artist']} - {meta['title']}")
    print(f"앨범: {meta['album'] or '(없음)'}")
    print(f"길이: {duration:.1f}초")
    print(f"가사 출처: {source}")
    if record:
        print(f"LRCLIB id: {record.get('id')} / 앨범: {record.get('albumName') or '(없음)'}")
    print(f"줄 수: {line_count}")
    print(f"출력: {target}")
    print(f".bak 백업: {backup if backup else '없음'}")
    for warning in warnings:
        print(f"경고: {warning}")


if __name__ == "__main__":
    main()
