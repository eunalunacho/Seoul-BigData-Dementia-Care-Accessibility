"""
서울 치매정보통합시스템 시설 스크래퍼
https://seoul.nid.or.kr/information/facility/list2.aspx

5가지 시설 유형의 서울 전체 목록을 수집 → output/서울_노인시설_스크랩.csv
"""
import json
import math
import os
import time

import pandas as pd
import requests

BASE_URL = "https://seoul.nid.or.kr"
ENDPOINT = f"{BASE_URL}/information/facility/list2.aspx/GetList"
HEADERS = {
    "Content-Type": "application/json; charset=utf-8",
    "Referer": f"{BASE_URL}/information/facility/list2.aspx",
    "Origin": BASE_URL,
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
}

CATEGORIES = {
    "요양병원":           "002003000000000",
    "노인요양시설":        "004001000000000",
    "노인요양공동생활가정": "004002000000000",
    "방문요양":           "004003000000000",
    "주야간보호":         "004006000000000",
}

PAGE_SIZE = 20
SEOUL_CODE = "FA_001"
CENTER_LAT = "37.5754736"
CENTER_LNG = "127.0018491"


# ── Phase 1: requests ─────────────────────────────────────

def _post(session: requests.Session, page: int, cate: str) -> dict:
    body = {
        "no_page": page,
        "sido": SEOUL_CODE,
        "gugun": "",
        "title": "",
        "cate": cate,
        "lat": CENTER_LAT,
        "lng": CENTER_LNG,
    }
    resp = session.post(ENDPOINT, json=body, headers=HEADERS, timeout=15)
    resp.raise_for_status()
    return json.loads(resp.json()["d"])


def fetch_category_requests(session: requests.Session, label: str, cate: str) -> list[dict]:
    first = _post(session, 1, cate)
    total = int(first.get("TOTAL_CNT", 0))
    if total == 0:
        return []

    records = first.get("LIST", [])
    pages = math.ceil(total / PAGE_SIZE)
    print(f"  [{label}] 총 {total}건 / {pages}페이지")

    for page in range(2, pages + 1):
        data = _post(session, page, cate)
        records.extend(data.get("LIST", []))
        time.sleep(0.3)

    return records


def scrape_with_requests() -> pd.DataFrame:
    session = requests.Session()
    # 먼저 메인 페이지를 방문해 세션/쿠키 확보
    session.get(f"{BASE_URL}/information/facility/list2.aspx", headers=HEADERS, timeout=15)

    rows = []
    for label, cate in CATEGORIES.items():
        records = fetch_category_requests(session, label, cate)
        for r in records:
            rows.append({
                "시설유형":   label,
                "시설명":     r.get("NM", ""),
                "주소":       r.get("ADDR", ""),
                "전화번호":   r.get("TEL", ""),
                "홈페이지":   r.get("HOMEPAGE", ""),
                "위도":       r.get("LAT", ""),
                "경도":       r.get("LNG", ""),
            })

    return pd.DataFrame(rows)


# ── Phase 2: Playwright 폴백 ──────────────────────────────

def scrape_with_playwright() -> pd.DataFrame:
    from playwright.sync_api import sync_playwright

    rows = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            )
        )
        page = context.new_page()
        page.goto(f"{BASE_URL}/information/facility/list2.aspx", timeout=30000)
        page.wait_for_load_state("networkidle")

        for label, cate in CATEGORIES.items():
            print(f"  [{label}] Playwright 수집 중...")

            collected: list[dict] = []

            def handle_response(response):
                if "GetList" in response.url and response.status == 200:
                    try:
                        body = json.loads(json.loads(response.json()["d"])
                                          if isinstance(response.json(), dict)
                                          else response.text())
                        collected.extend(body.get("LIST", []))
                    except Exception:
                        pass

            page.on("response", handle_response)

            # 시설유형 체크박스: code_cate 값으로 클릭
            cb = page.locator(f'input[name="code_cate"][value="{cate}"]')
            if cb.count() == 0:
                cb = page.locator(f'input[name="code_master"][value="{cate}"]')
            cb.first.check()

            # 서울 선택 확인
            page.select_option('select[name="sido"]', "FA_001")
            page.wait_for_timeout(500)

            # 검색 실행
            page.evaluate("getList(1)")
            page.wait_for_timeout(2000)

            # 페이지네이션 처리
            while True:
                next_btn = page.locator("a.next, a:has-text('다음')")
                if next_btn.count() == 0 or not next_btn.first.is_visible():
                    break
                next_btn.first.click()
                page.wait_for_timeout(1500)

            page.remove_listener("response", handle_response)

            for r in collected:
                rows.append({
                    "시설유형":   label,
                    "시설명":     r.get("NM", ""),
                    "주소":       r.get("ADDR", ""),
                    "전화번호":   r.get("TEL", ""),
                    "홈페이지":   r.get("HOMEPAGE", ""),
                    "위도":       r.get("LAT", ""),
                    "경도":       r.get("LNG", ""),
                })

            # 체크박스 초기화
            cb.first.uncheck()

        browser.close()

    return pd.DataFrame(rows)


# ── 메인 ──────────────────────────────────────────────────

if __name__ == "__main__":
    os.makedirs("output", exist_ok=True)

    print("=== Phase 1: requests 직접 호출 ===")
    df = scrape_with_requests()

    if df.empty:
        print("  → 0건 수집. Phase 2: Playwright 폴백으로 전환합니다.")
        df = scrape_with_playwright()

    if df.empty:
        print("수집된 데이터가 없습니다. 사이트 구조 변경 여부를 확인하세요.")
    else:
        out = "output/서울_노인시설_스크랩.csv"
        df.to_csv(out, index=False, encoding="utf-8-sig")
        print(f"\n=== 완료 ===")
        print(f"저장 경로: {out}")
        print(f"총 {len(df):,}건\n")
        print(df.groupby("시설유형").size().rename("건수").to_string())
