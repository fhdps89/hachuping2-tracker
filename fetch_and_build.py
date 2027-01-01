#!/usr/bin/env python3
"""Fetch live Maoyan & Douban metrics for 《사랑의 하츄핑 2 (奇妙萌可之鲸鱼宝石传说)》
and build a self-contained HTML tracker with embedded time-series data.
"""

import argparse
import datetime
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
TEMPLATE_PATH = BASE_DIR / "template.html"
DATA_PATH = BASE_DIR / "data.json"
HTML_PATH = BASE_DIR / "hachuping2_maoyan_tracker.html"
INDEX_PATH = BASE_DIR / "index.html"

MAOYAN_MOVIE_ID = 1694770
DOUBAN_SUBJECT_ID = 38454421
KST = datetime.timezone(datetime.timedelta(hours=9))
CST = datetime.timezone(datetime.timedelta(hours=8))
RELEASE_DATE_CST = "20270101"

UA_MOBILE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
)
UA_DESKTOP = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

AUTO_DATA_START = "// __AUTO_DATA_START__"
AUTO_DATA_END = "// __AUTO_DATA_END__"


def configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass


def fetch_json_with_retry(url: str, headers: dict, retries: int = 3, timeout: int = 15) -> dict:
    last_err = None
    backoffs = [2, 4]
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
                return json.loads(raw)
        except Exception as exc:
            last_err = exc
            if attempt < retries - 1:
                time.sleep(backoffs[min(attempt, len(backoffs) - 1)])
    raise RuntimeError(f"Failed to fetch {url}: {last_err}") from last_err


def fetch_maoyan() -> dict:
    headers = {
        "User-Agent": UA_MOBILE,
        "Referer": f"https://m.maoyan.com/asgard/movie/{MAOYAN_MOVIE_ID}",
        "Accept": "application/json, text/plain, */*",
    }
    primary_url = f"https://m.maoyan.com/ajax/detailmovie?movieId={MAOYAN_MOVIE_ID}"
    fallback_url = f"https://api.maoyan.com/mmdb/movie/v5/{MAOYAN_MOVIE_ID}.json"

    errors = []
    for label, url, path in (
        ("primary", primary_url, ("detailMovie",)),
        ("fallback", fallback_url, ("data", "movie")),
    ):
        try:
            payload = fetch_json_with_retry(url, headers)
            movie = payload
            for key in path:
                movie = movie.get(key, {}) if isinstance(movie, dict) else {}
            wish = movie.get("wish")
            if isinstance(wish, bool) or not isinstance(wish, (int, float)) or int(wish) <= 0:
                raise ValueError(f"Invalid Maoyan wish value: {wish!r}")
            return {
                "wish": int(wish),
                "watched": int(movie.get("watched")) if isinstance(movie.get("watched"), (int, float)) else None,
                "on_sale": bool(movie.get("onSale")),
                "rt": movie.get("rt"),
                "source": label,
            }
        except Exception as exc:
            errors.append(f"{label}: {exc}")

    # HTML fallbacks (useful if JSON endpoint is rate-limited on cloud IPs)
    for label, url, pattern in (
        ("asgard_html", f"https://m.maoyan.com/asgard/movie/{MAOYAN_MOVIE_ID}", r'"wish"\s*:\s*(\d+)'),
        ("piaofang_wantindex", f"https://piaofang.maoyan.com/i/movie/{MAOYAN_MOVIE_ID}/wantindex", r"猫眼想看(\d+)"),
    ):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = resp.read().decode("utf-8", "replace")
            m = re.search(pattern, raw)
            if not m or int(m.group(1)) <= 0:
                raise ValueError("wish pattern not found")
            return {
                "wish": int(m.group(1)),
                "watched": None,
                "on_sale": False,
                "rt": "2027-01-01",
                "source": label,
            }
        except Exception as exc:
            errors.append(f"{label}: {exc}")

    raise RuntimeError("Maoyan fetch failed (" + "; ".join(errors) + ")")


def fetch_douban() -> int | None:
    url = f"https://m.douban.com/rexxar/api/v2/movie/{DOUBAN_SUBJECT_ID}/rating?for_mobile=1"
    headers = {
        "User-Agent": UA_MOBILE,
        "Referer": f"https://m.douban.com/movie/subject/{DOUBAN_SUBJECT_ID}/",
        "Accept": "application/json, text/plain, */*",
    }
    try:
        payload = fetch_json_with_retry(url, headers)
        wish_count = payload.get("wish_count")
        if isinstance(wish_count, bool) or not isinstance(wish_count, (int, float)):
            return None
        val = int(wish_count)
        return val if val >= 0 else None
    except Exception as exc:
        print(f"[warn] Douban fetch failed: {exc}", file=sys.stderr)
        return None


