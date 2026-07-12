from __future__ import annotations

import csv
import heapq
import json
import math
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from statistics import mean
from typing import Dict, Iterable, List, Tuple

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data" / "raw"
OUTPUT_DIR = BASE_DIR / "output"
SGIS_CACHE_DIR = BASE_DIR / "data" / "cache" / "sgis"

WALKING_MINUTES = 30
WALKING_SPEED_KMH = 4.0
WALKING_DISTANCE_M = int(WALKING_MINUTES * WALKING_SPEED_KMH * 1000 / 60)
REPORT_PATH = OUTPUT_DIR / f"dementia_accessibility_report_{WALKING_MINUTES}min.html"
SECTOR_COUNT = 48
GRID_CELL_M = 120
CITY_LINK_SAMPLE_LIMIT = 1800
CENTER_LINK_SAMPLE_LIMIT = 160
BLIND_SPOT_PREVIEW_COUNT = 10
BLIND_SPOT_FULL_COUNT = 20
BLIND_ZONE_COUNT = 10
POPULATION_FILE_KEYWORDS = ("인구", "고령", "65세", "연령별", "등록인구", "201_DT_201003")
LIVING_POPULATION_FILE_KEYWORDS = ("생활인구", "250M격자", "250m격자")
DAYTIME_HOURS = tuple(f"{hour:02d}" for hour in range(9, 19))
NIGHTTIME_HOURS = tuple(f"{hour:02d}" for hour in range(0, 9)) + tuple(f"{hour:02d}" for hour in range(19, 24))
SGIS_SERVICE_ID_ENV = "SGIS_SERVICE_ID"
SGIS_SECURITY_KEY_ENV = "SGIS_SECURITY_KEY"
SGIS_AUTH_URL = "https://sgisapi.mods.go.kr/OpenAPI3/auth/authentication.json"
SGIS_HADM_URL = "https://sgisapi.mods.go.kr/OpenAPI3/boundary/hadmarea.geojson"
SGIS_GEOCODE_WGS84_URL = "https://sgisapi.mods.go.kr/OpenAPI3/addr/geocodewgs84.json"
SGIS_BOUNDARY_YEAR = "2025"


def ensure_project_structure() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    SGIS_CACHE_DIR.mkdir(parents=True, exist_ok=True)


def read_sgis_credentials() -> dict | None:
    service_id = os.environ.get(SGIS_SERVICE_ID_ENV, "").strip()
    security_key = os.environ.get(SGIS_SECURITY_KEY_ENV, "").strip()
    if not service_id or not security_key:
        return None
    return {
        "service_id": service_id,
        "security_key": security_key,
    }


