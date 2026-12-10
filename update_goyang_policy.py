#!/usr/bin/env python3
"""
고양특례시 민선 9기 공약·인수위백서·보도자료 매주 일요일 자동 교차검증 업데이터

기능:
1. 고양특례시 뉴스포털 보도자료(goyang.go.kr/news, q_bbsCode=1090)에서 최근 N일 보도자료 수집
2. 선거공보물 및 인수위 활동백서 기준(baseline_policies.json) 8대 핵심 분야와 자동 키워드 교차매칭
3. 본문 내 예산·금액 표현 자동 추출 및 '말(보도자료) vs 돈(예산)' 점검 항목 식별
4. data/goyang_press_matrix_data.json, data/policy_cross_check_matrix.csv,
   data/weekly_report_YYYY-MM-DD.md 생성 및 goyang_policy_matrix.html 자동 갱신
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import pathlib
import re
import sys
from typing import Any
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

BASE_URL = "https://www.goyang.go.kr"
LIST_URL = "https://www.goyang.go.kr/news/user/bbs/BD_selectBbsList.do"
DEFAULT_PARAMS = {
    "q_bbsCode": "1090",
}
USER_AGENT = (
    "Mozilla/5.0 (compatible; GoyangPolicyTracker/1.0; "
    "+https://www.goyang.go.kr/news)"
)
BUDGET_PATTERN = re.compile(r"\d[\d,\.]*\s*(?:조|억|만)\s*원?")
DATE_PATTERN = re.compile(r"(20\d{2})[.\-/](\d{1,2})[.\-/](\d{1,2})")


def parse_date(text: str) -> str | None:
    m = DATE_PATTERN.search(text or "")
    if not m:
        return None
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    return f"{y:04d}-{mo:02d}-{d:02d}"


def extract_budgets(text: str) -> list[str]:
    found = [m.group(0).strip() for m in BUDGET_PATTERN.finditer(text or "")]
    # Preserve order while deduplicating
    seen: set[str] = set()
    unique: list[str] = []
    for item in found:
        if item not in seen:
            seen.add(item)
            unique.append(item)
    return unique[:8]


def match_policies(title: str, body: str, policies: list[dict[str, Any]]) -> list[str]:
    combined = f"{title} {body}".lower()
    matched_ids: list[str] = []
    for pol in policies:
        keywords = pol.get("keywords", [])
        if any(kw.lower() in combined for kw in keywords):
            matched_ids.append(pol["id"])
    return matched_ids


def fetch_article_body(session: requests.Session, url: str, timeout: int = 15) -> str:
    try:
        resp = session.get(url, timeout=timeout)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        for selector in (
            ".article-detail",
            ".bbs-detail",
            ".board-view-body",
            ".view-content",
            "#content",
            "article",
        ):
            node = soup.select_one(selector)
            if node:
                text = " ".join(node.get_text(" ", strip=True).split())
                if len(text) > 40:
                    return text[:600]
        return ""
    except Exception:
        return ""


def fetch_press_releases(
    days: int = 7,
    max_pages: int = 3,
    fetch_body: bool = False,
    today: dt.date | None = None,
) -> list[dict[str, Any]]:
    today = today or dt.date.today()
    cutoff = today - dt.timedelta(days=days)
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT})

    collected: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    for page in range(1, max_pages + 1):
        params = {**DEFAULT_PARAMS, "q_currPage": str(page)}
        resp = session.get(LIST_URL, params=params, timeout=20)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")

        rows = soup.select("table tbody tr")
        if not rows:
            break

        stop_paging = False
        for row in rows:
            link = row.select_one("a[href*='BD_selectBbs.do']") or row.select_one("a")
            if not link:
                continue
            title = " ".join(link.get_text(" ", strip=True).split())
            if not title:
                continue
            href = (link.get("href") or "").strip()
            onclick = (link.get("onclick") or "").strip()
            sn_match = re.search(r"20\d{15}", f"{href} {onclick}")
            if href and "BD_selectBbs.do" in href and not href.startswith("javascript"):
                full_url = urljoin(f"{BASE_URL}/news/user/bbs/", href)
            elif sn_match:
                full_url = f"{BASE_URL}/news/user/bbs/BD_selectBbs.do?q_bbsCode=1090&q_bbscttSn={sn_match.group(0)}"
            else:
                continue
            if full_url in seen_urls:
                continue

            cells = [c.get_text(" ", strip=True) for c in row.select("td")]
            date_str = None
            for cell in cells:
                parsed = parse_date(cell)
                if parsed:
                    date_str = parsed
                    break
            if not date_str:
                continue

            item_date = dt.date.fromisoformat(date_str)
            if item_date < cutoff:
                stop_paging = True
                continue

            dept = cells[2] if len(cells) >= 4 else "고양특례시청"
            body = fetch_article_body(session, full_url) if fetch_body else ""
            summary = body if body else f"고양특례시청 보도자료({dept}) - 원문 링크 참조"

            seen_urls.add(full_url)
            collected.append(
                {
                    "id": f"pr-{date_str.replace('-', '')}-{abs(hash(title)) % 100000:05d}",
                    "date": date_str,
                    "dept": dept,
                    "title": title,
                    "summary": summary,
                    "budgets": extract_budgets(f"{title} {body}"),
                    "matchedPolicyIds": [],
                    "url": full_url,
                }
            )

        if stop_paging:
            break

    return collected


def merge_data(
    base_data: dict[str, Any],
    new_items: list[dict[str, Any]],
    run_date: str,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    policies = base_data["policies"]
    existing_press = base_data.get("pressReleases", [])
    existing_keys = {(p.get("date", ""), p.get("title", "")) for p in existing_press}

    added: list[dict[str, Any]] = []
    for item in new_items:
        key = (item.get("date", ""), item.get("title", ""))
        if key in existing_keys:
            continue
        matched = match_policies(item.get("title", ""), item.get("summary", ""), policies)
        item["matchedPolicyIds"] = matched
        if not item.get("budgets"):
            item["budgets"] = extract_budgets(f"{item.get('title', '')} {item.get('summary', '')}")
        existing_press.insert(0, item)
        existing_keys.add(key)
        added.append(item)

    existing_press.sort(key=lambda x: x.get("date", ""), reverse=True)
    base_data["pressReleases"] = existing_press
    base_data.setdefault("meta", {})["lastUpdated"] = run_date
    return base_data, added


def write_csv_matrix(data: dict[str, Any], csv_path: pathlib.Path) -> None:
    headers = [
        "분야코드",
        "핵심공약",
        "점검구분",
        "선거공보물(원공약)",
        "인수위백서(계획/변형)",
        "보도자료·예산반영현황",
        "교차검증체크포인트",
        "연동보도건수",
        "최신연동보도일",
    ]
    press_list = data.get("pressReleases", [])
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        for pol in data.get("policies", []):
            matched = [p for p in press_list if pol["id"] in p.get("matchedPolicyIds", [])]
            latest_date = max((p.get("date", "") for p in matched), default="-")
            writer.writerow(
                [
                    pol["code"],
                    pol["title"],
                    pol["status"],
                    " / ".join(pol.get("manifesto", [])),
                    " / ".join(pol.get("whitepaper", [])),
                    " / ".join(pol.get("budgetStatus", [])),
                    " / ".join(pol.get("checkpoints", [])),
                    len(matched),
                    latest_date,
                ]
            )


def write_weekly_markdown(
    data: dict[str, Any],
    added: list[dict[str, Any]],
    report_path: pathlib.Path,
    run_date: str,
) -> None:
    pol_map = {p["id"]: f"{p['code']} {p['title']}" for p in data.get("policies", [])}
    lines = [
        f"# 고양특례시 공약·보도자료 주간 교차검증 리포트 ({run_date})",
        "",
        f"- 기준 데이터: 선거공보물(2026.5.29), 인수위 활동백서(2026.8.19), 고양특례시 뉴스포털 보도자료",
        f"- 이번 주 신규 수집 보도자료: **{len(added)}건** (누적 {len(data.get('pressReleases', []))}건)",
        "",
        "## 1. 신규 수집 보도자료 교차매칭 결과",
        "",
        "| 발표일 | 담당부서 | 보도자료 제목 | 매칭 공약 분야 | 언급 예산·수치 |",
        "|---|---|---|---|---|",
    ]
    if added:
        for item in added:
            matched_names = ", ".join(pol_map.get(pid, pid) for pid in item.get("matchedPolicyIds", [])) or "일반 시정(핵심공약 외)"
            budgets = ", ".join(item.get("budgets", [])) or "예산 미언급(세목 확인 필요)"
            title_cell = f"[{item['title']}]({item['url']})" if item.get("url") else item["title"]
            lines.append(f"| {item['date']} | {item.get('dept', '')} | {title_cell} | {matched_names} | {budgets} |")
    else:
        lines.append("| - | - | 이번 기간 신규 수집된 보도자료가 없습니다. | - | - |")

    lines.extend(
        [
            "",
            "## 2. 8대 핵심 분야별 누적 연동 현황",
            "",
            "| 분야 | 핵심 공약 | 점검 구분 | 연동 보도 건수 | 핵심 체크포인트 |",
            "|---|---|---|---:|---|",
        ]
    )
    press_list = data.get("pressReleases", [])
    for pol in data.get("policies", []):
        cnt = sum(1 for p in press_list if pol["id"] in p.get("matchedPolicyIds", []))
        cp = pol.get("checkpoints", [""])[0]
        lines.append(f"| {pol['code']} | {pol['title']} | {pol['status']} | {cnt} | {cp} |")

    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def inject_into_html(html_path: pathlib.Path, data: dict[str, Any]) -> bool:
    if not html_path.exists():
        return False
    html = html_path.read_text(encoding="utf-8")
    pattern = re.compile(
        r"(/\* __GOYANG_DATA_START__ \*/).*?(/\* __GOYANG_DATA_END__ \*/)",
        re.S,
    )
    if not pattern.search(html):
        return False
    json_str = json.dumps(data, ensure_ascii=False, indent=2)
    replacement = f"\\1\n    const INITIAL_DATA = {json_str};\n    \\2"
    updated_html = pattern.sub(replacement, html, count=1)
    html_path.write_text(updated_html, encoding="utf-8")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="고양시 보도자료 주간 공약 교차검증 업데이터")
    parser.add_argument("--days", type=int, default=7, help="최근 며칠간의 보도자료를 수집할지 지정 (기본: 7)")
    parser.add_argument("--pages", type=int, default=3, help="탐색할 게시판 최대 페이지 수 (기본: 3)")
    parser.add_argument("--fetch-body", action="store_true", help="각 보도자료 상세 본문까지 수집하여 예산·키워드 정밀 추출")
    parser.add_argument("--offline-test", action="store_true", help="네트워크 요청 없이 기존 기준선 데이터로 출력 파이프라인 검증")
    parser.add_argument("--base-dir", type=pathlib.Path, default=pathlib.Path(__file__).resolve().parent, help="작업 디렉터리 경로")
    args = parser.parse_args()

    base_dir: pathlib.Path = args.base_dir
    data_dir = base_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    json_out = data_dir / "goyang_press_matrix_data.json"
    baseline_path = base_dir / "baseline_policies.json"
    source_path = json_out if json_out.exists() else baseline_path
    if not source_path.exists():
        print(f"[ERROR] 기준선 파일을 찾을 수 없습니다: {source_path}", file=sys.stderr)
        return 1

    base_data = json.loads(source_path.read_text(encoding="utf-8"))
    run_date = dt.date.today().isoformat()

    if args.offline_test:
        new_items: list[dict[str, Any]] = []
        print("[INFO] --offline-test 모드: 네트워크 수집을 건너뛰고 기준선 데이터로 산출물을 생성합니다.")
    else:
        print(f"[INFO] 고양특례시 뉴스포털 보도자료 수집 시작 (최근 {args.days}일, 최대 {args.pages}페이지)...")
        new_items = fetch_press_releases(
            days=args.days,
            max_pages=args.pages,
            fetch_body=args.fetch_body,
        )
        print(f"[INFO] 수집 완료: {len(new_items)}건")

    merged_data, added = merge_data(base_data, new_items, run_date)

    json_out.write_text(json.dumps(merged_data, ensure_ascii=False, indent=2), encoding="utf-8")
    csv_out = data_dir / "policy_cross_check_matrix.csv"
    write_csv_matrix(merged_data, csv_out)

    report_out = data_dir / f"weekly_report_{run_date}.md"
    write_weekly_markdown(merged_data, added, report_out, run_date)

    html_path = base_dir / "goyang_policy_matrix.html"
    injected = inject_into_html(html_path, merged_data)

    print(f"[OK] JSON 저장: {json_out}")
    print(f"[OK] CSV 저장:  {csv_out}")
    print(f"[OK] 리포트:    {report_out}")
    print(f"[OK] HTML 갱신: {'완료' if injected else '건너뜀'} ({html_path.name})")
    print(f"[OK] 신규 반영 보도자료: {len(added)}건 / 누적: {len(merged_data['pressReleases'])}건")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