def parse_box_to_wan(raw_val) -> float | None:
    if raw_val is None:
        return None
    if isinstance(raw_val, dict):
        num = raw_val.get("num")
        unit = str(raw_val.get("unit") or "").strip()
        if num is None or str(num).strip() == "":
            return None
        text = f"{num}{unit}"
    else:
        text = str(raw_val).strip()

    if not text or text in ("--", "-", "暂无"):
        return None

    m = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*(亿|万)?", text)
    if not m:
        return None
    val = float(m.group(1))
    unit = m.group(2)
    if unit == "亿":
        return round(val * 10000.0, 2)
    if unit == "万":
        return round(val, 2)
    return round(val / 10000.0, 2)


def fetch_piaofang_item(show_date: str) -> dict | None:
    """Return this movie's piaofang dashboard row for one CST show date."""
    url = f"https://piaofang.maoyan.com/dashboard-ajax/movie?showDate={show_date}&orderType=0&uuid=1"
    headers = {
        "User-Agent": UA_DESKTOP,
        "Referer": "https://piaofang.maoyan.com/dashboard/movie",
        "Accept": "application/json, text/plain, */*",
    }
    payload = fetch_json_with_retry(url, headers, retries=2, timeout=12)
    movie_list = payload.get("movieList", {}).get("list", [])
    if not isinstance(movie_list, list):
        return None
    for item in movie_list:
        mi = item.get("movieInfo", {})
        if str(mi.get("movieId")) == str(MAOYAN_MOVIE_ID):
            return item
    return None


def fetch_piaofang(now_cst: datetime.datetime) -> tuple[float | None, float | None]:
    """Return (presale_wan, boxoffice_wan).

    Before release, presale is the cumulative sold amount for the release
    date. After release, boxoffice is the cumulative amount through today
    (CST) and presale is tomorrow's (CST) advance sales: for a future
    showDate, boxSplitUnit is that day's sold amount so far, while
    sumBoxDesc already includes it in the cumulative total.
    """
    today_cst = now_cst.strftime("%Y%m%d")
    is_prerelease = today_cst < RELEASE_DATE_CST

    if is_prerelease:
        try:
            item = fetch_piaofang_item(RELEASE_DATE_CST)
        except Exception as exc:
            print(f"[warn] Piaofang fetch skipped: {exc}", file=sys.stderr)
            return (None, None)
        if item is None:
            return (None, None)
        wan = parse_box_to_wan(item.get("sumBoxDesc"))
        if wan is None:
            wan = parse_box_to_wan(item.get("boxSplitUnit"))
        return (wan, None)

    boxoffice_wan = None
    try:
        item = fetch_piaofang_item(today_cst)
        if item is not None:
            boxoffice_wan = parse_box_to_wan(item.get("sumBoxDesc"))
            if boxoffice_wan is None:
                boxoffice_wan = parse_box_to_wan(item.get("boxSplitUnit"))
    except Exception as exc:
        print(f"[warn] Piaofang boxoffice fetch skipped: {exc}", file=sys.stderr)

    presale_wan = None
    tomorrow_cst = (now_cst + datetime.timedelta(days=1)).strftime("%Y%m%d")
    try:
        item = fetch_piaofang_item(tomorrow_cst)
        if item is not None:
            presale_wan = parse_box_to_wan(item.get("boxSplitUnit"))
    except Exception as exc:
        print(f"[warn] Piaofang presale fetch skipped: {exc}", file=sys.stderr)

    return (presale_wan, boxoffice_wan)