def load_json_cache(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def save_json_cache(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def sgis_get_json(url: str, params: dict) -> dict:
    query = urllib.parse.urlencode(params)
    request = urllib.request.Request(f"{url}?{query}", headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=60) as response:
        charset = response.headers.get_content_charset() or "utf-8"
        body = response.read().decode(charset)
    return json.loads(body)


def fetch_sgis_access_token(credentials: dict) -> dict:
    cache_path = SGIS_CACHE_DIR / "auth_token.json"
    cached = load_json_cache(cache_path)
    now_ms = int(datetime.now().timestamp() * 1000)
    if cached and int(cached.get("accessTimeout", "0") or "0") > now_ms + 60_000:
        return cached

    payload = sgis_get_json(
        SGIS_AUTH_URL,
        {
            "consumer_key": credentials["service_id"],
            "consumer_secret": credentials["security_key"],
        },
    )
    if payload.get("errCd") != 0:
        raise RuntimeError(f"SGIS 인증 실패: {payload.get('errMsg', 'unknown error')}")

    result = payload.get("result", {})
    token_info = {
        "accessToken": result.get("accessToken", ""),
        "accessTimeout": result.get("accessTimeout", "0"),
    }
    if not token_info["accessToken"]:
        raise RuntimeError("SGIS 인증 응답에 accessToken이 없습니다.")
    save_json_cache(cache_path, token_info)
    return token_info


def fetch_sgis_hadmarea(credentials: dict, adm_cd: str = "11", year: str = SGIS_BOUNDARY_YEAR, low_search: int = 2) -> dict:
    token_info = fetch_sgis_access_token(credentials)
    cache_path = SGIS_CACHE_DIR / f"hadmarea_{adm_cd}_{year}_{low_search}.json"
    cached = load_json_cache(cache_path)
    if cached and cached.get("features"):
        return cached

    payload = sgis_get_json(
        SGIS_HADM_URL,
        {
            "accessToken": token_info["accessToken"],
            "adm_cd": adm_cd,
            "year": year,
            "low_search": low_search,
        },
    )
    if payload.get("errCd") not in (0, "0", None):
        raise RuntimeError(f"SGIS 행정동 경계 조회 실패: {payload.get('errMsg', 'unknown error')}")
    if not payload.get("features"):
        raise RuntimeError("SGIS 행정동 경계 응답에 features가 없습니다.")
    save_json_cache(cache_path, payload)
    return payload


def parse_sgis_official_dongs(payload: dict) -> dict:
    official_by_key: Dict[Tuple[str, str], dict] = {}
    official_records: List[dict] = []
    for feature in payload.get("features", []):
        props = feature.get("properties", {})
        full_name = str(props.get("adm_nm", "")).strip()
        parts = full_name.split()
        if len(parts) < 3:
            continue
        district = normalize_district_name(parts[-2])
        dong_raw = parts[-1]
        dong = normalize_dong_name(dong_raw)
        key = (district, dong)
        record = {
            "adm_cd": str(props.get("adm_cd", "")).strip(),
            "district": district,
            "dong": dong,
            "dong_raw": dong_raw,
            "full_name": full_name,
        }
        official_by_key[key] = record
        official_records.append(record)
    return {
        "year": SGIS_BOUNDARY_YEAR,
        "official_dongs": official_records,
        "official_by_key": official_by_key,
    }


def fetch_sgis_geocode_wgs84(credentials: dict, address: str, geocode_cache: dict) -> dict | None:
    cache_key = address.strip()
    if not cache_key:
        return None
    if cache_key in geocode_cache:
        return geocode_cache[cache_key]

    token_info = fetch_sgis_access_token(credentials)
    payload = sgis_get_json(
        SGIS_GEOCODE_WGS84_URL,
        {
            "accessToken": token_info["accessToken"],
            "address": cache_key,
            "pagenum": 1,
            "resultcount": 1,
        },
    )
    if payload.get("errCd") != 0:
        geocode_cache[cache_key] = {"ok": False, "error": payload.get("errMsg", "unknown error")}
        return geocode_cache[cache_key]

    result = payload.get("result", {})
    rows = result.get("resultdata", [])
    if not rows:
        geocode_cache[cache_key] = {"ok": False, "error": "empty result"}
        return geocode_cache[cache_key]

    row = rows[0]
    geocode_cache[cache_key] = {
        "ok": True,
        "x": parse_float_from_text(row.get("x")),
        "y": parse_float_from_text(row.get("y")),
        "matching": result.get("matching"),
        "adm_cd": row.get("adm_cd"),
        "adm_nm": row.get("adm_nm"),
        "full_name": cache_key,
    }
    return geocode_cache[cache_key]


def list_csv_files() -> List[Path]:
    candidates: List[Path] = []
    search_roots = []
    if DATA_DIR.exists():
        search_roots.append(DATA_DIR)
    search_roots.append(BASE_DIR)

    for root in search_roots:
        for path in root.glob("*.csv"):
            if path.parent == OUTPUT_DIR:
                continue
            candidates.append(path)

    unique: Dict[Path, Path] = {}
    for path in candidates:
        unique[path.resolve()] = path
    return sorted(unique.values(), key=lambda item: item.name)


def find_csv_files() -> Tuple[Path, Path, Path | None, List[Path], List[Path]]:
    csv_files = list_csv_files()
    if len(csv_files) < 2:
        raise FileNotFoundError("필수 CSV 파일을 찾지 못했습니다.")

    center_csv = next((p for p in csv_files if "치매안심센터" in p.name), None)
    network_csv = next((p for p in csv_files if "도보 네트워크" in p.name or "네트워크 공간정보" in p.name), None)
    population_csvs = [
        p
        for p in csv_files
        if p not in {center_csv, network_csv}
        and any(keyword in p.name for keyword in POPULATION_FILE_KEYWORDS)
        and not any(keyword in p.name for keyword in LIVING_POPULATION_FILE_KEYWORDS)
    ]
    living_population_csvs = [
        p for p in csv_files if p not in {center_csv, network_csv} and any(keyword in p.name for keyword in LIVING_POPULATION_FILE_KEYWORDS)
    ]

    # 치매협약병원/안심병원 스크랩 CSV (output/ 디렉토리에서 별도 탐색)
    hospital_csv = OUTPUT_DIR / "서울_의료기관_스크랩.csv"
    if not hospital_csv.exists():
        hospital_csv = None

    if center_csv is None:
        raise FileNotFoundError("치매안심센터 CSV를 찾지 못했습니다.")
    if network_csv is None:
        raise FileNotFoundError("도보 네트워크 CSV를 찾지 못했습니다.")

    return center_csv, hospital_csv, network_csv, population_csvs, living_population_csvs


def parse_point_wkt(wkt: str) -> Tuple[float, float]:
    inner = wkt[wkt.find("(") + 1 : wkt.rfind(")")]
    lon_str, lat_str = inner.strip().split()
    return float(lat_str), float(lon_str)


def parse_linestring_wkt(wkt: str) -> List[Tuple[float, float]]:
    inner = wkt[wkt.find("(") + 1 : wkt.rfind(")")]
    coords = []
    for pair in inner.split(","):
        lon_str, lat_str = pair.strip().split()
        coords.append((float(lat_str), float(lon_str)))
    return coords


def estimate_distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    avg_lat = math.radians((lat1 + lat2) / 2)
    lat_m = (lat1 - lat2) * 111_320
    lon_m = (lon1 - lon2) * 111_320 * math.cos(avg_lat)
    return math.hypot(lat_m, lon_m)


def district_from_address(address: str) -> str:
    parts = str(address).split()
    return parts[1] if len(parts) > 1 else "미상"


def try_read_csv_rows(path: Path) -> List[dict]:
    last_error = None
    for encoding in ("cp949", "utf-8-sig", "utf-8"):
        try:
            with path.open("r", encoding=encoding, newline="") as handle:
                return list(csv.DictReader(handle))
        except Exception as exc:
            last_error = exc
    raise ValueError(f"{path.name} CSV를 읽지 못했습니다: {last_error}")


def normalize_district_name(value: str) -> str:
    text = str(value).strip()
    if not text:
        return ""
    if "서울" in text and "구" in text:
        parts = text.split()
        for part in parts:
            if part.endswith("구"):
                return part
    if text.endswith("구"):
        return text
    return text


def normalize_dong_name(value: str) -> str:
    text = str(value).strip()
    if not text:
        return ""
    text = text.replace(" ", "")
    text = text.replace("·", ".")
    text = re.sub(r"(?<=\d)\s+(?=\d)", ".", text)

    if text.endswith("본동"):
        text = text[:-2] + "동"

    if text.endswith("동"):
        text = re.sub(r"(\d+(?:\.\d+)*)동$", "동", text)
        text = re.sub(r"([가-힣]+)\d+가동$", r"\1동", text)

    return text


def parse_int_from_text(value: str) -> int | None:
    text = str(value).strip().replace(",", "")
    digits = "".join(ch for ch in text if ch.isdigit())
    if not digits:
        return None
    return int(digits)


def parse_float_from_text(value: str) -> float | None:
    text = str(value).strip().replace(",", "")
    if not text or text == "*":
        return None
    try:
        return float(text)
    except ValueError:
        return None


def read_hospital_facilities(path: Path) -> List[dict]:
    """치매협약병원/안심병원 스크랩 CSV → centers 리스트와 동일한 구조로 반환"""
    facilities: List[dict] = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            lat = parse_float_from_text(row.get("위도", ""))
            lon = parse_float_from_text(row.get("경도", ""))
            if lat is None or lon is None:
                continue
            facilities.append(
                {
                    "name": row.get("시설명", ""),
                    "type": row.get("시설유형", ""),
                    "road_address": row.get("주소", ""),
                    "parcel_address": row.get("주소", ""),
                    "lat": lat,
                    "lon": lon,
                    "district": district_from_address(row.get("주소", "")),
                    "established": None,
                    "building_area": None,
                    "facilities": None,
                    "doctor_count": None,
                    "nurse_count": None,
                    "social_worker_count": None,
                    "other_staff": None,
                    "programs": None,
                    "management_org": None,
                    "management_phone": row.get("전화번호", ""),
                    "public_health_center": None,
                    "data_reference_date": None,
                    "provider_region": None,
                }
            )
    return facilities


def read_centers(path: Path) -> List[dict]:
    centers: List[dict] = []
    with path.open("r", encoding="cp949", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            lat = float(row["위도"])
            lon = float(row["경도"])
            centers.append(
                {
                    "name": row["치매센터명"],
                    "type": row["치매센터유형"],
                    "road_address": row["소재지도로명주소"],
                    "parcel_address": row["소재지지번주소"],
                    "lat": lat,
                    "lon": lon,
                    "district": district_from_address(row["소재지도로명주소"]),
                    "established": row["설립년월"],
                    "building_area": row["건축물면적"],
                    "facilities": row["부대시설정보"],
                    "doctor_count": row["의사인원수"],
                    "nurse_count": row["간호사인원수"],
                    "social_worker_count": row["사회복지사인원수"],
                    "other_staff": row["기타인원현황"],
                    "programs": row["주요치매관리프로그램소개"],
                    "management_org": row["운영기관명"],
                    "management_phone": row["운영기관전화번호"],
                    "public_health_center": row["관리기관명"],
                    "data_reference_date": row["데이터기준일자"],
                    "provider_region": row["제공기관명"],
                }
            )
    return centers


def read_network(path: Path) -> dict:
    nodes: Dict[int, dict] = {}
    edges: List[dict] = []
    district_code_map: Dict[str, str] = {}

    with path.open("r", encoding="cp949", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            district = row["시군구명"]
            district_code = str(row["시군구코드"]).strip()[:5]
            if district_code and district:
                district_code_map[district_code] = district
            row_type = row["노드링크 유형"]
            if row_type == "NODE":
                node_id = int(row["노드 ID"])
                lat, lon = parse_point_wkt(row["노드 WKT"])
                nodes[node_id] = {
                    "id": node_id,
                    "lat": lat,
                    "lon": lon,
                    "district": district,
                    "dong": row["읍면동명"],
                    "node_type_code": row["노드 유형 코드"],
                }
            elif row_type == "LINK":
                geometry = parse_linestring_wkt(row["링크 WKT"])
                edges.append(
                    {
                        "id": int(row["링크 ID"]),
                        "start": int(float(row["시작노드 ID"])),
                        "end": int(float(row["종료노드 ID"])),
                        "length_m": float(row["링크 길이"]) if row["링크 길이"] else 0.0,
                        "district": district,
                        "dong": row["읍면동명"],
                        "link_type_code": row["링크 유형 코드"],
                        "crosswalk": row["횡단보도"],
                        "bridge": row["교량"],
                        "tunnel": row["터널"],
                        "geometry": [[lat, lon] for lat, lon in geometry],
                    }
                )

    adjacency: Dict[int, List[Tuple[int, float, int]]] = defaultdict(list)
    valid_edges: List[dict] = []
    skipped_edge_count = 0

    for edge in edges:
        if edge["start"] not in nodes or edge["end"] not in nodes:
            skipped_edge_count += 1
            continue
        edge_index = len(valid_edges)
        valid_edges.append(edge)
        adjacency[edge["start"]].append((edge["end"], edge["length_m"], edge_index))
        adjacency[edge["end"]].append((edge["start"], edge["length_m"], edge_index))

    return {
        "nodes": nodes,
        "edges": valid_edges,
        "adjacency": adjacency,
        "skipped_edge_count": skipped_edge_count,
        "district_code_map": district_code_map,
    }


def nearest_node_id(nodes: Dict[int, dict], lat: float, lon: float) -> Tuple[int, float]:
    best_id = -1
    best_distance = float("inf")
    for node_id, node in nodes.items():
        dist = estimate_distance_m(lat, lon, node["lat"], node["lon"])
        if dist < best_distance:
            best_distance = dist
            best_id = node_id
    return best_id, best_distance


def dijkstra_with_cutoff(
    adjacency: Dict[int, List[Tuple[int, float, int]]],
    source: int,
    cutoff_m: float,
) -> Tuple[Dict[int, float], set[int]]:
    distances = {source: 0.0}
    visited_edges: set[int] = set()
    heap = [(0.0, source)]

    while heap:
        current_dist, node = heapq.heappop(heap)
        if current_dist > distances.get(node, float("inf")):
            continue
        if current_dist > cutoff_m:
            continue
        for neighbor, weight, edge_index in adjacency.get(node, []):
            next_dist = current_dist + weight
            if next_dist <= cutoff_m and next_dist < distances.get(neighbor, float("inf")):
                distances[neighbor] = next_dist
                heapq.heappush(heap, (next_dist, neighbor))
            if current_dist <= cutoff_m and next_dist <= cutoff_m:
                visited_edges.add(edge_index)
    return distances, visited_edges


def multi_source_dijkstra(
    adjacency: Dict[int, List[Tuple[int, float, int]]],
    sources: Iterable[int],
) -> Tuple[Dict[int, float], Dict[int, int]]:
    distances: Dict[int, float] = {}
    owners: Dict[int, int] = {}
    heap: List[Tuple[float, int, int]] = []

    for owner_index, source_node in enumerate(sources):
        distances[source_node] = 0.0
        owners[source_node] = owner_index
        heap.append((0.0, owner_index, source_node))
    heapq.heapify(heap)

    while heap:
        current_dist, owner_index, node = heapq.heappop(heap)
        if current_dist > distances.get(node, float("inf")):
            continue
        for neighbor, weight, _edge_index in adjacency.get(node, []):
            next_dist = current_dist + weight
            if next_dist < distances.get(neighbor, float("inf")):
                distances[neighbor] = next_dist
                owners[neighbor] = owner_index
                heapq.heappush(heap, (next_dist, owner_index, neighbor))
    return distances, owners


def radial_isochrone_polygon(center_lat: float, center_lon: float, reachable_nodes: Iterable[dict]) -> List[List[float]]:
    buckets: List[Tuple[float, float, float] | None] = [None] * SECTOR_COUNT
    for node in reachable_nodes:
        dy = node["lat"] - center_lat
        dx = (node["lon"] - center_lon) * math.cos(math.radians(center_lat))
        angle = math.atan2(dy, dx)
        sector = int(((angle + math.pi) / (2 * math.pi)) * SECTOR_COUNT) % SECTOR_COUNT
        dist = math.hypot(dx, dy)
        current = buckets[sector]
        if current is None or dist > current[0]:
            buckets[sector] = (dist, node["lat"], node["lon"])

    fallback = [bucket for bucket in buckets if bucket is not None]
    if not fallback:
        return [[center_lat, center_lon]]

    polygon = []
    for index in range(SECTOR_COUNT):
        bucket = buckets[index]
        if bucket is not None:
            polygon.append([bucket[1], bucket[2]])
            continue
        prev_bucket = buckets[(index - 1) % SECTOR_COUNT]
        next_bucket = buckets[(index + 1) % SECTOR_COUNT]
        if prev_bucket and next_bucket:
            polygon.append([(prev_bucket[1] + next_bucket[1]) / 2, (prev_bucket[2] + next_bucket[2]) / 2])
        else:
            polygon.append([center_lat, center_lon])
    polygon.append(polygon[0])
    return polygon


def quantile(values: List[float], ratio: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int((len(ordered) - 1) * ratio)))
    return ordered[index]


def latlon_to_xy_m(lat: float, lon: float, origin_lat: float, origin_lon: float) -> Tuple[float, float]:
    avg_lat = math.radians((lat + origin_lat) / 2)
    x = (lon - origin_lon) * 111_320 * math.cos(avg_lat)
    y = (lat - origin_lat) * 111_320
    return x, y


def polygon_area_m2(points: List[List[float]]) -> float:
    if len(points) < 4:
        return 0.0
    origin_lat = points[0][0]
    origin_lon = points[0][1]
    xy_points = [latlon_to_xy_m(lat, lon, origin_lat, origin_lon) for lat, lon in points]
    area = 0.0
    for index in range(len(xy_points) - 1):
        x1, y1 = xy_points[index]
        x2, y2 = xy_points[index + 1]
        area += x1 * y2 - x2 * y1
    return abs(area) / 2


def build_grid_cells(
    node_items: Iterable[dict],
    origin_lat: float,
    origin_lon: float,
    cell_size_m: int = GRID_CELL_M,
) -> set[Tuple[int, int]]:
    cells: set[Tuple[int, int]] = set()
    for node in node_items:
        x, y = latlon_to_xy_m(node["lat"], node["lon"], origin_lat, origin_lon)
        cells.add((int(math.floor(x / cell_size_m)), int(math.floor(y / cell_size_m))))
    return cells


def age_lower_bound(label: str) -> int | None:
    text = str(label).strip()
    if not text or text == "합계":
        return None
    if "~" in text:
        start = text.split("~", 1)[0]
        digits = "".join(ch for ch in start if ch.isdigit())
        return int(digits) if digits else None
    digits = "".join(ch for ch in text if ch.isdigit())
    return int(digits) if digits else None


def legacy_read_population_table_unused(path: Path | None) -> dict | None:
    if path is None:
        return None

    for encoding in ("utf-8-sig", "utf-8", "cp949"):
        try:
            with path.open("r", encoding=encoding, newline="") as handle:
                rows = list(csv.reader(handle))
            break
        except Exception:
            rows = []
    if len(rows) < 3:
        return None

    first_header = rows[0]

    if first_header[:3] == ["동별", "연령별", "항목"]:
        latest_period = max((cell for cell in first_header[4:] if cell), default="")
        if not latest_period:
            return None
        latest_period_index = first_header.index(latest_period)
        by_dong: Dict[str, dict] = {}
        by_district: Dict[str, dict] = {}

        for row in rows[1:]:
            if len(row) <= latest_period_index:
                continue
            dong = normalize_dong_name(row[0])
            age_band = str(row[1]).strip()
            item = str(row[2]).strip()
            if not dong or item != "계":
                continue
            lower_bound = age_lower_bound(age_band)
            value = parse_int_from_text(row[latest_period_index])
            if value is None:
                continue
            if dong == "합계":
                continue
            if dong.endswith("구"):
                district = dong
                bucket = by_district.setdefault(
                    district,
                    {"district": district, "total_population": 0, "elderly_population": 0, "dong_count": 0},
                )
                if age_band == "합계":
                    bucket["total_population"] = value
                elif lower_bound is not None and lower_bound >= 65:
                    bucket["elderly_population"] += value
            else:
                bucket = by_dong.setdefault(
                    dong,
                    {"dong": dong, "total_population": 0, "elderly_population": 0},
                )
                if age_band == "합계":
                    bucket["total_population"] = value
                elif lower_bound is not None and lower_bound >= 65:
                    bucket["elderly_population"] += value

        for info in by_dong.values():
            total = info["total_population"]
            info["elderly_ratio"] = (info["elderly_population"] / total) if total else None

        for district, info in by_district.items():
            total = info["total_population"]
            info["elderly_ratio"] = (info["elderly_population"] / total) if total else None

        return {
            "file_name": path.name,
            "source_type": "dong_age_table",
            "granularity": "dong",
            "reference_period": latest_period,
            "age_columns": ["65세 이상 합산"],
            "by_dong": by_dong,
            "by_district": by_district,
        }

    period_headers = rows[0]
    age_headers = rows[1]
    latest_period = max(period_headers[2:], default="")
    latest_columns = [index for index, period in enumerate(period_headers) if period == latest_period]
    age_columns = []
    total_column = None
    for index in latest_columns:
        label = age_headers[index]
        if label == "합계" and total_column is None:
            total_column = index
        lower_bound = age_lower_bound(label)
        if lower_bound is not None and lower_bound >= 65:
            age_columns.append(index)

    if total_column is None or not age_columns:
        return None

    by_district: Dict[str, dict] = {}
    for row in rows[2:]:
        if len(row) < 3:
            continue
        district = normalize_district_name(row[0])
        if not district.endswith("구"):
            continue
        if row[1] != "계":
            continue
        total_population = parse_int_from_text(row[total_column]) if total_column < len(row) else None
        elderly_population = sum(parse_int_from_text(row[index]) or 0 for index in age_columns if index < len(row))
        if total_population is None:
            continue
        by_district[district] = {
            "district": district,
            "total_population": total_population,
            "elderly_population": elderly_population,
            "elderly_ratio": (elderly_population / total_population) if total_population else None,
        }

    if not by_district:
        return None

    return {
        "file_name": path.name,
        "source_type": "district_age_table",
        "granularity": "district",
        "reference_period": latest_period,
        "age_columns": [age_headers[index] for index in age_columns],
        "by_district": by_district,
    }


def read_population_table(path: Path | None) -> dict | None:
    if path is None:
        return None

    rows: List[List[str]] = []
    for encoding in ("utf-8-sig", "utf-8", "cp949"):
        try:
            with path.open("r", encoding=encoding, newline="") as handle:
                rows = list(csv.reader(handle))
            break
        except Exception:
            rows = []
    if len(rows) < 3:
        return None

    first_header = rows[0]
    if first_header[:3] == ["동별", "연령별", "항목"]:
        latest_period = max((cell for cell in first_header[4:] if cell), default="")
        if not latest_period:
            return None
        latest_period_index = first_header.index(latest_period)
        by_dong: Dict[str, dict] = {}
        by_district: Dict[str, dict] = {}
        current_district = ""

        for row in rows[1:]:
            if len(row) <= latest_period_index:
                continue
            area_name = normalize_dong_name(row[0])
            age_band = str(row[1]).strip()
            item = str(row[2]).strip()
            if not area_name or item != "계":
                continue
            lower_bound = age_lower_bound(age_band)
            value = parse_int_from_text(row[latest_period_index])
            if value is None or area_name == "합계":
                continue
            if area_name.endswith("구"):
                current_district = area_name
                bucket = by_district.setdefault(
                    current_district,
                    {"district": current_district, "total_population": 0, "elderly_population": 0, "dong_count": 0},
                )
                if age_band == "합계":
                    bucket["total_population"] = value
                elif lower_bound is not None and lower_bound >= 65:
                    bucket["elderly_population"] += value
            else:
                if not current_district:
                    continue
                bucket_key = f"{current_district}::{area_name}"
                bucket = by_dong.setdefault(
                    bucket_key,
                    {"district": current_district, "dong": area_name, "total_population": 0, "elderly_population": 0},
                )
                if age_band == "합계":
                    bucket["total_population"] = value
                elif lower_bound is not None and lower_bound >= 65:
                    bucket["elderly_population"] += value

        for info in by_dong.values():
            total = info["total_population"]
            info["elderly_ratio"] = (info["elderly_population"] / total) if total else None

        for info in by_district.values():
            total = info["total_population"]
            info["elderly_ratio"] = (info["elderly_population"] / total) if total else None

        return {
            "file_name": path.name,
            "source_type": "dong_age_table",
            "granularity": "dong",
            "reference_period": latest_period,
            "age_columns": ["65세 이상 합산"],
            "by_dong": by_dong,
            "by_district": by_district,
        }

    period_headers = rows[0]
    age_headers = rows[1]
    latest_period = max(period_headers[2:], default="")
    latest_columns = [index for index, period in enumerate(period_headers) if period == latest_period]
    age_columns = []
    total_column = None
    for index in latest_columns:
        label = age_headers[index]
        if label == "합계" and total_column is None:
            total_column = index
        lower_bound = age_lower_bound(label)
        if lower_bound is not None and lower_bound >= 65:
            age_columns.append(index)

    if total_column is None or not age_columns:
        return None

    by_district: Dict[str, dict] = {}
    for row in rows[2:]:
        if len(row) < 3:
            continue
        district = normalize_district_name(row[0])
        if not district.endswith("구") or row[1] != "계":
            continue
        total_population = parse_int_from_text(row[total_column]) if total_column < len(row) else None
        elderly_population = sum(parse_int_from_text(row[index]) or 0 for index in age_columns if index < len(row))
        if total_population is None:
            continue
        by_district[district] = {
            "district": district,
            "total_population": total_population,
            "elderly_population": elderly_population,
            "elderly_ratio": (elderly_population / total_population) if total_population else None,
        }

    if not by_district:
        return None

    return {
        "file_name": path.name,
        "source_type": "district_age_table",
        "granularity": "district",
        "reference_period": latest_period,
        "age_columns": [age_headers[index] for index in age_columns],
        "by_district": by_district,
    }


def choose_population_dataset(paths: List[Path]) -> dict | None:
    candidates = []
    for path in paths:
        parsed = read_population_table(path)
        if parsed:
            candidates.append(parsed)
    if not candidates:
        return None
    priority = {"dong": 2, "district": 1}
    candidates.sort(
        key=lambda item: (
            priority.get(item["granularity"], 0),
            len(item.get("by_dong", item.get("by_district", {}))),
            item["reference_period"],
        ),
        reverse=True,
    )
    return candidates[0]


def compute_sgis_centroid_access(
    credentials: dict | None,
    sgis_official: dict | None,
    elderly_population: dict | None,
    nodes: Dict[int, dict],
    all_distances: Dict[int, float],
    owners: Dict[int, int],
    centers: List[dict],
) -> tuple[dict, dict | None, str | None]:
    if not credentials or not sgis_official or not elderly_population or elderly_population.get("granularity") != "dong":
        return {}, None, None

    cache_path = SGIS_CACHE_DIR / "dong_geocode_wgs84.json"
    geocode_cache = load_json_cache(cache_path) or {}
    centroid_stats: Dict[str, dict] = {}
    error_message = None

    try:
        for population_key, info in elderly_population["by_dong"].items():
            key = (info["district"], info["dong"])
            official = sgis_official["official_by_key"].get(key)
            if not official:
                continue
            geo = fetch_sgis_geocode_wgs84(credentials, official["full_name"], geocode_cache)
            if not geo or not geo.get("ok") or geo.get("x") is None or geo.get("y") is None:
                continue
            lon = float(geo["x"])
            lat = float(geo["y"])
            node_id, snap_distance = nearest_node_id(nodes, lat, lon)
            network_distance = all_distances.get(node_id, float("inf"))
            total_distance = network_distance + snap_distance if math.isfinite(network_distance) else float("inf")
            owner_index = owners.get(node_id)
            centroid_stats[population_key] = {
                "district": info["district"],
                "dong": info["dong"],
                "elderly_population": info["elderly_population"],
                "lat": lat,
                "lon": lon,
                "snap_distance_m": snap_distance,
                "network_distance_m": network_distance if math.isfinite(network_distance) else None,
                "total_distance_m": total_distance if math.isfinite(total_distance) else None,
                "covered": math.isfinite(total_distance) and total_distance <= WALKING_DISTANCE_M,
                "nearest_center": centers[owner_index]["name"] if owner_index is not None else None,
                "matching": geo.get("matching"),
            }
    except Exception as exc:
        error_message = str(exc)
    finally:
        save_json_cache(cache_path, geocode_cache)

    if not centroid_stats:
        return centroid_stats, None, error_message

    summary = {
        "geocoded_dong_count": len(centroid_stats),
        "covered_dong_count": sum(1 for item in centroid_stats.values() if item["covered"]),
        "uncovered_dong_count": sum(1 for item in centroid_stats.values() if not item["covered"]),
        "covered_elderly": sum(item["elderly_population"] for item in centroid_stats.values() if item["covered"]),
        "uncovered_elderly": sum(item["elderly_population"] for item in centroid_stats.values() if not item["covered"]),
    }
    total_elderly = summary["covered_elderly"] + summary["uncovered_elderly"]
    summary["coverage_ratio"] = (summary["covered_elderly"] / total_elderly) if total_elderly else None
    return centroid_stats, summary, error_message


def choose_living_population_dataset(paths: List[Path], district_code_map: Dict[str, str]) -> dict | None:
    if not paths:
        return None

    candidates = []
    for path in paths:
        parsed = read_living_population_table(path, district_code_map)
        if parsed:
            candidates.append(parsed)
    if not candidates:
        return None

    candidates.sort(
        key=lambda item: (
            item["reference_date"],
            item["district_count"],
        ),
        reverse=True,
    )
    return candidates[0]


def average_for_hours(hour_map: Dict[str, float], hours: Tuple[str, ...]) -> float | None:
    values = [hour_map[hour] for hour in hours if hour in hour_map]
    return mean(values) if values else None


def read_living_population_table(path: Path | None, district_code_map: Dict[str, str]) -> dict | None:
    if path is None or not path.exists():
        return None

    latest_date = ""
    for encoding in ("cp949", "utf-8-sig", "utf-8"):
        try:
            with path.open("r", encoding=encoding, newline="") as handle:
                reader = csv.reader(handle)
                header = next(reader)
                for row in reader:
                    if row and row[0] and row[0] > latest_date:
                        latest_date = row[0]
            break
        except Exception:
            latest_date = ""
    if not latest_date:
        return None

    district_hourly_elderly: Dict[str, Dict[str, float]] = defaultdict(lambda: defaultdict(float))
    district_hourly_total: Dict[str, Dict[str, float]] = defaultdict(lambda: defaultdict(float))
    city_hourly_elderly: Dict[str, float] = defaultdict(float)
    city_hourly_total: Dict[str, float] = defaultdict(float)

    elderly_indexes = [17, 18, 31, 32]
    used_encoding = "cp949"
    for encoding in ("cp949", "utf-8-sig", "utf-8"):
        try:
            with path.open("r", encoding=encoding, newline="") as handle:
                reader = csv.reader(handle)
                header = next(reader)
                if len(header) < 33 or header[0] != "일자":
                    return None
                used_encoding = encoding
                for row in reader:
                    if len(row) < 33 or row[0] != latest_date:
                        continue
                    hour = str(row[1]).strip().zfill(2)
                    district_code = str(row[2]).strip()[:5]
                    district = district_code_map.get(district_code)
                    if not district:
                        continue
                    total_value = parse_float_from_text(row[4]) or 0.0
                    elderly_value = sum(parse_float_from_text(row[index]) or 0.0 for index in elderly_indexes)
                    district_hourly_total[district][hour] += total_value
                    district_hourly_elderly[district][hour] += elderly_value
                    city_hourly_total[hour] += total_value
                    city_hourly_elderly[hour] += elderly_value
            break
        except Exception:
            continue

    if not district_hourly_elderly:
        return None

    by_district: Dict[str, dict] = {}
    for district, hour_map in district_hourly_elderly.items():
        total_hour_map = district_hourly_total[district]
        peak_hour = max(hour_map, key=hour_map.get)
        by_district[district] = {
            "district": district,
            "elderly_hourly": {hour: hour_map.get(hour, 0.0) for hour in sorted(hour_map)},
            "total_hourly": {hour: total_hour_map.get(hour, 0.0) for hour in sorted(total_hour_map)},
            "elderly_daily_avg": mean(hour_map.values()) if hour_map else None,
            "elderly_day_avg": average_for_hours(hour_map, DAYTIME_HOURS),
            "elderly_night_avg": average_for_hours(hour_map, NIGHTTIME_HOURS),
            "elderly_peak": hour_map[peak_hour],
            "elderly_peak_hour": peak_hour,
            "total_daily_avg": mean(total_hour_map.values()) if total_hour_map else None,
        }

    city_peak_hour = max(city_hourly_elderly, key=city_hourly_elderly.get)
    city_summary = {
        "elderly_hourly": {hour: city_hourly_elderly.get(hour, 0.0) for hour in sorted(city_hourly_elderly)},
        "total_hourly": {hour: city_hourly_total.get(hour, 0.0) for hour in sorted(city_hourly_total)},
        "elderly_daily_avg": mean(city_hourly_elderly.values()) if city_hourly_elderly else None,
        "elderly_day_avg": average_for_hours(city_hourly_elderly, DAYTIME_HOURS),
        "elderly_night_avg": average_for_hours(city_hourly_elderly, NIGHTTIME_HOURS),
        "elderly_peak": city_hourly_elderly.get(city_peak_hour),
        "elderly_peak_hour": city_peak_hour,
    }

    return {
        "file_name": path.name,
        "source_type": "living_population_grid",
        "granularity": "district_from_grid",
        "reference_date": latest_date,
        "district_count": len(by_district),
        "encoding": used_encoding,
        "by_district": by_district,
        "city_summary": city_summary,
    }


def format_distance_text(value: float | None) -> str:
    if value is None or not math.isfinite(value):
        return "연결 단절"
    return f"{round(value):,}m"


def serialize_center(center: dict) -> dict:
    return {
        "name": center["name"],
        "district": center["district"],
        "type": center["type"],
        "road_address": center["road_address"],
        "lat": center["lat"],
        "lon": center["lon"],
        "snap_distance_m": center["snap_distance_m"],
        "isochrone_polygon": center["isochrone_polygon"],
        "isochrone_area_m2": center["isochrone_area_m2"],
        "sample_edge_geometries": center["sample_edge_geometries"],
        "reachable_node_count": center["reachable_node_count"],
        "reachable_edge_count": center["reachable_edge_count"],
        "reachable_network_length_m": center["reachable_network_length_m"],
        "farthest_network_distance_m": center["farthest_network_distance_m"],
        "programs": center["programs"],
        "estimated_served_elderly": center.get("estimated_served_elderly"),
        "elderly_service_reference_index": center.get("elderly_service_reference_index"),
        "estimated_served_districts": center.get("estimated_served_districts", []),
    }


def build_analysis() -> dict:
    ensure_project_structure()
    sgis_credentials = read_sgis_credentials()
    sgis_boundary_data = None
    sgis_boundary_error = None
    sgis_official = None
    if sgis_credentials:
        try:
            sgis_boundary_data = fetch_sgis_hadmarea(sgis_credentials)
            sgis_official = parse_sgis_official_dongs(sgis_boundary_data)
        except Exception as exc:
            sgis_boundary_error = str(exc)
    center_csv, hospital_csv, network_csv, population_csvs, living_population_csvs = find_csv_files()
    centers = read_centers(center_csv)
    if hospital_csv:
        hospitals = read_hospital_facilities(hospital_csv)
        centers += hospitals
        print(f"  치매안심센터 {len(centers) - len(hospitals)}개 + 협약병원/안심병원 {len(hospitals)}개 = 총 {len(centers)}개 시설로 커버리지 계산")
    network = read_network(network_csv)
    elderly_population = choose_population_dataset(population_csvs)
    living_population = choose_living_population_dataset(living_population_csvs, network["district_code_map"])

    nodes = network["nodes"]
    edges = network["edges"]
    adjacency = network["adjacency"]

    city_origin_lat = mean(node["lat"] for node in nodes.values())
    city_origin_lon = mean(node["lon"] for node in nodes.values())

    district_nodes: Dict[str, List[int]] = defaultdict(list)
    district_node_total: Counter[str] = Counter()
    dong_nodes: Dict[str, List[int]] = defaultdict(list)
    district_dong_nodes: Dict[Tuple[str, str], List[int]] = defaultdict(list)
    for node_id, node in nodes.items():
        district_nodes[node["district"]].append(node_id)
        district_node_total[node["district"]] += 1
        dong_name = normalize_dong_name(node["dong"])
        if dong_name:
            dong_nodes[dong_name].append(node_id)
            district_dong_nodes[(node["district"], dong_name)].append(node_id)

    for center in centers:
        node_id, snap_distance = nearest_node_id(nodes, center["lat"], center["lon"])
        center["nearest_node_id"] = node_id
        center["snap_distance_m"] = snap_distance
        distances, edge_indexes = dijkstra_with_cutoff(adjacency, node_id, WALKING_DISTANCE_M)
        center["reachable_node_count"] = len(distances)
        center["reachable_edge_count"] = len(edge_indexes)
        center["reachable_network_length_m"] = sum(edges[index]["length_m"] for index in edge_indexes)
        center["farthest_network_distance_m"] = max(distances.values()) if distances else 0.0
        reachable_nodes = [nodes[node_id] for node_id in distances]
        center["isochrone_polygon"] = radial_isochrone_polygon(center["lat"], center["lon"], reachable_nodes)
        center["isochrone_area_m2"] = polygon_area_m2(center["isochrone_polygon"])
        sample_edges = sorted(edge_indexes, key=lambda index: edges[index]["length_m"], reverse=True)[:CENTER_LINK_SAMPLE_LIMIT]
        center["sample_edge_geometries"] = [edges[index]["geometry"] for index in sample_edges]
        center["reachable_node_ids_set"] = set(distances.keys())

    source_nodes = [center["nearest_node_id"] for center in centers]
    all_distances, owners = multi_source_dijkstra(adjacency, source_nodes)
    sgis_centroid_stats, sgis_centroid_summary, sgis_centroid_error = compute_sgis_centroid_access(
        sgis_credentials,
        sgis_official,
        elderly_population,
        nodes,
        all_distances,
        owners,
        centers,
    )

    covered_node_ids = {node_id for node_id, distance_m in all_distances.items() if distance_m <= WALKING_DISTANCE_M}
    uncovered_node_ids = set(nodes) - covered_node_ids
    disconnected_node_ids = {node_id for node_id in nodes if not math.isfinite(all_distances.get(node_id, float("inf")))}

    city_cells = build_grid_cells(nodes.values(), city_origin_lat, city_origin_lon)
    covered_cells = build_grid_cells((nodes[node_id] for node_id in covered_node_ids), city_origin_lat, city_origin_lon)
    uncovered_cells = city_cells - covered_cells

    estimated_city_area_m2 = len(city_cells) * (GRID_CELL_M**2)
    estimated_covered_area_m2 = len(covered_cells) * (GRID_CELL_M**2)
    estimated_gap_area_m2 = len(uncovered_cells) * (GRID_CELL_M**2)

    covered_edge_indexes: set[int] = set()
    uncovered_edge_indexes: set[int] = set()
    for edge_index, edge in enumerate(edges):
        start_covered = edge["start"] in covered_node_ids
        end_covered = edge["end"] in covered_node_ids
        if start_covered and end_covered:
            covered_edge_indexes.add(edge_index)
        elif edge["start"] in uncovered_node_ids or edge["end"] in uncovered_node_ids:
            uncovered_edge_indexes.add(edge_index)

    owner_district_node_counts: Dict[int, Counter[str]] = defaultdict(Counter)
    owner_dong_node_counts: Dict[int, Counter[Tuple[str, str]]] = defaultdict(Counter)
    for node_id, owner_index in owners.items():
        distance_m = all_distances.get(node_id, float("inf"))
        if distance_m <= WALKING_DISTANCE_M:
            district = nodes[node_id]["district"]
            owner_district_node_counts[owner_index][district] += 1
            dong_name = normalize_dong_name(nodes[node_id]["dong"])
            if dong_name:
                owner_dong_node_counts[owner_index][(district, dong_name)] += 1

    dong_coverage_stats: Dict[str, dict] = {}
    if elderly_population and elderly_population["granularity"] == "dong":
        for population_key, info in elderly_population["by_dong"].items():
            district = info["district"]
            dong_name = info["dong"]
            node_ids = district_dong_nodes.get((district, dong_name), [])
            node_total = len(node_ids)
            covered_count = sum(1 for node_id in node_ids if node_id in covered_node_ids)
            coverage_ratio = (covered_count / node_total) if node_total else None
            if coverage_ratio is None:
                continue
            estimated_covered = info["elderly_population"] * coverage_ratio
            dong_coverage_stats[population_key] = {
                "key": population_key,
                "dong": dong_name,
                "district": district,
                "elderly_population": info["elderly_population"],
                "total_population": info["total_population"],
                "elderly_ratio": info["elderly_ratio"],
                "node_total": node_total,
                "covered_nodes": covered_count,
                "coverage_ratio": coverage_ratio,
                "estimated_covered_elderly": estimated_covered,
                "estimated_uncovered_elderly": info["elderly_population"] - estimated_covered,
            }

    dong_match_stats = None
    if elderly_population and elderly_population["granularity"] == "dong":
        population_dong_keys = {(info["district"], info["dong"]) for info in elderly_population["by_dong"].values()}
        network_dong_keys = set(district_dong_nodes)
        matched = population_dong_keys & network_dong_keys
        unmatched_population = sorted(f"{district} {dong}" for district, dong in (population_dong_keys - network_dong_keys))
        unmatched_network = sorted(f"{district} {dong}" for district, dong in (network_dong_keys - population_dong_keys))
        dong_match_stats = {
            "population_dong_count": len(population_dong_keys),
            "network_dong_count": len(network_dong_keys),
            "matched_dong_count": len(matched),
            "unmatched_population_dongs": unmatched_population[:20],
            "unmatched_network_dongs": unmatched_network[:20],
        }
        if sgis_official:
            official_keys = set(sgis_official["official_by_key"])
            population_sgis_keys = population_dong_keys & official_keys
            network_sgis_keys = network_dong_keys & official_keys
            shared_sgis_keys = population_sgis_keys & network_sgis_keys
            dong_match_stats["sgis_official_dong_count"] = len(official_keys)
            dong_match_stats["sgis_population_mapped_count"] = len(population_sgis_keys)
            dong_match_stats["sgis_network_mapped_count"] = len(network_sgis_keys)
            dong_match_stats["sgis_shared_code_count"] = len(shared_sgis_keys)
            dong_match_stats["sgis_unmatched_population_dongs"] = sorted(
                f"{district} {dong}" for district, dong in (population_dong_keys - official_keys)
            )[:20]

    sgis_summary = {
        "credentials_available": bool(sgis_credentials),
        "boundary_linked": bool(sgis_official),
        "boundary_year": sgis_official["year"] if sgis_official else None,
        "official_dong_count": len(sgis_official["official_dongs"]) if sgis_official else 0,
        "error": sgis_boundary_error,
    }

    district_summary = []
    for district, node_total in sorted(district_node_total.items()):
        district_node_ids = district_nodes[district]
        finite_distances = [all_distances.get(node_id, float("inf")) for node_id in district_node_ids]
        covered_count = sum(1 for value in finite_distances if value <= WALKING_DISTANCE_M)
        coverage_ratio = covered_count / node_total if node_total else 0.0
        finite_only = [value for value in finite_distances if math.isfinite(value)]
        average_distance = mean(finite_only) if finite_only else 0.0
        p90_distance = quantile(finite_only, 0.9)
        district_all_cells = build_grid_cells((nodes[node_id] for node_id in district_node_ids), city_origin_lat, city_origin_lon)
        district_covered_cells = build_grid_cells(
            (nodes[node_id] for node_id in district_node_ids if node_id in covered_node_ids),
            city_origin_lat,
            city_origin_lon,
        )
        district_gap_cells = district_all_cells - district_covered_cells
        district_disconnected = sum(1 for node_id in district_node_ids if node_id in disconnected_node_ids)

        item = {
            "district": district,
            "node_total": node_total,
            "covered_nodes": covered_count,
            "coverage_ratio": coverage_ratio,
            "average_distance_m": average_distance,
            "p90_distance_m": p90_distance,
            "center_count": sum(1 for center in centers if center["district"] == district),
            "disconnected_nodes": district_disconnected,
            "estimated_area_m2": len(district_all_cells) * (GRID_CELL_M**2),
            "estimated_covered_area_m2": len(district_covered_cells) * (GRID_CELL_M**2),
            "estimated_gap_area_m2": len(district_gap_cells) * (GRID_CELL_M**2),
        }
        item["gap_ratio"] = 1 - coverage_ratio
        if elderly_population and district in elderly_population["by_district"]:
            elderly_info = elderly_population["by_district"][district]
            if elderly_population["granularity"] == "dong":
                district_dong_stats = [item for item in dong_coverage_stats.values() if item["district"] == district]
                estimated_covered_elderly = sum(item["estimated_covered_elderly"] for item in district_dong_stats)
                estimated_uncovered_elderly = sum(item["estimated_uncovered_elderly"] for item in district_dong_stats)
                dong_count = len(district_dong_stats)
            else:
                estimated_covered_elderly = elderly_info["elderly_population"] * coverage_ratio
                estimated_uncovered_elderly = elderly_info["elderly_population"] - estimated_covered_elderly
                dong_count = None
            gap_area_km2 = item["estimated_gap_area_m2"] / 1_000_000
            item["elderly_population"] = elderly_info["elderly_population"]
            item["total_population"] = elderly_info["total_population"]
            item["elderly_ratio"] = elderly_info["elderly_ratio"]
            item["estimated_covered_elderly"] = estimated_covered_elderly
            item["estimated_uncovered_elderly"] = estimated_uncovered_elderly
            item["elderly_gap_density"] = estimated_uncovered_elderly / gap_area_km2 if gap_area_km2 > 0 else None
            item["elderly_gap_score"] = estimated_uncovered_elderly * max(1.0, average_distance / WALKING_DISTANCE_M)
            item["elderly_gap_reference_index"] = estimated_uncovered_elderly / 1000
            item["matched_dong_count"] = dong_count
            item["centers_per_10000_elderly"] = (
                item["center_count"] / elderly_info["elderly_population"] * 10_000
                if elderly_info["elderly_population"] > 0
                else None
            )
        if living_population and district in living_population["by_district"]:
            living_info = living_population["by_district"][district]
            item["living_elderly_daily_avg"] = living_info["elderly_daily_avg"]
            item["living_elderly_day_avg"] = living_info["elderly_day_avg"]
            item["living_elderly_night_avg"] = living_info["elderly_night_avg"]
            item["living_elderly_peak"] = living_info["elderly_peak"]
            item["living_elderly_peak_hour"] = living_info["elderly_peak_hour"]
            item["living_total_daily_avg"] = living_info["total_daily_avg"]
            item["living_elderly_gap_score"] = (
                (living_info["elderly_day_avg"] or 0.0) * max(1.0, average_distance / WALKING_DISTANCE_M) * item["gap_ratio"]
            )
            if item.get("elderly_population"):
                item["living_to_registered_elderly_ratio"] = (living_info["elderly_daily_avg"] or 0.0) / item["elderly_population"]
        if sgis_centroid_stats:
            district_centroids = [entry for entry in sgis_centroid_stats.values() if entry["district"] == district]
            if district_centroids:
                centroid_total_elderly = sum(entry["elderly_population"] for entry in district_centroids)
                centroid_uncovered_elderly = sum(entry["elderly_population"] for entry in district_centroids if not entry["covered"])
                centroid_weighted_dist = sum(
                    (entry["total_distance_m"] or 0.0) * entry["elderly_population"] for entry in district_centroids if entry["total_distance_m"] is not None
                )
                centroid_weight_base = sum(entry["elderly_population"] for entry in district_centroids if entry["total_distance_m"] is not None)
                item["sgis_centroid_dong_count"] = len(district_centroids)
                item["sgis_centroid_uncovered_elderly"] = centroid_uncovered_elderly
                item["sgis_centroid_coverage_ratio"] = 1 - (centroid_uncovered_elderly / centroid_total_elderly) if centroid_total_elderly else None
                item["sgis_centroid_average_distance_m"] = (centroid_weighted_dist / centroid_weight_base) if centroid_weight_base else None
        district_summary.append(item)

    for index, center in enumerate(centers):
        served_districts = owner_district_node_counts.get(index, Counter())
        center["estimated_served_districts"] = [
            {"district": district, "node_share": count / district_node_total[district]}
            for district, count in served_districts.items()
        ]
        center["estimated_served_districts"].sort(key=lambda item: item["node_share"], reverse=True)
        if elderly_population:
            if elderly_population["granularity"] == "dong":
                center["estimated_served_elderly"] = sum(
                    elderly_population["by_dong"][f"{district}::{dong_name}"]["elderly_population"] * (count / len(district_dong_nodes[(district, dong_name)]))
                    for (district, dong_name), count in owner_dong_node_counts.get(index, Counter()).items()
                    if f"{district}::{dong_name}" in elderly_population["by_dong"]
                    and (district, dong_name) in district_dong_nodes
                    and len(district_dong_nodes[(district, dong_name)]) > 0
                )
            else:
                center["estimated_served_elderly"] = sum(
                    elderly_population["by_district"][district]["elderly_population"] * (count / district_node_total[district])
                    for district, count in served_districts.items()
                    if district in elderly_population["by_district"] and district_node_total[district] > 0
                )
            center["elderly_service_reference_index"] = center["estimated_served_elderly"] / 1000
        else:
            center["estimated_served_elderly"] = None
            center["elderly_service_reference_index"] = None

    blind_spot_candidates = []
    for node_id, node in nodes.items():
        distance_m = all_distances.get(node_id, float("inf"))
        if math.isfinite(distance_m) and distance_m <= WALKING_DISTANCE_M:
            continue
        owner_index = owners.get(node_id)
        nearest_center = centers[owner_index]["name"] if owner_index is not None else "연결 단절"
        blind_spot_candidates.append(
            {
                "node_id": node_id,
                "district": node["district"],
                "dong": node["dong"] or "-",
                "lat": node["lat"],
                "lon": node["lon"],
                "distance_m": distance_m if math.isfinite(distance_m) else None,
                "distance_text": format_distance_text(distance_m if math.isfinite(distance_m) else None),
                "nearest_center": nearest_center,
                "status": "disconnected" if node_id in disconnected_node_ids else "over_limit",
                "sort_value": float("inf") if node_id in disconnected_node_ids else distance_m,
            }
        )

    blind_spot_candidates.sort(key=lambda item: (item["sort_value"], item["district"], item["dong"]), reverse=True)
    blind_spots = blind_spot_candidates[:BLIND_SPOT_FULL_COUNT]

    blind_zone_groups: Dict[Tuple[str, str], dict] = {}
    for item in blind_spot_candidates:
        key = (item["district"], item["dong"])
        zone = blind_zone_groups.setdefault(
            key,
            {
                "district": item["district"],
                "dong": item["dong"],
                "node_count": 0,
                "disconnected_count": 0,
                "worst_distance_m": None,
                "representative_center": item["nearest_center"],
            },
        )
        zone["node_count"] += 1
        if item["status"] == "disconnected":
            zone["disconnected_count"] += 1
        if zone["worst_distance_m"] is None:
            zone["worst_distance_m"] = item["distance_m"]
        elif item["distance_m"] is None:
            zone["worst_distance_m"] = None
        elif zone["worst_distance_m"] is not None:
            zone["worst_distance_m"] = max(zone["worst_distance_m"], item["distance_m"])

    blind_spot_zones = sorted(
        blind_zone_groups.values(),
        key=lambda zone: (zone["disconnected_count"], float("inf") if zone["worst_distance_m"] is None else zone["worst_distance_m"], zone["node_count"]),
        reverse=True,
    )[:BLIND_ZONE_COUNT]
    for zone in blind_spot_zones:
        zone["worst_distance_text"] = format_distance_text(zone["worst_distance_m"])

    top_access = sorted(district_summary, key=lambda item: item["coverage_ratio"], reverse=True)[:5]
    low_access = sorted(district_summary, key=lambda item: item["coverage_ratio"])[:5]
    largest_gap = sorted(district_summary, key=lambda item: item["estimated_gap_area_m2"], reverse=True)[:5]
    vulnerable_demand_gap = []
    uncovered_elderly_rank = []
    sgis_centroid_uncovered_rank = []
    living_pressure_rank = []
    living_night_rank = []
    if elderly_population:
        vulnerable_demand_gap = sorted(
            [item for item in district_summary if item.get("elderly_gap_score") is not None],
            key=lambda item: item["elderly_gap_score"],
            reverse=True,
        )[:5]
        uncovered_elderly_rank = sorted(
            [item for item in district_summary if item.get("estimated_uncovered_elderly") is not None],
            key=lambda item: item["estimated_uncovered_elderly"],
            reverse=True,
        )[:5]
        sgis_centroid_uncovered_rank = sorted(
            [item for item in district_summary if item.get("sgis_centroid_uncovered_elderly") is not None],
            key=lambda item: item["sgis_centroid_uncovered_elderly"],
            reverse=True,
        )[:5]
    if living_population:
        living_pressure_rank = sorted(
            [item for item in district_summary if item.get("living_elderly_gap_score") is not None],
            key=lambda item: item["living_elderly_gap_score"],
            reverse=True,
        )[:5]
        living_night_rank = sorted(
            [item for item in district_summary if item.get("living_elderly_night_avg") is not None],
            key=lambda item: item["living_elderly_night_avg"],
            reverse=True,
        )[:5]

    center_rankings = {
        "area": sorted(centers, key=lambda item: item["isochrone_area_m2"], reverse=True)[:5],
        "reach": sorted(centers, key=lambda item: item["reachable_network_length_m"], reverse=True)[:5],
        "elderly": sorted(
            [center for center in centers if center.get("estimated_served_elderly") is not None],
            key=lambda item: item["estimated_served_elderly"],
            reverse=True,
        )[:5],
    }

    city_coverage_sample = [
        edges[index]["geometry"]
        for index in sorted(covered_edge_indexes, key=lambda index: edges[index]["length_m"], reverse=True)[:CITY_LINK_SAMPLE_LIMIT]
    ]
    city_gap_sample = [
        edges[index]["geometry"]
        for index in sorted(uncovered_edge_indexes, key=lambda index: edges[index]["length_m"], reverse=True)[:CITY_LINK_SAMPLE_LIMIT]
    ]

    elderly_overview = None
    if elderly_population:
        total_elderly = sum(item["elderly_population"] for item in elderly_population["by_district"].values())
        uncovered_elderly = sum(item.get("estimated_uncovered_elderly", 0.0) for item in district_summary)
        elderly_overview = {
            "total_elderly": total_elderly,
            "estimated_covered_elderly": total_elderly - uncovered_elderly,
            "estimated_uncovered_elderly": uncovered_elderly,
            "elderly_coverage_ratio": 1 - (uncovered_elderly / total_elderly) if total_elderly else None,
            "source_file": elderly_population["file_name"],
            "reference_period": elderly_population["reference_period"],
            "age_columns": elderly_population["age_columns"],
            "granularity": elderly_population["granularity"],
            "population_units": len(elderly_population.get("by_dong", elderly_population.get("by_district", {}))),
        }
        if living_population:
            elderly_overview["living_population_file"] = living_population["file_name"]
            elderly_overview["living_reference_date"] = living_population["reference_date"]
            elderly_overview["living_city_day_avg"] = living_population["city_summary"]["elderly_day_avg"]
            elderly_overview["living_city_night_avg"] = living_population["city_summary"]["elderly_night_avg"]
            elderly_overview["living_city_peak"] = living_population["city_summary"]["elderly_peak"]
            elderly_overview["living_city_peak_hour"] = living_population["city_summary"]["elderly_peak_hour"]
        if sgis_centroid_summary:
            elderly_overview["sgis_centroid_geocoded_dong_count"] = sgis_centroid_summary["geocoded_dong_count"]
            elderly_overview["sgis_centroid_coverage_ratio"] = sgis_centroid_summary["coverage_ratio"]
            elderly_overview["sgis_centroid_uncovered_elderly"] = sgis_centroid_summary["uncovered_elderly"]

    precision_summary = {
        "population_granularity": elderly_population["granularity"] if elderly_population else "none",
        "population_precision_label": (
            "정밀도 B · 행정동 단위 참고 분석"
            if elderly_population and elderly_population["granularity"] == "dong"
            else "정밀도 C · 자치구 단위 참고 분석"
            if elderly_population and elderly_population["granularity"] == "district"
            else "인구 데이터 미결합"
        ),
        "population_precision_note": (
            "현재 인구 자료는 행정동 단위라 자치구 단위보다 정밀하지만, 생활권 내부 미시 분포까지 직접 반영한 것은 아닙니다."
            if elderly_population and elderly_population["granularity"] == "dong"
            else
            "현재 인구 자료는 자치구 단위라 센터 생활권 내부 실제 거주 분포를 직접 반영하지 못합니다."
            if elderly_population and elderly_population["granularity"] == "district"
            else "고령인구 파일이 없어서 공간 접근성 중심 결과만 제공합니다."
        ),
        "upgrade_note": "동 단위 또는 격자 단위 고령인구 파일이 확보되면 센터별 수요 추정과 취약권역 해석을 더 정밀하게 갱신할 수 있습니다.",
        "dong_match_stats": dong_match_stats,
        "living_population_available": bool(living_population),
        "sgis_credentials_available": bool(sgis_credentials),
        "sgis_boundary_linked": bool(sgis_official),
        "sgis_summary": sgis_summary,
        "sgis_centroid_summary": sgis_centroid_summary,
        "population_units": elderly_overview.get("population_units") if elderly_overview else None,
        "reference_period": elderly_overview.get("reference_period") if elderly_overview else None,
        "living_reference_date": elderly_overview.get("living_reference_date") if elderly_overview else None,
    }

    sgis_source_note = (
        f"SGIS 행정동 경계 API를 실제 호출해 {sgis_summary['official_dong_count']}개 공식 행정동 목록을 반영했습니다."
        if sgis_official
        else f"SGIS API는 아직 연결하지 않았습니다. 환경변수 {SGIS_SERVICE_ID_ENV}, {SGIS_SECURITY_KEY_ENV}를 설정하면 단계별 주소 조회, 지오코딩, 행정구역/집계구 경계 조회를 코드에 바로 붙일 수 있습니다."
    )
    if sgis_centroid_summary:
        sgis_source_note += (
            f" 공식 행정동 대표점 {sgis_centroid_summary['geocoded_dong_count']}개를 WGS84로 지오코딩해"
            f" 네트워크 접근성 교차검증도 수행했습니다."
        )

    data_description = {
        "center_file": {
            "name": center_csv.name,
            "rows": len(centers),
            "encoding": "cp949",
            "source_note": "서울시 치매안심센터 표준데이터를 사용했습니다.",
        },
        "network_file": {
            "name": network_csv.name,
            "rows": len(nodes) + len(edges),
            "encoding": "cp949",
            "source_note": "서울시 보행 네트워크 NODE/LINK 데이터를 사용했습니다.",
        },
        "elderly_file": {
            "name": elderly_population["file_name"] if elderly_population else None,
            "source_note": (
                f"{elderly_population['reference_period']} 기준 연령별 등록인구표에서 65세 이상 인구를 행정동 단위로 합산한 뒤 네트워크의 읍면동명과 결합했습니다. 중복 동명은 구+동 조합으로 분리해 읽었습니다."
                if elderly_population and elderly_population["granularity"] == "dong"
                else f"{elderly_population['reference_period']} 기준 연령별 등록인구표에서 65세 이상 인구를 자치구 단위로 합산했습니다."
            )
            if elderly_population
            else "이번 실행에서는 고령인구 CSV가 결합되지 않았습니다.",
        },
        "living_population_file": {
            "name": living_population["file_name"] if living_population else None,
            "source_note": (
                f"{living_population['reference_date']} 기준 250m격자 생활인구(내국인) 파일에서 65세 이상 추정 생활인구를 합산한 뒤 행정동코드의 자치구 prefix를 이용해 자치구 단위 시간대 보조지표를 만들었습니다."
                if living_population
                else "이번 실행에서는 생활인구 CSV가 결합되지 않았습니다."
            ),
        },
        "sgis": {
            "credentials_available": bool(sgis_credentials),
            "boundary_linked": bool(sgis_official),
            "source_note": (
                f"환경변수 {SGIS_SERVICE_ID_ENV}, {SGIS_SECURITY_KEY_ENV}가 확인되어 SGIS API 연계 준비가 완료된 상태입니다."
                if sgis_credentials
                else f"SGIS API는 아직 연결하지 않았습니다. 환경변수 {SGIS_SERVICE_ID_ENV}, {SGIS_SECURITY_KEY_ENV}를 설정하면 단계별 주소 조회, 지오코딩, 행정구역/집계구 경계 조회를 코드에 바로 붙일 수 있습니다."
            ),
        },
        "caution_note": (
            "현재 인구 데이터는 행정동 단위라 기존 자치구 단위보다 정밀하지만, 생활권 내부 실제 거주 위치를 직접 관측한 값은 아닙니다. 또 행정동명과 보행 네트워크의 읍면동명 체계가 달라 일부는 이름 정규화 후 결합했고, 일부는 끝까지 직접 연결되지 않습니다."
            if elderly_population and elderly_population["granularity"] == "dong"
            else "현재 인구 데이터는 자치구 단위입니다. 따라서 생활권 안 실제 거주 인구를 직접 관측한 값이 아니라, 자치구 내부 균등 분포를 가정한 참고치만 제공합니다."
        ),
        "upgrade_note": (
            "현재는 250m격자 생활인구를 자치구 단위 보조지표로만 사용합니다. SGIS 집계구 경계나 서울시 250m격자 경계가 들어오면 격자 단위 취약권역 지도로 확장할 수 있습니다."
            if living_population
            else "격자 단위 또는 집계구 단위 고령인구 데이터가 들어오면 동일 보고서 구조에서 더 정밀한 수요 분석으로 교체할 수 있습니다."
        ),
        "dong_match_stats": dong_match_stats,
    }
    data_description["sgis"]["source_note"] = sgis_source_note
    data_description["sgis"]["error"] = sgis_boundary_error
    data_description["sgis"]["centroid_error"] = sgis_centroid_error

    methodology = [
        f"도보 15분을 시속 {WALKING_SPEED_KMH:.1f}km 기준 약 {WALKING_DISTANCE_M:,}m 네트워크 거리로 환산했습니다.",
        "센터 좌표를 가장 가까운 보행 네트워크 노드에 연결하고, 링크 길이를 가중치로 다익스트라 탐색을 수행했습니다.",
        "커버리지와 공백 면적은 모든 노드에 동일한 전역 기준 원점을 적용한 격자 셀 점유 방식으로 다시 계산해 좌표계 불일치를 제거했습니다.",
        (
            "고령인구는 연령별 등록인구표에서 65세 이상 합산값을 사용했으며, 행정동 단위 자료는 숫자·본동 표기를 정규화한 뒤 네트워크의 읍면동명과 결합해 행정동 내부 노드 비율 기준으로 배분했습니다."
            if elderly_population and elderly_population["granularity"] == "dong"
            else "고령인구는 연령별 등록인구표에서 65세 이상 합산값을 사용했으며, 자치구 내부에 균등하게 분포한다고 가정한 참고치만 산출했습니다."
        ),
        (
            "센터별 수요값은 실제 생활권 거주 인구가 아니라, 행정동 단위 인구와 최근접 센터 소유권을 결합한 참고지수입니다."
            if elderly_population and elderly_population["granularity"] == "dong"
            else "센터별 수요값은 실제 생활권 거주 인구가 아니라, 최근접 센터 소유권과 자치구 단위 인구를 결합한 참고지수입니다."
        ),
        (
            f"생활인구 보조분석은 {living_population['reference_date']} 기준 250m격자 내국인 생활인구에서 65세 이상 추정치를 집계해 자치구별 시간대 평균으로 요약했습니다."
            if living_population
            else "생활인구 CSV가 없어서 시간대별 고령 수요 보조분석은 이번 보고서에 포함하지 않았습니다."
        ),
        (
            f"SGIS 공식 행정동 경계 {sgis_summary['official_dong_count']}개를 반영했고, 대표점 {sgis_centroid_summary['geocoded_dong_count']}개는 WGS84 지오코딩 후 네트워크 접근성으로 한 번 더 교차검증했습니다."
            if sgis_official and sgis_centroid_summary
            else f"SGIS 공식 행정동 경계 {sgis_summary['official_dong_count']}개를 반영해 행정동 코드와 명칭 매칭을 재점검했습니다."
            if sgis_official
            else "SGIS 공식 경계 연계가 없으면 행정동 코드는 이름 정규화 기반 참고 결합으로만 처리됩니다."
        ),
    ]

    policy_insight = [
        "단순히 센터 수가 적은 곳보다, 고령인구가 많고 커버리지 비율이 낮으며 평균 도달거리가 긴 자치구를 우선 검토하는 편이 실무적으로 더 유의미합니다.",
        "상위 취약지점 노드보다 취약 동네 묶음(동/구 단위)으로 보면 같은 사각지대가 반복 노출되는 곳을 더 빠르게 식별할 수 있습니다.",
        (
            "센터별 수요 참고지수는 절대 인구 예측이 아니라, 행정동 단위 인구와 최근접 센터 점유율을 결합한 상대 비교 지표로 해석하는 편이 적절합니다."
            if elderly_population and elderly_population["granularity"] == "dong"
            else "센터별 수요 참고지수는 절대 인구 예측이 아니라, 자치구 단위 자료를 바탕으로 한 상대 비교 지표로 해석하는 편이 적절합니다."
        ),
        (
            "생활인구 보조지표를 함께 보면 등록인구가 비슷해도 시간대별 고령 수요가 크게 달라지는 자치구를 별도로 식별할 수 있습니다."
            if living_population
            else "생활인구 보조지표가 들어오면 등록인구와 시간대별 체류인구를 구분해 더 입체적으로 해석할 수 있습니다."
        ),
    ]

    lead_gap_district = largest_gap[0] if largest_gap else None
    lead_low_access_district = low_access[0] if low_access else None
    lead_uncovered_district = uncovered_elderly_rank[0] if uncovered_elderly_rank else None
    lead_living_pressure_district = living_pressure_rank[0] if living_pressure_rank else None
    lead_blind_zone = blind_spot_zones[0] if blind_spot_zones else None

    report_brief = [
        {
            "title": "공간 공백",
            "headline": (
                f"{lead_gap_district['district']}의 공백 면적이 가장 큽니다."
                if lead_gap_district
                else "공간 공백 선도 자치구를 계산하지 못했습니다."
            ),
            "detail": (
                f"추정 공백 면적 {lead_gap_district['estimated_gap_area_m2'] / 1_000_000:.1f}km², 커버리지 {(lead_gap_district['coverage_ratio'] * 100):.1f}%입니다."
                if lead_gap_district
                else "입력 데이터 상태를 확인해 주세요."
            ),
        },
        {
            "title": "등록인구 공백",
            "headline": (
                f"{lead_uncovered_district['district']}의 도보 15분 밖 고령층 참고치가 가장 큽니다."
                if lead_uncovered_district
                else "등록인구 기반 고령 수요를 계산하지 못했습니다."
            ),
            "detail": (
                f"추정 공백 고령층 {round(lead_uncovered_district['estimated_uncovered_elderly']):,}명 수준입니다."
                if lead_uncovered_district
                else "등록인구 파일 결합 상태를 확인해 주세요."
            ),
        },
        {
            "title": "생활인구 압력",
            "headline": (
                f"{lead_living_pressure_district['district']}이 생활인구 기준 고령 수요압력이 가장 큽니다."
                if lead_living_pressure_district
                else "생활인구 기반 시간대 압력 분석은 아직 없습니다."
            ),
            "detail": (
                f"주간 평균 고령 생활인구 {round(lead_living_pressure_district['living_elderly_day_avg']):,}명, 공백비율 {(lead_living_pressure_district['gap_ratio'] * 100):.1f}%입니다."
                if lead_living_pressure_district
                else "250m격자 생활인구 파일과 경계 데이터가 더해지면 더 직접적으로 확장할 수 있습니다."
            ),
        },
        {
            "title": "반복 취약권역",
            "headline": (
                f"{lead_blind_zone['district']} {lead_blind_zone['dong']}이 반복 취약권역으로 가장 먼저 보입니다."
                if lead_blind_zone
                else "반복 취약권역을 산출하지 못했습니다."
            ),
            "detail": (
                f"취약 노드 {lead_blind_zone['node_count']}개, 연결 단절 {lead_blind_zone['disconnected_count']}개입니다."
                if lead_blind_zone
                else "네트워크 입력 상태를 확인해 주세요."
            ),
        },
    ]

    data_quality_matrix = [
        {
            "label": "공간 접근성",
            "grade": "A",
            "note": "보행 네트워크 최단거리 기반으로 직접 계산했습니다.",
        },
        {
            "label": "등록인구 결합",
            "grade": "B" if elderly_population and elderly_population["granularity"] == "dong" else "C",
            "note": (
                "행정동 단위 등록인구와 네트워크 읍면동명을 정규화해 결합했습니다."
                if elderly_population and elderly_population["granularity"] == "dong"
                else "자치구 단위 인구를 공간 결과에 결합했습니다."
            ),
        },
        {
            "label": "생활인구 보조분석",
            "grade": "B-" if living_population else "N/A",
            "note": (
                "250m격자 원자료를 자치구 시간대 지표로 요약했습니다."
                if living_population
                else "생활인구 파일이 없어 아직 적용하지 않았습니다."
            ),
        },
        {
            "label": "코드·경계 연계",
            "grade": "B" if sgis_official else "B-" if sgis_credentials else "C",
            "note": (
                "SGIS 공식 행정동 경계와 대표점 교차검증을 반영했습니다. 집계구 직접 중첩은 다음 단계입니다."
                if sgis_official and sgis_centroid_summary
                else "SGIS 인증정보가 준비되어 코드 기반 경계 연계 확장이 가능합니다."
                if sgis_credentials
                else "행정동·집계구 경계와 코드 기반 연계를 아직 붙이지 않았습니다."
            ),
        },
    ]

    interpretation_sections = [
        {
            "title": "무엇을 봐야 하는가",
            "items": [
                "서울시 전체 보기에서는 파란 링크가 15분 이내 도달 구간, 검은 링크가 공백 또는 단절 구간입니다.",
                "자치구 비교에서는 커버리지 비율만 보지 말고 평균거리, 공백면적, 65세 이상 인구를 함께 확인하는 편이 해석에 유리합니다.",
                "취약지점 패널에서는 개별 노드보다 동 단위로 반복되는 취약 구간을 먼저 확인하면 우선 검토 지역을 빠르게 좁힐 수 있습니다.",
            ],
        },
        {
            "title": "실무 활용 방향",
            "items": [
                "도보 15분 밖 고령층이 많은 자치구는 분소 확충, 찾아가는 서비스, 이동지원 연계 검토 대상이 됩니다.",
                "센터별 수요 참고지수는 인력 배치, 프로그램 회차, 방문형 서비스 권역 설정의 상대 비교 지표로 활용할 수 있습니다.",
                "공백 구간이 큰데 단절 노드도 많은 곳은 단순 추가 설치보다 연결 동선 개선이나 거점 재배치 검토가 필요할 수 있습니다.",
                (
                    "생활인구 보조지표에서 낮 시간 고령 수요가 큰 자치구는 등록인구 기준보다 현장 체감 수요가 더 클 수 있어 운영시간과 프로그램 회차 조정 검토에 도움이 됩니다."
                    if living_population
                    else "생활인구 보조지표가 추가되면 등록인구와 다른 시간대별 현장 수요를 함께 검토할 수 있습니다."
                ),
            ],
        },
        {
            "title": "산출방식 메모",
            "items": [
                f"도보 기준은 {WALKING_MINUTES}분, 약 {WALKING_DISTANCE_M:,}m 네트워크 최단거리입니다.",
                (
                    "고령인구는 최신 분기 블록만 사용해 65세 이상 인구를 행정동 단위로 합산하고, 숫자·본동 표기를 정규화한 뒤 네트워크의 읍면동명과 연결했습니다."
                    if elderly_population and elderly_population["granularity"] == "dong"
                    else "고령인구는 최신 분기 블록만 사용해 65세 이상 인구를 자치구 단위로 합산했습니다."
                ),
                (
                    "센터별 수요값은 실제 생활권 인구가 아니라 행정동 단위 인구를 최근접 센터 점유율 기준으로 배분한 참고지수입니다."
                    if elderly_population and elderly_population["granularity"] == "dong"
                    else "센터별 수요값은 실제 생활권 인구가 아니라 자치구 단위 인구를 배분한 참고지수입니다."
                ),
            ],
        },
        {
            "title": "해석상 주의",
            "items": [
                "현재 데이터만으로는 특정 센터 생활권 안 실제 거주 고령인구를 직접 계산할 수 없습니다.",
                (
                    f"이번 실행에서는 정규화된 행정동 {dong_match_stats['population_dong_count']}개 중 {dong_match_stats['matched_dong_count']}개가 보행 네트워크와 연결됐습니다."
                    if elderly_population and elderly_population["granularity"] == "dong" and dong_match_stats
                    else "행정동과 보행 네트워크의 명칭 체계가 달라 일부는 직접 결합되지 않을 수 있습니다."
                ),
                (
                    "따라서 현재 행정동 단위 고령인구 추정치도 우선순위 비교용으로만 보고, 개별 센터의 절대 수요 인구로 해석하지 않는 편이 안전합니다."
                    if elderly_population and elderly_population["granularity"] == "dong"
                    else "따라서 자치구 단위 고령인구 추정치는 우선순위 비교용으로만 보고, 개별 센터의 절대 수요 인구로 해석하지 않는 편이 안전합니다."
                ),
                "동 단위 또는 격자 단위 고령인구 데이터가 확보되면 센터별 수요 추정은 더 정밀하게 갱신할 수 있습니다.",
            ],
        },
    ]

    dataset_overview = {
        "center_count": len(centers),
        "district_count": len(district_summary),
        "network_nodes": len(nodes),
        "network_links": len(edges),
        "walking_distance_m": WALKING_DISTANCE_M,
        "analysis_timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "estimated_city_area_m2": estimated_city_area_m2,
        "estimated_covered_area_m2": estimated_covered_area_m2,
        "estimated_gap_area_m2": estimated_gap_area_m2,
        "city_coverage_ratio": (estimated_covered_area_m2 / estimated_city_area_m2) if estimated_city_area_m2 else 0.0,
        "skipped_edge_count": network["skipped_edge_count"],
        "disconnected_nodes": len(disconnected_node_ids),
    }

    return {
        "centers": centers,
        "frontend_centers": [serialize_center(center) for center in centers],
        "district_summary": district_summary,
        "blind_spots": blind_spots,
        "blind_spot_zones": blind_spot_zones,
        "top_access": top_access,
        "low_access": low_access,
        "largest_gap": largest_gap,
        "vulnerable_demand_gap": vulnerable_demand_gap,
        "uncovered_elderly_rank": uncovered_elderly_rank,
        "center_rankings": {
            "area": [serialize_center(center) for center in center_rankings["area"]],
            "reach": [serialize_center(center) for center in center_rankings["reach"]],
            "elderly": [serialize_center(center) for center in center_rankings["elderly"]],
        },
        "city_coverage_sample": city_coverage_sample,
        "city_gap_sample": city_gap_sample,
        "data_description": data_description,
        "methodology": methodology,
        "policy_insight": policy_insight,
        "interpretation_sections": interpretation_sections,
        "dataset_overview": dataset_overview,
        "precision_summary": precision_summary,
        "report_brief": report_brief,
        "data_quality_matrix": data_quality_matrix,
        "elderly_population": elderly_population,
        "elderly_overview": elderly_overview,
        "living_population": living_population,
        "living_pressure_rank": living_pressure_rank,
        "living_night_rank": living_night_rank,
        "sgis_centroid_uncovered_rank": sgis_centroid_uncovered_rank,
        "dong_match_stats": dong_match_stats,
    }


def generate_html(analysis: dict) -> str:
    overview = analysis["dataset_overview"]
    elderly_overview = analysis["elderly_overview"]

    centers_json = json.dumps(analysis["frontend_centers"], ensure_ascii=False)
    district_json = json.dumps(analysis["district_summary"], ensure_ascii=False)
    blind_spots_json = json.dumps(analysis["blind_spots"], ensure_ascii=False)
    blind_zones_json = json.dumps(analysis["blind_spot_zones"], ensure_ascii=False)
    city_coverage_json = json.dumps(analysis["city_coverage_sample"], ensure_ascii=False)
    city_gap_json = json.dumps(analysis["city_gap_sample"], ensure_ascii=False)
    top_access_json = json.dumps(analysis["top_access"], ensure_ascii=False)
    low_access_json = json.dumps(analysis["low_access"], ensure_ascii=False)
    largest_gap_json = json.dumps(analysis["largest_gap"], ensure_ascii=False)
    vulnerable_demand_gap_json = json.dumps(analysis["vulnerable_demand_gap"], ensure_ascii=False)
    uncovered_elderly_json = json.dumps(analysis["uncovered_elderly_rank"], ensure_ascii=False)
    sgis_centroid_uncovered_json = json.dumps(analysis["sgis_centroid_uncovered_rank"], ensure_ascii=False)
    living_pressure_json = json.dumps(analysis["living_pressure_rank"], ensure_ascii=False)
    living_night_json = json.dumps(analysis["living_night_rank"], ensure_ascii=False)
    center_rankings_json = json.dumps(analysis["center_rankings"], ensure_ascii=False)
    methodology_json = json.dumps(analysis["methodology"], ensure_ascii=False)
    policy_json = json.dumps(analysis["policy_insight"], ensure_ascii=False)
    interpretation_json = json.dumps(analysis["interpretation_sections"], ensure_ascii=False)
    data_description_json = json.dumps(analysis["data_description"], ensure_ascii=False)
    elderly_overview_json = json.dumps(elderly_overview, ensure_ascii=False)
    precision_json = json.dumps(analysis["precision_summary"], ensure_ascii=False)
    report_brief_json = json.dumps(analysis["report_brief"], ensure_ascii=False)
    data_quality_json = json.dumps(analysis["data_quality_matrix"], ensure_ascii=False)

    elderly_summary_html = ""
    if elderly_overview:
        elderly_distribution_label = (
            "행정동 결합 기준"
            if elderly_overview["granularity"] == "dong"
            else "자치구 균등 분포 가정 기준"
        )
        elderly_source_label = (
            "행정동 단위 기준"
            if elderly_overview["granularity"] == "dong"
            else "자치구 단위 기준"
        )
        elderly_summary_html = f"""
        <div class="stat-card">
          <div class="eyebrow">65세 이상 등록인구</div>
          <strong>{elderly_overview['total_elderly']:,}명</strong>
          <span>{elderly_distribution_label} 커버 참고치 {elderly_overview['estimated_covered_elderly']:.0f}명 · 공백 참고치 {elderly_overview['estimated_uncovered_elderly']:.0f}명</span>
        </div>
        <div class="stat-card">
          <div class="eyebrow">고령층 커버리지 참고치</div>
          <strong>{(elderly_overview['elderly_coverage_ratio'] or 0) * 100:.1f}%</strong>
          <span>{elderly_overview['source_file']} · {elderly_source_label}</span>
        </div>
        """
        if elderly_overview.get("living_population_file"):
            elderly_summary_html += f"""
        <div class="stat-card">
          <div class="eyebrow">주간 고령 생활인구 평균</div>
          <strong>{round(elderly_overview['living_city_day_avg'] or 0):,}명</strong>
          <span>{elderly_overview['living_reference_date']} 기준 · 야간 평균 {round(elderly_overview['living_city_night_avg'] or 0):,}명</span>
        </div>
        <div class="stat-card">
          <div class="eyebrow">고령 생활인구 최대 시각</div>
          <strong>{elderly_overview['living_city_peak_hour']}시</strong>
          <span>해당 시각 추정 {round(elderly_overview['living_city_peak'] or 0):,}명 · {elderly_overview['living_population_file']}</span>
        </div>
            """
    else:
        elderly_summary_html = """
        <div class="stat-card">
          <div class="eyebrow">고령인구 결합 상태</div>
          <strong>미결합</strong>
          <span>등록인구 연령별 CSV를 넣으면 수요 기반 분석이 강화됩니다.</span>
        </div>
        """

    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>서울시 치매안심센터 접근성과 고령인구 도보생활권 분석</title>
  <link rel="preconnect" href="https://unpkg.com">
  <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
  <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
  <style>
    :root {{
      --bg: #eef4ff;
      --paper: #ffffff;
      --ink: #10203a;
      --muted: #52627d;
      --line: #d4dfef;
      --blue: #1f5fff;
      --blue-soft: #d9e6ff;
      --deep: #09101d;
      --rose: #e85d75;
      --rose-soft: #ffe1e7;
      --mint: #0f9f8c;
      --shadow: 0 18px 40px rgba(16, 32, 58, 0.08);
    }}
    * {{ box-sizing: border-box; }}
    html {{ scroll-behavior: smooth; }}
    body {{
      margin: 0;
      font-family: "Segoe UI", "Malgun Gothic", sans-serif;
      color: var(--ink);
      background:
        radial-gradient(circle at top left, rgba(31,95,255,0.10), transparent 28%),
        radial-gradient(circle at top right, rgba(15,159,140,0.10), transparent 24%),
        linear-gradient(180deg, #f8fbff 0%, var(--bg) 100%);
    }}
    .page {{ width: min(1520px, calc(100% - 28px)); margin: 16px auto 40px; }}
    .hero, .card {{
      background: rgba(255,255,255,0.96);
      border: 1px solid var(--line);
      border-radius: 24px;
      box-shadow: var(--shadow);
    }}
    .hero {{ padding: 28px; }}
    h1, h2, h3, p {{ margin: 0; }}
    h1 {{ font-size: clamp(30px, 5vw, 48px); line-height: 1.06; letter-spacing: -0.03em; }}
    .subtitle {{ margin-top: 14px; max-width: 1040px; color: var(--muted); font-size: 16px; line-height: 1.75; }}
    .badge {{
      display: inline-flex;
      padding: 7px 12px;
      border-radius: 999px;
      background: var(--blue-soft);
      color: #153f9d;
      font-size: 12px;
      font-weight: 700;
      letter-spacing: 0.04em;
      text-transform: uppercase;
    }}
    .top-grid, .map-grid, .metric-grid, .workspace-grid, .ranking-grid, .accordion-grid, .brief-grid, .quality-grid {{
      display: grid;
      gap: 16px;
    }}
    .top-grid {{ grid-template-columns: 1.4fr 0.9fr; margin-top: 20px; align-items: start; }}
    .metric-grid {{ grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); }}
    .map-grid {{ grid-template-columns: 1.5fr 0.9fr; margin-top: 18px; }}
    .workspace-grid {{ grid-template-columns: 1.15fr 0.95fr; margin-top: 18px; align-items: start; }}
    .ranking-grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); margin-top: 14px; }}
    .accordion-grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); margin-top: 18px; }}
    .brief-grid {{ grid-template-columns: 1.25fr 0.85fr; margin-top: 18px; align-items: start; }}
    .quality-grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
    .card {{ padding: 18px; }}
    .hero-panel {{
      display: grid;
      gap: 12px;
    }}
    .eyebrow {{
      color: var(--muted);
      font-size: 12px;
      letter-spacing: 0.05em;
      text-transform: uppercase;
      margin-bottom: 8px;
      font-weight: 700;
    }}
    .big-number {{
      font-size: 28px;
      font-weight: 800;
      line-height: 1.1;
    }}
    .hero-kicker {{
      padding: 16px 18px;
      border-radius: 18px;
      background: linear-gradient(135deg, #0f172a, #1f355d);
      color: white;
      line-height: 1.7;
    }}
    .stat-card {{
      border: 1px solid var(--line);
      border-radius: 18px;
      background: linear-gradient(180deg, #ffffff, #f9fbff);
      padding: 16px;
    }}
    .stat-card strong {{
      display: block;
      font-size: 24px;
      margin-bottom: 6px;
    }}
    .stat-card span {{
      color: var(--muted);
      font-size: 13px;
      line-height: 1.6;
    }}
    .section-title {{
      font-size: 20px;
      margin-bottom: 10px;
    }}
    .small {{
      color: var(--muted);
      font-size: 14px;
      line-height: 1.7;
    }}
    .controls {{
      display: flex;
      gap: 10px;
      flex-wrap: wrap;
      align-items: center;
      margin-bottom: 14px;
    }}
    select, button, input {{
      border: 1px solid var(--line);
      border-radius: 12px;
      padding: 10px 14px;
      font: inherit;
      color: var(--ink);
      background: white;
    }}
    button {{
      cursor: pointer;
      background: var(--blue);
      color: white;
      border-color: transparent;
      transition: transform 0.15s ease, opacity 0.15s ease;
    }}
    button:hover {{ transform: translateY(-1px); }}
    button.secondary {{
      background: white;
      color: #1d3a7c;
      border-color: var(--line);
    }}
    button.ghost {{
      background: #f8fbff;
      color: var(--ink);
      border-color: var(--line);
    }}
    .toggle-row {{
      display: flex;
      gap: 8px;
      flex-wrap: wrap;
      margin-top: 10px;
    }}
    .chip {{
      padding: 6px 10px;
      border-radius: 999px;
      background: #edf3ff;
      color: #25488f;
      font-size: 12px;
      font-weight: 700;
    }}
    #map {{
      height: 760px;
      border-radius: 22px;
      overflow: hidden;
      border: 1px solid var(--line);
    }}
    .legend {{
      display: grid;
      gap: 8px;
      margin-top: 12px;
    }}
    .legend-item {{
      display: flex;
      align-items: center;
      gap: 10px;
      color: var(--muted);
      font-size: 13px;
    }}
    .legend-swatch {{
      width: 14px;
      height: 14px;
      border-radius: 4px;
      flex: none;
    }}
    .summary-box {{
      padding: 14px 16px;
      border-radius: 18px;
      background: #f8fbff;
      border: 1px solid var(--line);
    }}
    .tab-nav {{
      display: flex;
      gap: 8px;
      flex-wrap: wrap;
      margin-bottom: 14px;
    }}
    .tab-btn.active {{
      background: var(--blue);
      color: white;
    }}
    .panel {{ display: none; }}
    .panel.active {{ display: block; }}
    .rank-card {{
      border: 1px solid var(--line);
      border-radius: 18px;
      padding: 14px;
      background: #fcfdff;
    }}
    .rank-list {{
      display: grid;
      gap: 10px;
    }}
    .rank-row {{
      display: grid;
      gap: 6px;
    }}
    .rank-head {{
      display: flex;
      justify-content: space-between;
      align-items: baseline;
      gap: 10px;
      font-size: 14px;
    }}
    .rank-meta {{
      color: var(--muted);
      font-size: 12px;
      line-height: 1.5;
    }}
    .meter {{
      height: 8px;
      border-radius: 999px;
      overflow: hidden;
      background: #e5edf8;
    }}
    .meter-fill {{
      height: 100%;
      border-radius: inherit;
      background: linear-gradient(90deg, #74a8ff, var(--blue));
    }}
    .meter-fill.low {{
      background: linear-gradient(90deg, #ff9cb0, var(--rose));
    }}
    .meter-fill.mint {{
      background: linear-gradient(90deg, #8cf0d8, var(--mint));
    }}
    .table-wrap {{
      border: 1px solid var(--line);
      border-radius: 18px;
      overflow: auto;
      max-height: 520px;
      margin-top: 12px;
      background: white;
    }}
    .table-wrap.compact {{ max-height: 360px; }}
    table {{
      width: 100%;
      border-collapse: collapse;
      font-size: 13px;
      min-width: 760px;
    }}
    th, td {{
      padding: 11px 10px;
      border-bottom: 1px solid #e7eef8;
      text-align: left;
      vertical-align: top;
    }}
    thead th {{
      position: sticky;
      top: 0;
      background: #f8fbff;
      z-index: 1;
      color: var(--muted);
      font-weight: 700;
    }}
    .detail-col.hidden {{ display: none; }}
    .muted {{ color: var(--muted); }}
    .note {{
      margin-top: 10px;
      color: var(--muted);
      font-size: 13px;
      line-height: 1.6;
    }}
    details {{
      border: 1px solid var(--line);
      border-radius: 18px;
      background: rgba(255,255,255,0.95);
      box-shadow: var(--shadow);
    }}
    summary {{
      cursor: pointer;
      list-style: none;
      padding: 18px 20px;
      font-weight: 700;
    }}
    summary::-webkit-details-marker {{ display: none; }}
    .detail-body {{
      padding: 0 20px 20px;
    }}
    .footer-banner {{
      margin-top: 18px;
      padding: 16px 18px;
      border-radius: 18px;
      background: linear-gradient(135deg, rgba(31,95,255,0.08), rgba(15,159,140,0.10));
      color: #15315a;
      line-height: 1.7;
    }}
    .brief-stack {{
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 14px;
    }}
    .brief-card {{
      border: 1px solid var(--line);
      border-radius: 18px;
      padding: 16px;
      background: linear-gradient(180deg, #ffffff, #f6f9ff);
    }}
    .brief-card strong {{
      display: block;
      font-size: 18px;
      line-height: 1.45;
      margin-bottom: 8px;
    }}
    .brief-card p {{
      color: var(--muted);
      font-size: 13px;
      line-height: 1.7;
    }}
    .quality-row {{
      display: flex;
      justify-content: space-between;
      gap: 14px;
      align-items: flex-start;
      padding: 14px 0;
      border-bottom: 1px solid #e7eef8;
    }}
    .quality-row:last-child {{
      border-bottom: none;
      padding-bottom: 0;
    }}
    .quality-copy strong {{
      display: block;
      margin-bottom: 6px;
    }}
    .quality-copy span {{
      color: var(--muted);
      font-size: 13px;
      line-height: 1.65;
    }}
    .grade-chip {{
      min-width: 54px;
      text-align: center;
      padding: 7px 10px;
      border-radius: 999px;
      background: var(--blue-soft);
      color: #153f9d;
      font-weight: 800;
      font-size: 12px;
      letter-spacing: 0.04em;
    }}
    .grade-chip.caution {{
      background: #fff1cf;
      color: #8f6300;
    }}
    .grade-chip.weak {{
      background: var(--rose-soft);
      color: #9e2140;
    }}
    @media (max-width: 1100px) {{
      .top-grid, .map-grid, .workspace-grid, .accordion-grid, .ranking-grid, .brief-grid {{
        grid-template-columns: 1fr;
      }}
      .brief-stack, .quality-grid {{
        grid-template-columns: 1fr;
      }}
      #map {{ height: 560px; }}
    }}
    @media (max-width: 720px) {{
      .page {{ width: min(100%, calc(100% - 18px)); }}
      .hero, .card {{ padding: 16px; border-radius: 20px; }}
      #map {{ height: 460px; }}
    }}
  </style>
</head>
<body>
  <div class="page">
    <section class="hero">
      <div class="badge">Seoul Dementia Accessibility</div>
      <h1>서울시 치매안심센터 접근성과<br>고령인구 도보생활권 분석</h1>
      <p class="subtitle">
        서울시 치매안심센터 위치와 보행 네트워크, 그리고 확보된 연령별 등록인구 자료를 결합해
        서울시 전체 커버 구간, 공백 구간, 취약권역, 행정동 등록인구와 250m격자 생활인구 보조지표를 함께 검토할 수 있도록 정리했습니다.
        현재 보고서는 공간 접근성 결과를 중심으로, 등록인구는 행정동 단위 참고치로, 생활인구는 자치구 단위 시간대 보조지표로 읽도록 구성했습니다.
      </p>
      <div class="top-grid">
        <div class="metric-grid">
          <div class="stat-card">
            <div class="eyebrow">분석 시점</div>
            <strong>{overview['analysis_timestamp']}</strong>
            <span>{WALKING_MINUTES}분 도보 기준 · {overview['walking_distance_m']:,}m</span>
          </div>
          <div class="stat-card">
            <div class="eyebrow">치매안심센터</div>
            <strong>{overview['center_count']}개</strong>
            <span>{overview['district_count']}개 자치구 비교</span>
          </div>
          <div class="stat-card">
            <div class="eyebrow">도보 커버리지</div>
            <strong>{overview['city_coverage_ratio'] * 100:.1f}%</strong>
            <span>추정 커버 {overview['estimated_covered_area_m2'] / 1_000_000:.1f}km²</span>
          </div>
          <div class="stat-card">
            <div class="eyebrow">공백 면적</div>
            <strong>{overview['estimated_gap_area_m2'] / 1_000_000:.1f}km²</strong>
            <span>연결 단절 노드 {overview['disconnected_nodes']:,}개</span>
          </div>
          {elderly_summary_html}
        </div>
        <div class="hero-panel">
          <div class="hero-kicker">
            <strong>화면 안내</strong><br>
            지도는 서울시 전체 커버 구간과 공백 구간을 먼저 보여주고,
            아래 패널은 자치구 비교, 고령인구 수요, 취약지점, 센터별 서비스권을 나누어 정리했습니다.
          </div>
          <div class="summary-box small">
            <strong>읽는 순서</strong><br>
            먼저 지도에서 서울 전체 커버리지와 공백을 보고, 아래 패널에서
            자치구 비교, 고령인구 참고지표, 취약지점, 센터별 수요 참고 순서로 보시면 흐름이 가장 자연스럽습니다.
          </div>
        </div>
      </div>
    </section>

    <section class="brief-grid">
      <div class="card">
        <h2 class="section-title">핵심 요약</h2>
        <p class="small">전체 커버리지, 등록인구 기반 공백, 생활인구 보조지표, 반복 취약권역을 먼저 읽고 아래 패널에서 근거를 확인하는 구조입니다.</p>
        <div id="reportBrief" class="brief-stack" style="margin-top:14px;"></div>
      </div>
      <div class="card">
        <h2 class="section-title">데이터 품질과 해석 범위</h2>
        <p class="small">지표별 해석 강도를 구분해 과도한 확정 해석을 피하고, 어디까지 직접 해석 가능한지 바로 보이도록 정리했습니다.</p>
        <div id="dataQualityMatrix" style="margin-top:10px;"></div>
      </div>
    </section>

    <section class="map-grid">
      <div class="card">
        <div class="controls">
          <select id="centerSelect"></select>
          <button id="showAllBtn" type="button">서울시 전체 보기</button>
          <button id="showCenterLinksBtn" type="button" class="secondary">전체 센터 생활권 링크</button>
          <button id="showGapBtn" type="button" class="secondary">공백 강조</button>
        </div>
        <div id="map"></div>
      </div>
      <div class="card">
        <h2 class="section-title">현재 보기 요약</h2>
        <div id="centerSummary" class="small"></div>
        <div id="precisionBadge" class="summary-box small" style="margin-top:12px;"></div>
        <div class="legend">
          <div class="legend-item"><span class="legend-swatch" style="background:#1f5fff;"></span>15분 내 커버 보행 링크</div>
          <div class="legend-item"><span class="legend-swatch" style="background:#2563eb;"></span>센터별 생활권 대표 링크</div>
          <div class="legend-item"><span class="legend-swatch" style="background:#09101d;"></span>공백 또는 미도달 링크</div>
          <div class="legend-item"><span class="legend-swatch" style="background:#9fc3ff;"></span>센터별 아이소크론</div>
          <div class="legend-item"><span class="legend-swatch" style="background:#e85d75;"></span>취약지점 후보</div>
        </div>
        <div class="footer-banner" id="quickPolicy"></div>
        <div class="note">단축키: <strong>Shift+A</strong> 서울시 전체 보기, <strong>Shift+L</strong> 전체 센터 생활권 링크, <strong>Shift+G</strong> 공백 강조</div>
      </div>
    </section>

    <section class="workspace-grid">
      <div class="card">
        <h2 class="section-title">분석 워크스페이스</h2>
        <div class="tab-nav">
          <button class="tab-btn active" data-panel="districtPanel" type="button">자치구 비교</button>
          <button class="tab-btn ghost" data-panel="elderlyPanel" type="button">고령인구 참고지표</button>
          <button class="tab-btn ghost" data-panel="blindPanel" type="button">취약지점</button>
          <button class="tab-btn ghost" data-panel="centerPanel" type="button">센터별 수요 참고</button>
        </div>

        <div id="districtPanel" class="panel active">
          <div class="controls">
            <input id="districtSearch" type="text" placeholder="자치구 검색">
            <button id="toggleDistrictDetailBtn" type="button" class="secondary">상세 지표 보기</button>
          </div>
          <div class="toggle-row">
            <span class="chip">기본 열: 커버리지 · 공백면적 · 평균거리 · 센터수 · 고령인구</span>
            <span class="chip">상세 열: P90 · 단절노드 · 공백고령층 참고치 · 고령비율</span>
          </div>
          <div class="ranking-grid">
            <div class="rank-card">
              <h3>커버리지 상위 5개</h3>
              <div id="topAccessList" class="rank-list"></div>
            </div>
            <div class="rank-card">
              <h3>커버리지 하위 5개</h3>
              <div id="lowAccessList" class="rank-list"></div>
            </div>
          </div>
          <div id="districtTable" class="table-wrap"></div>
          <div class="note">상세 지표를 끄면 발표용으로, 켜면 실무 검토용으로 읽기 좋게 설계했습니다.</div>
        </div>

        <div id="elderlyPanel" class="panel">
          <div class="ranking-grid">
            <div class="rank-card">
              <h3>고령인구 수요-공백 참고지수 상위 5개</h3>
              <div id="demandGapList" class="rank-list"></div>
            </div>
            <div class="rank-card">
              <h3>도보 15분 밖 고령층 참고치 상위 5개</h3>
              <div id="uncoveredElderlyList" class="rank-list"></div>
            </div>
          </div>
          <div class="rank-card" style="margin-top:14px;">
            <h3>공백 면적이 큰 자치구</h3>
            <div id="largestGapList" class="rank-list"></div>
          </div>
          <div class="ranking-grid" style="margin-top:14px;">
            <div class="rank-card">
              <h3>생활인구 기준 고령 수요압력 상위 5개</h3>
              <div id="livingPressureList" class="rank-list"></div>
            </div>
            <div class="rank-card">
              <h3>야간 고령 생활인구 상위 5개</h3>
              <div id="livingNightList" class="rank-list"></div>
            </div>
          </div>
          <div class="rank-card" style="margin-top:14px;">
            <h3>SGIS 공식 행정동 대표점 기준 취약 자치구</h3>
            <div id="sgisCentroidList" class="rank-list"></div>
          </div>
          <div class="note" id="elderlyPanelNote">이 패널은 행정동별 65세 이상 등록인구를 네트워크의 읍면동명과 연결해 집계한 참고지표입니다. 실제 생활권 내부의 미시 분포를 직접 관측한 값은 아닙니다.</div>
        </div>

        <div id="blindPanel" class="panel">
          <div class="ranking-grid">
            <div class="rank-card">
              <h3>취약 동네 묶음 상위 10개</h3>
              <div id="blindZoneList" class="rank-list"></div>
            </div>
            <div class="rank-card">
              <h3>취약 노드 상위 10개 미리보기</h3>
              <div id="blindSpotTable" class="table-wrap compact"></div>
              <button id="toggleBlindRowsBtn" type="button" class="secondary" style="margin-top:12px;">나머지 10개 더 보기</button>
            </div>
          </div>
        </div>

        <div id="centerPanel" class="panel">
          <div class="ranking-grid">
            <div class="rank-card">
              <h3>생활권 면적이 넓은 센터</h3>
              <div id="centerAreaList" class="rank-list"></div>
            </div>
            <div class="rank-card">
              <h3>수요 참고지수가 큰 센터</h3>
              <div id="centerElderlyList" class="rank-list"></div>
            </div>
          </div>
          <div class="rank-card" style="margin-top:14px;">
            <h3>도달 네트워크 길이가 긴 센터</h3>
            <div id="centerReachList" class="rank-list"></div>
          </div>
        </div>
      </div>

      <div class="card">
        <h2 class="section-title">핵심 해석</h2>
        <div id="interpretationPanel" class="small"></div>
        <div id="policyInsightPanel" class="small"></div>
        <div class="footer-banner">
          발표 화면에서는 지도와 요약 패널만으로 흐름을 잡고, 검토 단계에서는 상세표와 산출방식 설명을 열어 세부 수치를 확인하면 됩니다.
        </div>
      </div>
    </section>

    <section class="accordion-grid">
      <details>
        <summary>데이터 설명</summary>
        <div class="detail-body small" id="dataDescription"></div>
      </details>
      <details>
        <summary>분석 방법과 가정</summary>
        <div class="detail-body small" id="methodology"></div>
      </details>
    </section>
  </div>

  <script>
    const centers = {centers_json};
    const districtSummary = {district_json};
    const blindSpots = {blind_spots_json};
    const blindSpotZones = {blind_zones_json};
    const cityCoverageSample = {city_coverage_json};
    const cityGapSample = {city_gap_json};
    const topAccess = {top_access_json};
    const lowAccess = {low_access_json};
    const largestGap = {largest_gap_json};
    const vulnerableDemandGap = {vulnerable_demand_gap_json};
    const uncoveredElderlyRank = {uncovered_elderly_json};
    const sgisCentroidUncoveredRank = {sgis_centroid_uncovered_json};
    const livingPressureRank = {living_pressure_json};
    const livingNightRank = {living_night_json};
    const centerRankings = {center_rankings_json};
    const methodology = {methodology_json};
    const policyInsight = {policy_json};
    const interpretationSections = {interpretation_json};
    const dataDescription = {data_description_json};
    const elderlyOverview = {elderly_overview_json};
    const precisionSummary = {precision_json};
    const reportBrief = {report_brief_json};
    const dataQualityMatrix = {data_quality_json};

    const map = L.map('map', {{ zoomControl: true }}).setView([37.5665, 126.9780], 11);
    L.tileLayer('https://{{s}}.tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png', {{
      maxZoom: 18,
      attribution: '&copy; OpenStreetMap contributors'
    }}).addTo(map);

    const allMarkers = L.layerGroup().addTo(map);
    const allIsochronesLayer = L.layerGroup().addTo(map);
    const cityCoverageLayer = L.layerGroup().addTo(map);
    const allCenterLinksLayer = L.layerGroup().addTo(map);
    const cityGapLayer = L.layerGroup().addTo(map);
    const highlightLayer = L.layerGroup().addTo(map);
    const blindSpotLayer = L.layerGroup().addTo(map);

    const centerSelect = document.getElementById('centerSelect');
    let districtSortKey = 'coverage_ratio';
    let districtSortDirection = 'desc';
    let districtDetailVisible = false;
    let blindRowsExpanded = false;
    let allCenterLinksVisible = true;

    function km2(value) {{
      return (value / 1000000).toFixed(2);
    }}

    function numberOrDash(value, digits = 0) {{
      if (value === null || value === undefined || Number.isNaN(value)) return '-';
      return digits ? Number(value).toFixed(digits) : Math.round(value).toLocaleString();
    }}

    function setCityLayerOpacity(coveredOpacity, gapOpacity) {{
      cityCoverageLayer.eachLayer(layer => layer.setStyle({{ opacity: coveredOpacity, weight: 1.35 }}));
      cityGapLayer.eachLayer(layer => layer.setStyle({{ opacity: gapOpacity, weight: 1.35 }}));
    }}

    function setIsochroneLayerOpacity(fillOpacity, lineOpacity) {{
      allIsochronesLayer.eachLayer(layer => layer.setStyle({{
        fillOpacity,
        opacity: lineOpacity,
        weight: 1.2
      }}));
    }}

    function setAllCenterLinksOpacity(opacity, weight = 1.35) {{
      allCenterLinksLayer.eachLayer(layer => layer.setStyle({{ opacity, weight }}));
    }}

    function syncCenterLinksButton() {{
      const button = document.getElementById('showCenterLinksBtn');
      button.textContent = allCenterLinksVisible ? '전체 센터 생활권 링크 숨기기' : '전체 센터 생활권 링크 보기';
    }}

    function toggleAllCenterLinks(forceVisible = null) {{
      allCenterLinksVisible = forceVisible === null ? !allCenterLinksVisible : forceVisible;
      setAllCenterLinksOpacity(allCenterLinksVisible ? 0.26 : 0.0, allCenterLinksVisible ? 1.35 : 1.0);
      syncCenterLinksButton();
    }}

    function renderCenter(index) {{
      const center = centers[index];
      highlightLayer.clearLayers();
      setCityLayerOpacity(0.05, 0.05);
      setIsochroneLayerOpacity(0.02, 0.10);
      setAllCenterLinksOpacity(allCenterLinksVisible ? 0.08 : 0.0, 1.0);

      const polygon = L.polygon(center.isochrone_polygon, {{
        color: '#1f5fff',
        weight: 2,
        fillColor: '#9fc3ff',
        fillOpacity: 0.26
      }}).addTo(highlightLayer);

      center.sample_edge_geometries.forEach(line => {{
        L.polyline(line, {{ color: '#1f5fff', weight: 2, opacity: 0.52 }}).addTo(highlightLayer);
      }});

      map.fitBounds(polygon.getBounds(), {{ padding: [24, 24] }});
      centerSelect.value = String(index);

      const districtsText = (center.estimated_served_districts || [])
        .slice(0, 3)
        .map(item => `${{item.district}} ${{(item.node_share * 100).toFixed(1)}}%`)
        .join(' · ');

      document.getElementById('centerSummary').innerHTML = `
        <div class="summary-box">
          <div class="eyebrow">센터 선택 보기</div>
          <div class="big-number">${{center.name}}</div>
          <div class="small">${{center.district}} · ${{center.road_address}}</div>
        </div>
        <div class="table-wrap compact">
          <table>
            <tbody>
              <tr><th>15분 생활권 면적</th><td>${{km2(center.isochrone_area_m2)}}km²</td></tr>
              <tr><th>도달 노드</th><td>${{center.reachable_node_count.toLocaleString()}}개</td></tr>
              <tr><th>도달 링크</th><td>${{center.reachable_edge_count.toLocaleString()}}개</td></tr>
              <tr><th>도달 네트워크 길이</th><td>${{Math.round(center.reachable_network_length_m).toLocaleString()}}m</td></tr>
              <tr><th>최대 최단거리</th><td>${{Math.round(center.farthest_network_distance_m).toLocaleString()}}m</td></tr>
              <tr><th>스냅 오차</th><td>${{Math.round(center.snap_distance_m).toLocaleString()}}m</td></tr>
              <tr><th>수요 참고지수</th><td>${{center.elderly_service_reference_index ? center.elderly_service_reference_index.toFixed(1) : '-'}}</td></tr>
              <tr><th>주요 서비스권</th><td>${{districtsText || '-'}}</td></tr>
            </tbody>
          </table>
        </div>
        <div class="note">${{precisionSummary.population_granularity === 'dong'
          ? '수요 참고지수는 행정동별 65세 이상 인구를 네트워크의 읍면동명과 연결한 뒤, 최근접 센터 점유율로 배분한 상대 비교값입니다.'
          : '수요 참고지수는 자치구 단위 65세 이상 인구를 최근접 센터 점유율로 배분한 상대 비교값입니다.'}}<br>${{center.programs}}</div>
      `;
    }}

    function renderAllCity() {{
      highlightLayer.clearLayers();
      setCityLayerOpacity(0.22, 0.13);
      setIsochroneLayerOpacity(0.08, 0.28);
      toggleAllCenterLinks(true);
      const bounds = L.latLngBounds(centers.map(center => [center.lat, center.lon]));
      map.fitBounds(bounds, {{ padding: [32, 32] }});

      const elderlyHtml = elderlyOverview
        ? `<div class="summary-box"><div class="eyebrow">고령층 공백 참고치</div><div class="big-number">${{Math.round(elderlyOverview.estimated_uncovered_elderly).toLocaleString()}}명</div><div class="small">${{elderlyOverview.granularity === 'dong' ? '행정동 결합 기준' : '자치구 균등 분포 가정 기준'}}</div></div>`
        : '';

      document.getElementById('centerSummary').innerHTML = `
        <div class="summary-box">
          <div class="eyebrow">서울시 전체 모드</div>
          <div class="big-number">{overview['city_coverage_ratio'] * 100:.1f}%</div>
          <div class="small">추정 커버 면적 {overview['estimated_covered_area_m2'] / 1_000_000:.1f}km² · 공백 {overview['estimated_gap_area_m2'] / 1_000_000:.1f}km²</div>
        </div>
        ${{elderlyHtml}}
        <div class="note">연한 파란 면은 센터별 15분 생활권, 진한 파란 선은 센터별 대표 생활권 링크, 파란 링크는 서울시 전체 커버 구간, 검은 링크는 공백 구간입니다.</div>
      `;
    }}

    function renderGapMode() {{
      highlightLayer.clearLayers();
      setCityLayerOpacity(0.04, 0.28);
      setIsochroneLayerOpacity(0.02, 0.06);
      setAllCenterLinksOpacity(allCenterLinksVisible ? 0.10 : 0.0, 1.0);
      cityGapLayer.eachLayer(layer => layer.setStyle({{ opacity: 0.28, weight: 1.6 }}));
      const bounds = L.latLngBounds(centers.map(center => [center.lat, center.lon]));
      map.fitBounds(bounds, {{ padding: [32, 32] }});
      document.getElementById('centerSummary').innerHTML = `
        <div class="summary-box">
          <div class="eyebrow">공백 강조 모드</div>
          <div class="big-number">{overview['disconnected_nodes']:,}개</div>
          <div class="small">연결 단절 노드 포함 · 길게 남는 보행 구간 위주로 샘플링</div>
        </div>
        <div class="note">취약지점 패널에서 노드보다 먼저 동네 묶음을 보시면, 같은 문제 구간이 반복되는 곳을 더 쉽게 파악할 수 있습니다.</div>
      `;
    }}

    function compareValues(a, b, key, direction) {{
      const av = a[key] ?? -Infinity;
      const bv = b[key] ?? -Infinity;
      if (typeof av === 'string' || typeof bv === 'string') {{
        return direction === 'asc'
          ? String(av).localeCompare(String(bv), 'ko')
          : String(bv).localeCompare(String(av), 'ko');
      }}
      return direction === 'asc' ? av - bv : bv - av;
    }}

    function sortIndicator(key) {{
      if (districtSortKey !== key) return '';
      return districtSortDirection === 'asc' ? ' ▲' : ' ▼';
    }}

    function renderDistrictTable(keyword = '') {{
      const rows = districtSummary
        .filter(item => item.district.includes(keyword))
        .slice()
        .sort((a, b) => compareValues(a, b, districtSortKey, districtSortDirection))
        .map(item => `
          <tr>
            <td><strong>${{item.district}}</strong></td>
            <td>${{(item.coverage_ratio * 100).toFixed(1)}}%</td>
            <td>${{km2(item.estimated_gap_area_m2)}}km²</td>
            <td>${{Math.round(item.average_distance_m).toLocaleString()}}m</td>
            <td>${{item.center_count}}개</td>
            <td>${{item.elderly_population ? Math.round(item.elderly_population).toLocaleString() : '-'}}</td>
            <td class="detail-col ${{districtDetailVisible ? '' : 'hidden'}}">${{Math.round(item.p90_distance_m).toLocaleString()}}m</td>
            <td class="detail-col ${{districtDetailVisible ? '' : 'hidden'}}">${{item.disconnected_nodes.toLocaleString()}}</td>
            <td class="detail-col ${{districtDetailVisible ? '' : 'hidden'}}">${{item.estimated_uncovered_elderly ? Math.round(item.estimated_uncovered_elderly).toLocaleString() : '-'}}</td>
            <td class="detail-col ${{districtDetailVisible ? '' : 'hidden'}}">${{item.elderly_ratio ? (item.elderly_ratio * 100).toFixed(1) + '%' : '-'}}</td>
          </tr>
        `).join('');

      document.getElementById('districtTable').innerHTML = `
        <table>
          <thead>
            <tr>
              <th data-sort-key="district">자치구${{sortIndicator('district')}}</th>
              <th data-sort-key="coverage_ratio">커버리지${{sortIndicator('coverage_ratio')}}</th>
              <th data-sort-key="estimated_gap_area_m2">공백면적${{sortIndicator('estimated_gap_area_m2')}}</th>
              <th data-sort-key="average_distance_m">평균거리${{sortIndicator('average_distance_m')}}</th>
              <th data-sort-key="center_count">센터수${{sortIndicator('center_count')}}</th>
              <th data-sort-key="elderly_population">65세+${{sortIndicator('elderly_population')}}</th>
              <th class="detail-col ${{districtDetailVisible ? '' : 'hidden'}}" data-sort-key="p90_distance_m">P90${{sortIndicator('p90_distance_m')}}</th>
              <th class="detail-col ${{districtDetailVisible ? '' : 'hidden'}}" data-sort-key="disconnected_nodes">단절노드${{sortIndicator('disconnected_nodes')}}</th>
              <th class="detail-col ${{districtDetailVisible ? '' : 'hidden'}}" data-sort-key="estimated_uncovered_elderly">공백고령층 참고치${{sortIndicator('estimated_uncovered_elderly')}}</th>
              <th class="detail-col ${{districtDetailVisible ? '' : 'hidden'}}" data-sort-key="elderly_ratio">고령비율${{sortIndicator('elderly_ratio')}}</th>
            </tr>
          </thead>
          <tbody>${{rows}}</tbody>
        </table>
      `;

      document.querySelectorAll('#districtTable th[data-sort-key]').forEach(th => {{
        th.style.cursor = 'pointer';
        th.addEventListener('click', () => {{
          const key = th.dataset.sortKey;
          if (districtSortKey === key) {{
            districtSortDirection = districtSortDirection === 'asc' ? 'desc' : 'asc';
          }} else {{
            districtSortKey = key;
            districtSortDirection = key === 'district' ? 'asc' : 'desc';
          }}
          renderDistrictTable(document.getElementById('districtSearch').value.trim());
        }});
      }});
    }}

    function renderRankingList(targetId, items, meterField, options = {{}}) {{
      const tone = options.tone || 'high';
      const metaBuilder = options.metaBuilder || (() => '');
      const maxPercent = options.maxPercent || 100;
      document.getElementById(targetId).innerHTML = items.map((item, index) => {{
        const raw = Math.max(0, Math.min(maxPercent, meterField(item)));
        return `
          <div class="rank-row">
            <div class="rank-head">
              <strong>${{index + 1}}. ${{item.district || item.name}}</strong>
              <span>${{options.valueBuilder ? options.valueBuilder(item) : raw.toFixed(1) + '%'}}</span>
            </div>
            <div class="meter"><div class="meter-fill ${{tone}}" style="width:${{Math.max(8, raw)}}%"></div></div>
            <div class="rank-meta">${{metaBuilder(item)}}</div>
          </div>
        `;
      }}).join('');
    }}

    function renderBlindSpotTable() {{
      const visibleRows = blindRowsExpanded ? blindSpots : blindSpots.slice(0, {BLIND_SPOT_PREVIEW_COUNT});
      document.getElementById('blindSpotTable').innerHTML = `
        <table>
          <thead><tr><th>자치구</th><th>행정동</th><th>상태</th><th>최근접 센터</th><th>최단거리</th></tr></thead>
          <tbody>${{visibleRows.map(spot => `
            <tr>
              <td>${{spot.district}}</td>
              <td>${{spot.dong}}</td>
              <td>${{spot.status === 'disconnected' ? '연결 단절' : '15분 초과'}}</td>
              <td>${{spot.nearest_center}}</td>
              <td>${{spot.distance_text}}</td>
            </tr>
          `).join('')}}</tbody>
        </table>
      `;
      document.getElementById('toggleBlindRowsBtn').textContent = blindRowsExpanded ? '다시 10개만 보기' : '나머지 10개 더 보기';
    }}

    function renderBlindZoneList() {{
      document.getElementById('blindZoneList').innerHTML = blindSpotZones.map((zone, index) => `
        <div class="rank-row">
          <div class="rank-head">
            <strong>${{index + 1}}. ${{zone.district}} ${{zone.dong}}</strong>
            <span>${{zone.worst_distance_text}}</span>
          </div>
          <div class="meter"><div class="meter-fill low" style="width:${{Math.max(8, Math.min(100, zone.node_count / 3))}}%"></div></div>
          <div class="rank-meta">취약 노드 ${{zone.node_count}}개 · 연결 단절 ${{zone.disconnected_count}}개 · 대표 센터 ${{zone.representative_center}}</div>
        </div>
      `).join('');
    }}

    function wireTabs() {{
      document.querySelectorAll('.tab-btn').forEach(button => {{
        button.addEventListener('click', () => {{
          const panelId = button.dataset.panel;
          document.querySelectorAll('.tab-btn').forEach(item => {{
            item.classList.remove('active');
            if (!item.classList.contains('ghost')) item.classList.add('ghost');
          }});
          button.classList.add('active');
          button.classList.remove('ghost');
          document.querySelectorAll('.panel').forEach(panel => panel.classList.remove('active'));
          document.getElementById(panelId).classList.add('active');
        }});
      }});
    }}

    function fillStaticPanels() {{
      document.getElementById('reportBrief').innerHTML = reportBrief.map(item => `
        <div class="brief-card">
          <div class="eyebrow">${{item.title}}</div>
          <strong>${{item.headline}}</strong>
          <p>${{item.detail}}</p>
        </div>
      `).join('');

      document.getElementById('dataQualityMatrix').innerHTML = dataQualityMatrix.map(item => {{
        const tone = item.grade.startsWith('A')
          ? 'grade-chip'
          : item.grade.startsWith('B')
            ? 'grade-chip caution'
            : 'grade-chip weak';
        return `
          <div class="quality-row">
            <div class="quality-copy">
              <strong>${{item.label}}</strong>
              <span>${{item.note}}</span>
            </div>
            <div class="${{tone}}">${{item.grade}}</div>
          </div>
        `;
      }}).join('');
      renderRankingList('topAccessList', topAccess, item => item.coverage_ratio * 100, {{
        valueBuilder: item => `${{(item.coverage_ratio * 100).toFixed(1)}}%`,
        metaBuilder: item => `평균거리 ${{Math.round(item.average_distance_m).toLocaleString()}}m · 공백 ${{km2(item.estimated_gap_area_m2)}}km²`
      }});
      renderRankingList('lowAccessList', lowAccess, item => item.coverage_ratio * 100, {{
        tone: 'low',
        valueBuilder: item => `${{(item.coverage_ratio * 100).toFixed(1)}}%`,
        metaBuilder: item => `평균거리 ${{Math.round(item.average_distance_m).toLocaleString()}}m · 센터 ${{item.center_count}}개`
      }});
      renderRankingList('largestGapList', largestGap, item => item.estimated_gap_area_m2 / 500000, {{
        tone: 'low',
        valueBuilder: item => `${{km2(item.estimated_gap_area_m2)}}km²`,
        metaBuilder: item => `커버리지 ${{(item.coverage_ratio * 100).toFixed(1)}}% · 평균거리 ${{Math.round(item.average_distance_m).toLocaleString()}}m`
      }});

      if (vulnerableDemandGap.length) {{
        renderRankingList('demandGapList', vulnerableDemandGap, item => item.coverage_ratio * 100, {{
          tone: 'low',
          valueBuilder: item => `지수 ${{item.elderly_gap_reference_index.toFixed(1)}}`,
          metaBuilder: item => `수요-공백 점수 ${{Math.round(item.elderly_gap_score).toLocaleString()}} · ${{precisionSummary.population_granularity === 'dong' ? '행정동 결합 참고 분석' : '자치구 단위 참고 분석'}}`
        }});
        renderRankingList('uncoveredElderlyList', uncoveredElderlyRank, item => item.coverage_ratio * 100, {{
          tone: 'mint',
          valueBuilder: item => `${{Math.round(item.estimated_uncovered_elderly).toLocaleString()}}명`,
          metaBuilder: item => `${{precisionSummary.population_granularity === 'dong' ? '행정동 결합 참고치' : '자치구 단위 참고치'}} · 65세+ ${{Math.round(item.elderly_population).toLocaleString()}}명 · 고령비율 ${{(item.elderly_ratio * 100).toFixed(1)}}%`
        }});
      }} else {{
        document.getElementById('demandGapList').innerHTML = '<div class="small">고령인구 CSV가 없어서 수요-공백 점수는 계산하지 않았습니다.</div>';
        document.getElementById('uncoveredElderlyList').innerHTML = '<div class="small">고령인구 데이터 결합 후 활성화됩니다.</div>';
      }}
      if (livingPressureRank.length) {{
        renderRankingList('livingPressureList', livingPressureRank, item => item.living_elderly_gap_score / 500, {{
          tone: 'mint',
          valueBuilder: item => `지수 ${{(item.living_elderly_gap_score / 1000).toFixed(1)}}`,
          metaBuilder: item => `주간 고령 생활인구 평균 ${{Math.round(item.living_elderly_day_avg).toLocaleString()}}명 · 공백비율 ${{(item.gap_ratio * 100).toFixed(1)}}%`
        }});
        renderRankingList('livingNightList', livingNightRank, item => item.living_elderly_night_avg / 500, {{
          tone: 'low',
          valueBuilder: item => `${{Math.round(item.living_elderly_night_avg).toLocaleString()}}명`,
          metaBuilder: item => `최대 ${{item.living_elderly_peak_hour}}시 ${{Math.round(item.living_elderly_peak).toLocaleString()}}명 · 등록인구 대비 ${{item.living_to_registered_elderly_ratio ? (item.living_to_registered_elderly_ratio * 100).toFixed(1) : '-'}}%`
        }});
        document.getElementById('elderlyPanelNote').textContent = '이 패널은 행정동별 등록인구 기반 참고지표와, 최신 250m격자 생활인구를 자치구 단위 시간대 보조지표로 요약한 결과를 함께 보여줍니다. 생활인구는 추정치이며 아직 격자 경계 지도까지 직접 반영한 것은 아닙니다.';
      }} else {{
        document.getElementById('livingPressureList').innerHTML = '<div class="small">250m격자 생활인구 CSV가 없어서 시간대별 고령 수요압력은 계산하지 않았습니다.</div>';
        document.getElementById('livingNightList').innerHTML = '<div class="small">생활인구 파일을 넣으면 야간 체류 고령층 비교가 활성화됩니다.</div>';
      }}
      if (sgisCentroidUncoveredRank.length) {{
        renderRankingList('sgisCentroidList', sgisCentroidUncoveredRank, item => (item.sgis_centroid_uncovered_elderly || 0) / 700, {{
          tone: 'low',
          valueBuilder: item => `${{Math.round(item.sgis_centroid_uncovered_elderly || 0).toLocaleString()}}?`,
          metaBuilder: item => `??? ?? ???? ${{item.sgis_centroid_average_distance_m ? Math.round(item.sgis_centroid_average_distance_m).toLocaleString() : '-'}}m ? ?? ? ${{item.sgis_centroid_dong_count || 0}}?`
        }});
      }} else {{
        document.getElementById('sgisCentroidList').innerHTML = '<div class="small">SGIS ?? ??? ???? ??? ?? ????.</div>';
      }}

      renderRankingList('centerAreaList', centerRankings.area, item => item.isochrone_area_m2 / 120000, {{
        valueBuilder: item => `${{km2(item.isochrone_area_m2)}}km²`,
        metaBuilder: item => `${{item.district}} · 도달 링크 ${{item.reachable_edge_count.toLocaleString()}}개`
      }});
      renderRankingList('centerReachList', centerRankings.reach, item => item.reachable_network_length_m / 400, {{
        valueBuilder: item => `${{Math.round(item.reachable_network_length_m).toLocaleString()}}m`,
        metaBuilder: item => `${{item.district}} · 도달 노드 ${{item.reachable_node_count.toLocaleString()}}개`
      }});
      if (centerRankings.elderly.length) {{
        renderRankingList('centerElderlyList', centerRankings.elderly, item => item.elderly_service_reference_index * 2, {{
          tone: 'mint',
          valueBuilder: item => `지수 ${{item.elderly_service_reference_index.toFixed(1)}}`,
          metaBuilder: item => `${{item.district}} · ${{precisionSummary.population_granularity === 'dong' ? '행정동 결합 인구를 배분한 상대 비교값' : '자치구 단위 인구를 배분한 상대 비교값'}}`
        }});
      }} else {{
        document.getElementById('centerElderlyList').innerHTML = '<div class="small">고령인구 결합 후 활성화됩니다.</div>';
      }}

      renderBlindZoneList();
      renderBlindSpotTable();

      document.getElementById('policyInsightPanel').innerHTML = `
        <ul>${{policyInsight.map(item => `<li>${{item}}</li>`).join('')}}</ul>
      `;
      document.getElementById('interpretationPanel').innerHTML = interpretationSections.map(section => `
        <div class="summary-box" style="margin-bottom:12px;">
          <div class="eyebrow">${{section.title}}</div>
          <ul>${{section.items.map(item => `<li>${{item}}</li>`).join('')}}</ul>
        </div>
      `).join('');
      document.getElementById('quickPolicy').innerHTML = `
        <strong>검토 요점</strong><br>
        고령인구 규모, 커버리지 비율, 평균 도달거리, 취약 동네 반복 여부를 함께 보되, 등록인구 기준과 생활인구 기준이 엇갈리는 자치구는 운영시간과 권역 설정을 별도로 검토하는 편이 좋습니다.
      `;
      document.getElementById('precisionBadge').innerHTML = `
        <strong>${{precisionSummary.population_precision_label}}</strong><br>
        ${{precisionSummary.population_precision_note}}<br>
        ${{precisionSummary.upgrade_note}}
      `;
      if (precisionSummary.reference_period) {{
        document.getElementById('precisionBadge').innerHTML += `<br>등록인구 기준시점 ${{precisionSummary.reference_period}}`;
      }}
      if (precisionSummary.population_units) {{
        document.getElementById('precisionBadge').innerHTML += `<br>인구 반영 단위 ${{precisionSummary.population_units.toLocaleString()}}개`;
      }}
      if (precisionSummary.dong_match_stats) {{
        document.getElementById('precisionBadge').innerHTML += `<br>행정동 매칭 ${{precisionSummary.dong_match_stats.matched_dong_count}} / ${{precisionSummary.dong_match_stats.population_dong_count}}`;
      }}
      if (precisionSummary.living_population_available) {{
        document.getElementById('precisionBadge').innerHTML += '<br>250m격자 생활인구 보조지표 포함';
      }}
      if (precisionSummary.living_reference_date) {{
        document.getElementById('precisionBadge').innerHTML += `<br>생활인구 기준일 ${{precisionSummary.living_reference_date}}`;
      }}
      if (precisionSummary.sgis_credentials_available) {{
        document.getElementById('precisionBadge').innerHTML += '<br>SGIS 인증정보 준비됨';
      }}
      if (precisionSummary.sgis_boundary_linked) {{
        document.getElementById('precisionBadge').innerHTML += `<br>SGIS 공식 행정동 ${{precisionSummary.sgis_summary.official_dong_count}}개 반영`;
      }}
      if (precisionSummary.sgis_centroid_summary) {{
        document.getElementById('precisionBadge').innerHTML += `<br>공식 대표점 검증 ${{precisionSummary.sgis_centroid_summary.geocoded_dong_count}}개`;
      }}
      document.getElementById('dataDescription').innerHTML = `
        <p><strong>치매안심센터:</strong> ${{dataDescription.center_file.name}} / ${{dataDescription.center_file.rows}}행 / ${{dataDescription.center_file.encoding}}</p>
        <p>${{dataDescription.center_file.source_note}}</p>
        <p><strong>도보 네트워크:</strong> ${{dataDescription.network_file.name}} / ${{dataDescription.network_file.rows.toLocaleString()}}행 / ${{dataDescription.network_file.encoding}}</p>
        <p>${{dataDescription.network_file.source_note}}</p>
        <p><strong>등록인구:</strong> ${{dataDescription.elderly_file.name || '미결합'}}</p>
        <p>${{dataDescription.elderly_file.source_note}}</p>
        <p><strong>생활인구:</strong> ${{dataDescription.living_population_file.name || '미결합'}}</p>
        <p>${{dataDescription.living_population_file.source_note}}</p>
        <p><strong>SGIS 연계:</strong> ${{dataDescription.sgis.source_note}}</p>
        <p><strong>계산 메모:</strong> 행정동 등록인구는 65세 이상 합산값을 사용했고, 중복 동명은 구+동 조합으로 분리했습니다. 보고서의 센터별 수요값은 절대 인구 예측이 아니라 상대 비교용 참고지표입니다.</p>
        <p><strong>해석 주의:</strong> ${{dataDescription.caution_note}}</p>
        <p><strong>정밀화 방향:</strong> ${{dataDescription.upgrade_note}}</p>
      `;
      if (precisionSummary.dong_match_stats) {{
        document.getElementById('dataDescription').innerHTML += `
          <p><strong>행정동 매칭:</strong> 인구 파일 행정동 ${{precisionSummary.dong_match_stats.population_dong_count}}개 중 네트워크와 연결된 행정동 ${{precisionSummary.dong_match_stats.matched_dong_count}}개</p>
        `;
      }}
      if (precisionSummary.dong_match_stats && precisionSummary.dong_match_stats.sgis_shared_code_count) {{
        document.getElementById('dataDescription').innerHTML += `
          <p><strong>SGIS 공식 코드 기준:</strong> 등록인구 행정동 ${{precisionSummary.dong_match_stats.sgis_population_mapped_count}}개, 네트워크 행정동 ${{precisionSummary.dong_match_stats.sgis_network_mapped_count}}개, 공통 코드 ${{precisionSummary.dong_match_stats.sgis_shared_code_count}}개</p>
        `;
      }}
      if (dataDescription.sgis.error) {{
        document.getElementById('dataDescription').innerHTML += `
          <p><strong>SGIS 오류:</strong> ${{dataDescription.sgis.error}}</p>
        `;
      }}
      if (precisionSummary.sgis_centroid_summary) {{
        document.getElementById('elderlyPanelNote').textContent += ` SGIS 공식 행정동 대표점 ${{precisionSummary.sgis_centroid_summary.geocoded_dong_count}}개를 WGS84로 지오코딩해 센터 접근성을 추가 점검했습니다.`;
        document.getElementById('dataDescription').innerHTML += `
          <p><strong>공식 대표점 교차검증:</strong> 대표점 지오코딩 ${{precisionSummary.sgis_centroid_summary.geocoded_dong_count}}개, 15분 내 커버 고령층 참고비율 ${{(precisionSummary.sgis_centroid_summary.coverage_ratio * 100).toFixed(1)}}%</p>
        `;
      }}
      document.getElementById('methodology').innerHTML = `
        <ul>${{methodology.map(item => `<li>${{item}}</li>`).join('')}}</ul>
      `;
    }}

    centers.forEach((center, index) => {{
      const option = document.createElement('option');
      option.value = index;
      option.textContent = `${{center.name}} (${{center.district}})`;
      centerSelect.appendChild(option);

      const marker = L.circleMarker([center.lat, center.lon], {{
        radius: 7,
        color: '#09101d',
        weight: 1,
        fillColor: '#1f5fff',
        fillOpacity: 0.95
      }});
      marker.bindPopup(`<strong>${{center.name}}</strong><br>자치구: ${{center.district}}<br>스냅 오차: ${{Math.round(center.snap_distance_m)}}m`);
      marker.on('click', () => renderCenter(index));
      allMarkers.addLayer(marker);

      const poly = L.polygon(center.isochrone_polygon, {{
        color: '#2f6fff',
        weight: 1.2,
        fillColor: '#9fc3ff',
        fillOpacity: 0.08,
        opacity: 0.3
      }});
      poly.on('click', () => renderCenter(index));
      allIsochronesLayer.addLayer(poly);

      center.sample_edge_geometries.forEach(line => {{
        L.polyline(line, {{ color: '#2563eb', weight: 1.35, opacity: 0.26 }}).addTo(allCenterLinksLayer);
      }});
    }});

    cityCoverageSample.forEach(line => {{
      L.polyline(line, {{ color: '#1f5fff', weight: 1.3, opacity: 0.22 }}).addTo(cityCoverageLayer);
    }});
    cityGapSample.forEach(line => {{
      L.polyline(line, {{ color: '#09101d', weight: 1.3, opacity: 0.13 }}).addTo(cityGapLayer);
    }});
    blindSpots.forEach(spot => {{
      const color = spot.status === 'disconnected' ? '#d7264f' : '#e85d75';
      const marker = L.circleMarker([spot.lat, spot.lon], {{
        radius: 5,
        color,
        weight: 1,
        fillColor: color,
        fillOpacity: 0.55
      }});
      marker.bindPopup(`<strong>${{spot.district}} ${{spot.dong}}</strong><br>상태: ${{spot.status === 'disconnected' ? '연결 단절' : '15분 초과'}}<br>최근접 센터: ${{spot.nearest_center}}<br>거리: ${{spot.distance_text}}`);
      blindSpotLayer.addLayer(marker);
    }});

    centerSelect.addEventListener('change', event => renderCenter(Number(event.target.value)));
    document.getElementById('showAllBtn').addEventListener('click', renderAllCity);
    document.getElementById('showCenterLinksBtn').addEventListener('click', () => toggleAllCenterLinks());
    document.getElementById('showGapBtn').addEventListener('click', renderGapMode);
    document.getElementById('districtSearch').addEventListener('input', event => renderDistrictTable(event.target.value.trim()));
    document.getElementById('toggleDistrictDetailBtn').addEventListener('click', () => {{
      districtDetailVisible = !districtDetailVisible;
      document.getElementById('toggleDistrictDetailBtn').textContent = districtDetailVisible ? '기본 지표만 보기' : '상세 지표 보기';
      renderDistrictTable(document.getElementById('districtSearch').value.trim());
    }});
    document.getElementById('toggleBlindRowsBtn').addEventListener('click', () => {{
      blindRowsExpanded = !blindRowsExpanded;
      renderBlindSpotTable();
    }});

    document.addEventListener('keydown', event => {{
      if (!event.shiftKey) return;
      if (event.key.toLowerCase() === 'a') {{
        event.preventDefault();
        renderAllCity();
      }}
      if (event.key.toLowerCase() === 'l') {{
        event.preventDefault();
        toggleAllCenterLinks();
      }}
      if (event.key.toLowerCase() === 'g') {{
        event.preventDefault();
        renderGapMode();
      }}
    }});

    wireTabs();
    fillStaticPanels();
    renderDistrictTable();
    syncCenterLinksButton();
    renderAllCity();
  </script>
</body>
</html>
"""


def main() -> None:
    analysis = build_analysis()
    html = generate_html(analysis)
    REPORT_PATH.write_text(html, encoding="utf-8")
    print(f"생성 완료: {REPORT_PATH}")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="치매 접근성 지도 생성")
    parser.add_argument("--minutes", type=int, default=None, help="도보 기준 분 (미지정 시 파일 상수 WALKING_MINUTES 사용)")
    args = parser.parse_args()

    if args.minutes is not None:
        WALKING_MINUTES = args.minutes
        WALKING_DISTANCE_M = int(WALKING_MINUTES * WALKING_SPEED_KMH * 1000 / 60)
        REPORT_PATH = OUTPUT_DIR / f"dementia_accessibility_report_{WALKING_MINUTES}min.html"

    main()