def atomic_write_text(path: Path, content: str) -> None:
    tmp_path = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    try:
        with open(tmp_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def load_existing_logs() -> list[dict]:
    if not DATA_PATH.exists():
        return []
    raw = DATA_PATH.read_text(encoding="utf-8")
    parsed = json.loads(raw)
    if not isinstance(parsed, list):
        raise ValueError(f"{DATA_PATH} must contain a JSON array")
    return [entry for entry in parsed if isinstance(entry, dict) and entry.get("timestamp")]


def render_html(logs: list[dict], updated_at: str) -> str:
    if not TEMPLATE_PATH.exists():
        raise FileNotFoundError(f"Template not found: {TEMPLATE_PATH}")
    template = TEMPLATE_PATH.read_text(encoding="utf-8")
    start_idx = template.find(AUTO_DATA_START)
    end_idx = template.find(AUTO_DATA_END)
    if start_idx == -1 or end_idx == -1 or end_idx < start_idx:
        raise RuntimeError(f"Auto data markers not found in {TEMPLATE_PATH}")

    serialized_logs = json.dumps(logs, ensure_ascii=False, indent=2).replace("</", "<\\/")
    indented_logs = "\n".join(
        line if i == 0 else "    " + line
        for i, line in enumerate(serialized_logs.splitlines())
    )
    replacement = (
        f"{AUTO_DATA_START}\n"
        f'    const EMBEDDED_UPDATED_AT = {json.dumps(updated_at)};\n'
        f"    const EMBEDDED_LOGS = {indented_logs};\n"
        f"    {AUTO_DATA_END}"
    )
    end_marker_end = end_idx + len(AUTO_DATA_END)
    return template[:start_idx] + replacement + template[end_marker_end:]


def main() -> int:
    configure_stdio()
    parser = argparse.ArgumentParser(description="Fetch live Hachuping 2 tracker metrics and build HTML.")
    parser.add_argument("--wait", type=float, default=None, help="Sleep for N seconds and exit 0.")
    parser.add_argument(
        "--allow-same-hour",
        action="store_true",
        help="Append a new record even if an entry already exists in the same KST hour.",
    )
    parser.add_argument(
        "--skip-if-hour-exists",
        action="store_true",
        help="Skip fetching and exit 0 if data.json already has a record in the current KST hour.",
    )
    args = parser.parse_args()

    if args.wait is not None:
        time.sleep(max(0.0, args.wait))
        return 0

    now_utc = datetime.datetime.now(datetime.timezone.utc)
    now_kst = now_utc.astimezone(KST).replace(microsecond=0)
    now_cst = now_utc.astimezone(CST)
    timestamp = now_kst.isoformat()
    hour_slot = timestamp[:13]

    if args.skip_if_hour_exists:
        try:
            existing = load_existing_logs()
        except Exception as exc:
            print(f"[error] Failed reading existing data.json: {exc}", file=sys.stderr)
            return 1
        if any(str(entry.get("timestamp", ""))[:13] == hour_slot for entry in existing):
            print(
                json.dumps(
                    {
                        "skipped": True,
                        "reason": "hour_already_recorded",
                        "hour_slot": hour_slot,
                        "total_records": len(existing),
                    },
                    ensure_ascii=False,
                )
            )
            return 0

    try:
        maoyan = fetch_maoyan()
    except Exception as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 1

    douban_want = fetch_douban()
    presale_wan, boxoffice_wan = fetch_piaofang(now_cst)

    try:
        logs = load_existing_logs()
    except Exception as exc:
        print(f"[error] Failed reading existing data.json: {exc}", file=sys.stderr)
        return 1

    if not args.allow_same_hour:
        logs = [entry for entry in logs if str(entry.get("timestamp", ""))[:13] != hour_slot]

    if len(logs) == 0:
        note = "실시간 공식 API 최초 집계 (마오얀 1694770 · 더우반 38454421)"
    else:
        note = "매 시 정각 자동 수집"

    if maoyan.get("on_sale") and now_cst.strftime("%Y%m%d") < RELEASE_DATE_CST:
        note += " · 사전예매 오픈"
    elif presale_wan is not None:
        note += " · 다음날 사전예매"
    if douban_want is None:
        note += " · 더우반 일시 미응답"

    new_entry = {
        "timestamp": timestamp,
        "maoyan_want": maoyan["wish"],
        "douban_want": douban_want,
        "presale_wan": presale_wan,
        "boxoffice_wan": boxoffice_wan,
        "note": note,
    }

    logs.append(new_entry)
    logs.sort(key=lambda item: str(item.get("timestamp", "")))

    data_text = json.dumps(logs, ensure_ascii=False, indent=2) + "\n"
    html_text = render_html(logs, timestamp)

    atomic_write_text(DATA_PATH, data_text)
    atomic_write_text(HTML_PATH, html_text)
    atomic_write_text(INDEX_PATH, html_text)

    summary = {
        "timestamp": timestamp,
        "maoyan_want": maoyan["wish"],
        "douban_want": douban_want,
        "presale_wan": presale_wan,
        "boxoffice_wan": boxoffice_wan,
        "total_records": len(logs),
        "data_path": str(DATA_PATH),
        "html_path": str(HTML_PATH),
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
