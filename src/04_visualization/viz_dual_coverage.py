"""
서울시 치매 관련 시설 도보 15분·30분 이중 커버리지 시각화

데이터 소스 (3종 합산):
  data/raw/서울시 치매안심센터(표준데이터).csv
  data/서울_의료기관_스크랩.csv          (치매협약병원·치매안심병원)
  data/국립중앙의료원_치매안심센터 분소 정보_20250807.csv  → 시도='서울특별시' 필터

출력:
  output/dual_coverage_map.png

도보 속도 4km/h 기준:
  15분 = 1,000m   색상: #6bafd6 (중간 파랑)
  30분 = 2,000m   색상: #d4e7f9 (연파랑)
"""
from __future__ import annotations

import csv
import math
from pathlib import Path
from statistics import mean

import geopandas as gpd
import matplotlib
import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
import osmnx as ox
from shapely.geometry import Polygon
from shapely.ops import unary_union

from generate_dementia_accessibility_map import (
    SGIS_BOUNDARY_YEAR,
    SGIS_CACHE_DIR,
    age_lower_bound,
    dijkstra_with_cutoff,
    district_from_address,
    fetch_sgis_hadmarea,
    nearest_node_id,
    parse_float_from_text,
    parse_int_from_text,
    radial_isochrone_polygon,
    read_centers,
    read_hospital_facilities,
    read_network,
    read_sgis_credentials,
)

matplotlib.rcParams["font.family"] = "Malgun Gothic"
matplotlib.rcParams["axes.unicode_minus"] = False

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
RAW_DIR = DATA_DIR / "raw"
OUTPUT_DIR = BASE_DIR / "output"
OSMNX_CACHE_DIR = DATA_DIR / "cache" / "osmnx"

WALKING_SPEED_KMH = 4.0
DIST_15 = int(15 * WALKING_SPEED_KMH * 1000 / 60)   # 1000m
DIST_30 = int(30 * WALKING_SPEED_KMH * 1000 / 60)   # 2000m
SECTOR_COUNT = 48
PROJ_CRS = "EPSG:5179"

COLOR_30 = "#3182bd"        # 도보 30분 — 중간 파랑
COLOR_15 = "#08519c"        # 도보 15분 — 진한 남색
COLOR_UNINHABITABLE = "#888888"  # 비거주 구역 — 연회색 (배경보다 밝음)
COLOR_BG = "#d0d0d0"        # 자치구 배경 (미커버 거주 가능 영역)

UNINHABITABLE_TAGS: dict = {
    "landuse": ["military", "park", "forest", "cemetery", "recreation_ground", "nature_reserve"],
    "leisure": "park",
    "natural": ["water", "wood"],
    "boundary": ["national_park", "protected_area"],
    "aeroway": "aerodrome",
}


# ── 데이터 읽기 ──────────────────────────────────────────────


def read_branch_facilities(path: Path) -> list[dict]:
    """
    국립중앙의료원 치매안심센터 분소 CSV 로드.
    시도='서울특별시'인 행만 반환.
    """
    facilities: list[dict] = []
    for encoding in ("utf-8-sig", "utf-8", "cp949"):
        try:
            with path.open("r", encoding=encoding, newline="") as fh:
                reader = csv.DictReader(fh)
                for row in reader:
                    if str(row.get("시도", "")).strip() != "서울특별시":
                        continue
                    lat = parse_float_from_text(row.get("위도", ""))
                    lon = parse_float_from_text(row.get("경도", ""))
                    if lat is None or lon is None:
                        continue
                    address = row.get("주소1", "") or row.get("주소2", "")
                    facilities.append(
                        {
                            "name": row.get("분소명", row.get("치매안심센터명", "")),
                            "type": "치매안심센터분소",
                            "road_address": address,
                            "parcel_address": address,
                            "lat": lat,
                            "lon": lon,
                            "district": row.get("시군구", district_from_address(address)),
                        }
                    )
            break
        except Exception:
            continue
    return facilities


def load_all_facilities() -> list[dict]:
    """3종 시설 데이터를 합산해 반환."""
    facilities: list[dict] = []

    # 1. 치매안심센터
    center_path = RAW_DIR / "서울시 치매안심센터(표준데이터).csv"
    if center_path.exists():
        facilities += read_centers(center_path)
        print(f"  치매안심센터:  {len(facilities)}개")
    else:
        print(f"  경고: {center_path.name} 없음")

    # 2. 치매협약병원·안심병원
    hospital_path = DATA_DIR / "서울_의료기관_스크랩.csv"
    before = len(facilities)
    if hospital_path.exists():
        facilities += read_hospital_facilities(hospital_path)
        print(f"  협약·안심병원: {len(facilities) - before}개")
    else:
        print(f"  경고: {hospital_path.name} 없음")

    # 3. 치매안심센터 분소 (서울특별시 필터)
    branch_path = DATA_DIR / "국립중앙의료원_치매안심센터 분소 정보_20250807.csv"
    before = len(facilities)
    if branch_path.exists():
        facilities += read_branch_facilities(branch_path)
        print(f"  치매안심센터 분소: {len(facilities) - before}개")
    else:
        print(f"  경고: {branch_path.name} 없음")

    print(f"  합계: {len(facilities)}개 시설")
    return facilities


# ── 커버리지 계산 ────────────────────────────────────────────


def compute_dual_isochrones(
    facilities: list[dict],
    network: dict,
) -> tuple[object, object]:
    """
    모든 시설에서 15분·30분 등시선 폴리곤을 각각 합산해 반환.
    Returns: (coverage_15, coverage_30) — shapely geometry
    """
    nodes = network["nodes"]
    edges = network["edges"]
    adjacency = network["adjacency"]

    polys_15: list[Polygon] = []
    polys_30: list[Polygon] = []

    for i, facility in enumerate(facilities):
        node_id, _ = nearest_node_id(nodes, facility["lat"], facility["lon"])
        facility["nearest_node_id"] = node_id

        # 30분 Dijkstra (더 큰 거리 한 번만 돌림)
        distances_30, _ = dijkstra_with_cutoff(adjacency, node_id, DIST_30)

        # 15분은 30분 결과에서 필터링 (추가 Dijkstra 불필요)
        distances_15 = {n: d for n, d in distances_30.items() if d <= DIST_15}

        for dists, polys, dist_label in (
            (distances_15, polys_15, "15"),
            (distances_30, polys_30, "30"),
        ):
            reachable = [nodes[n] for n in dists]
            if reachable:
                poly_coords = radial_isochrone_polygon(
                    facility["lat"], facility["lon"], reachable
                )
                if len(poly_coords) >= 4:
                    poly = Polygon([(pt[1], pt[0]) for pt in poly_coords])
                    if not poly.is_valid:
                        poly = poly.buffer(0)
                    if poly.is_valid:
                        polys.append(poly)

        if (i + 1) % 20 == 0:
            print(f"    {i + 1}/{len(facilities)} 완료")

    return unary_union(polys_15), unary_union(polys_30)


# ── 서울 경계·비거주 ─────────────────────────────────────────


def load_district_gdf() -> gpd.GeoDataFrame | None:
    """서울 자치구 경계 로드 (EPSG:5179 → EPSG:4326). 캐시 우선."""
    import json

    def _parse(features: list) -> gpd.GeoDataFrame:
        gdf = gpd.GeoDataFrame.from_features(features, crs="EPSG:5179")
        gdf = gdf.to_crs("EPSG:4326")

        def _gu_name(nm: str) -> str:
            # adm_nm 예: "서울특별시 종로구 사직동" → "종로구"
            # low_search=1이면 "서울특별시 종로구" → "종로구"
            for word in str(nm).strip().split():
                if word.endswith("구"):
                    return word
            return str(nm).strip().split()[-1] if nm else ""

        gdf["district"] = gdf["adm_nm"].apply(_gu_name)
        return gdf

    cache_path = SGIS_CACHE_DIR / f"hadmarea_11_{SGIS_BOUNDARY_YEAR}_2.json"
    if cache_path.exists():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if cached and cached.get("features"):
                print("  SGIS 캐시에서 자치구 경계 로드")
                return _parse(cached["features"])
        except Exception as exc:
            print(f"  캐시 파싱 실패: {exc}")

    creds = read_sgis_credentials()
    if not creds:
        print("  SGIS 인증 없음")
        return None
    try:
        data = fetch_sgis_hadmarea(creds, adm_cd="11", low_search=2)
        features = data.get("features", [])
        return _parse(features) if features else None
    except Exception as exc:
        print(f"  SGIS 경계 로드 실패: {exc}")
        return None


def fetch_uninhabitable_gdf(seoul_geom) -> gpd.GeoDataFrame | None:
    """osmnx로 비거주 지역 로드. data/cache/osmnx/uninhabitable.geojson 캐시."""
    cache_path = OSMNX_CACHE_DIR / "uninhabitable.geojson"
    if cache_path.exists():
        try:
            gdf = gpd.read_file(cache_path)
            print(f"  비거주 캐시 사용: {len(gdf)}개 폴리곤")
            return gdf
        except Exception:
            cache_path.unlink(missing_ok=True)

    print("  osmnx로 비거주 지역 조회 중...")
    try:
        raw = ox.features_from_polygon(seoul_geom, tags=UNINHABITABLE_TAGS)
    except Exception as exc:
        print(f"  osmnx 실패: {exc}")
        return None

    poly_mask = raw.geometry.type.isin(["Polygon", "MultiPolygon"])
    gdf = raw.loc[poly_mask, ["geometry"]].copy().reset_index(drop=True)

    if gdf.crs is None:
        gdf = gdf.set_crs("EPSG:4326")
    elif gdf.crs.to_epsg() != 4326:
        gdf = gdf.to_crs("EPSG:4326")

    gdf["geometry"] = gdf.geometry.apply(lambda g: g.buffer(0) if not g.is_valid else g)
    gdf = gdf[gdf.geometry.is_valid & ~gdf.geometry.is_empty].reset_index(drop=True)

    if gdf.empty:
        return None

    # 서울 경계 바깥으로 튀어나온 OSM 피처 클리핑
    seoul_boundary_gdf = gpd.GeoDataFrame(geometry=[seoul_geom], crs="EPSG:4326")
    gdf = gpd.clip(gdf, seoul_boundary_gdf).reset_index(drop=True)
    gdf = gdf[gdf.geometry.is_valid & ~gdf.geometry.is_empty].reset_index(drop=True)

    if gdf.empty:
        return None

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    gdf.to_file(cache_path, driver="GeoJSON")
    print(f"  {len(gdf)}개 비거주 폴리곤 캐시 저장 (서울 경계 클리핑 완료)")
    return gdf


# ── 커버율 계산 ──────────────────────────────────────────────


def calc_habitable_coverage_ratio(
    coverage_geom,
    seoul_geom,
    uninhabitable_union,
) -> float | None:
    """(커버리지 ∩ 거주가능) / 거주가능  비율 반환."""
    try:
        habitable = seoul_geom.difference(uninhabitable_union)
        if habitable.is_empty or habitable.area == 0:
            return None
        covered = coverage_geom.intersection(habitable)
        return covered.area / habitable.area
    except Exception as exc:
        print(f"  커버율 계산 실패: {exc}")
        return None


# ── 시각화 ───────────────────────────────────────────────────


def plot_dual_coverage(
    coverage_15,
    coverage_30,
    district_gdf: gpd.GeoDataFrame | None,
    uninhabitable_gdf: gpd.GeoDataFrame | None,
    ratio_15: float | None,
    ratio_30: float | None,
    facility_count: int,
    output_path: Path,
) -> None:
    """
    레이어 순서 (하→상):
      1. 자치구 흰 배경
      2. 30분 커버리지 (#d4e7f9, 연파랑)
      3. 15분 커버리지 (#6bafd6, 중간 파랑)
      4. 비거주 구역 (회색 채우기)
      5. 자치구 경계 (얇은 선)
      6. 서울 외곽선 (검정 두꺼운 선)
      7. 텍스트 박스
    """
    fig, ax = plt.subplots(figsize=(13, 13))
    ax.set_facecolor("white")
    fig.patch.set_facecolor("white")

    district_25 = None
    if district_gdf is not None:
        # 행정동 GDF → 25개 자치구로 dissolve
        district_25 = district_gdf.dissolve(by="district")
        # 1. 자치구 배경 (어두운 회색 — 미커버 거주 가능 영역)
        district_25.plot(ax=ax, color=COLOR_BG, edgecolor="none")

    # 2. 30분 커버리지
    cov30_gdf = gpd.GeoDataFrame(geometry=[coverage_30], crs="EPSG:4326")
    cov30_gdf.plot(ax=ax, color=COLOR_30, alpha=0.75, edgecolor="none")

    # 3. 15분 커버리지 (30분 위에 겹쳐서 더 진하게)
    cov15_gdf = gpd.GeoDataFrame(geometry=[coverage_15], crs="EPSG:4326")
    cov15_gdf.plot(ax=ax, color=COLOR_15, alpha=0.85, edgecolor="none")

    # 4. 비거주 구역 (연회색 채우기)
    if uninhabitable_gdf is not None:
        uninhabitable_gdf.plot(
            ax=ax, color=COLOR_UNINHABITABLE, alpha=0.85, edgecolor="none"
        )

    if district_25 is not None:
        # 5. 자치구 경계 (흰색 선)
        district_25.plot(
            ax=ax, facecolor="none", edgecolor="white", linewidth=1.2
        )
        # 6. 서울 외곽선 (검정 두꺼운 선)
        district_25.dissolve().boundary.plot(
            ax=ax, color="#111111", linewidth=2.5
        )

    # ── 범례 ──
    handles = [
        mpatches.Patch(facecolor=COLOR_15, alpha=0.85, label="도보 15분 커버리지"),
        mpatches.Patch(facecolor=COLOR_30, alpha=0.75, label="도보 30분 커버리지"),
        mpatches.Patch(facecolor=COLOR_BG, label="미커버 거주 가능 구역"),
        mpatches.Patch(facecolor=COLOR_UNINHABITABLE, label="비거주 구역 (공원·군사·수계)"),
    ]
    ax.legend(handles=handles, loc="lower right", fontsize=11, framealpha=0.92)

    # ── 커버율 텍스트 박스 ──
    lines = ["[ 거주가능 면적 대비 커버리지 ]"]
    if ratio_15 is not None:
        lines.append(f"도보 15분:  {ratio_15:.1%}")
    if ratio_30 is not None:
        lines.append(f"도보 30분:  {ratio_30:.1%}")
    lines.append(f"대상 시설:  {facility_count}개소")
    lines.append("(분모: 서울 면적 - 비거주 구역)")

    ax.text(
        0.02, 0.03,
        "\n".join(lines),
        transform=ax.transAxes,
        fontsize=10.5,
        verticalalignment="bottom",
        bbox=dict(
            boxstyle="round,pad=0.6",
            facecolor="white",
            edgecolor="#aaaaaa",
            alpha=0.93,
        ),
    )

    ax.set_title(
        "서울시 치매 관련 시설  도보 15분·30분 커버리지\n"
        "(치매안심센터 + 협약·안심병원 + 분소)",
        fontsize=16,
        pad=14,
    )
    ax.set_axis_off()
    plt.tight_layout()
    plt.savefig(output_path, dpi=150, bbox_inches="tight")
    print(f"  저장: {output_path}")
    plt.close(fig)


# ── 자치구별 통계 CSV ────────────────────────────────────────


def _read_dong_pop_65plus(csv_path: Path) -> dict[tuple[str, str], int]:
    """
    행정동별 65세 이상 인구 로드.
    CSV 계층(합계→자치구→행정동)을 순차 추적해 (구명, 동명) 키로 반환.
    """
    result: dict[tuple[str, str], int] = {}
    current_gu: str = ""

    for encoding in ("utf-8-sig", "utf-8", "cp949"):
        try:
            with csv_path.open("r", encoding=encoding, newline="") as fh:
                reader = csv.DictReader(fh)
                # 최신 기간 컬럼 탐색
                fieldnames = reader.fieldnames or []
                # CSV 마지막 열이 빈 문자열인 경우 제외하고 최신 기간 컬럼 선택
                period_col = next(
                    (f for f in reversed(fieldnames) if f.strip()), ""
                )

                for row in reader:
                    area = str(row.get("동별", "")).strip()
                    if not area or area == "합계":
                        continue
                    if area.endswith("구"):
                        current_gu = area
                        continue
                    # 행정동 행
                    age_label = str(row.get("연령별", "")).strip()
                    item = str(row.get("항목", "")).strip()
                    if item != "계":
                        continue
                    lb = age_lower_bound(age_label)
                    if lb is None or lb < 65:
                        continue
                    val = parse_int_from_text(row.get(period_col, ""))
                    if val and current_gu:
                        key = (current_gu, _normalize_dong(area))
                        result[key] = result.get(key, 0) + val
            break
        except Exception:
            continue

    return result


# SGIS 동명(가운뎃점 ·)과 인구CSV 동명(마침표 .) 불일치 정규화
def _normalize_dong(dong: str) -> str:
    return dong.replace("·", ".")  # · → .


# SGIS 폴리곤이 행정동 분리로 인구CSV와 이름이 다른 경우 (공간=구명, 인구=신명 리스트)
_DONG_SPLIT_MAP: dict[tuple[str, str], list[tuple[str, str]]] = {
    ("동대문구", "용신동"): [("동대문구", "신설동"), ("동대문구", "용두동")],
}


def _match_dong_key(adm_nm: str) -> tuple[str, str]:
    """'서울특별시 종로구 청운효자동' → ('종로구', '청운효자동')"""
    words = str(adm_nm).strip().split()
    gu = next((w for w in words if w.endswith("구")), "")
    dong = _normalize_dong(words[-1]) if words else ""
    return gu, dong


def export_dual_coverage_csv(
    district_gdf: gpd.GeoDataFrame,
    coverage_15,
    coverage_30,
    uninhabitable_gdf: gpd.GeoDataFrame | None,
    dong_pop: dict[tuple[str, str], int],
    output_path: Path,
) -> None:
    """
    자치구별 면적 커버율 + 65세 이상 인구 커버율을 CSV로 저장.

    면적:
      커버면적 = (coverage ∩ district) − 비거주구역  →  분자·분모 모두 거주가능 기준
    인구:
      각 행정동 면적 교차 비율 × 동별 65세+ 인구 합산 → 자치구 집계
    """
    import collections

    # 모든 geometry → EPSG:5179 (면적 계산)
    district_proj = district_gdf.to_crs(PROJ_CRS)

    cov15_gdf = gpd.GeoDataFrame(geometry=[coverage_15], crs="EPSG:4326").to_crs(PROJ_CRS)
    cov30_gdf = gpd.GeoDataFrame(geometry=[coverage_30], crs="EPSG:4326").to_crs(PROJ_CRS)
    cov15_geom = cov15_gdf.geometry.iloc[0]
    cov30_geom = cov30_gdf.geometry.iloc[0]

    uninh_proj_geom = None
    if uninhabitable_gdf is not None:
        uninh_proj = uninhabitable_gdf.to_crs(PROJ_CRS)
        uninh_proj_geom = unary_union(uninh_proj.geometry)

    # 자치구별 누산
    Acc = collections.defaultdict(lambda: {"pop65": 0, "cov15": 0.0, "cov30": 0.0})

    for _, row in district_proj.iterrows():
        gu, dong = _match_dong_key(str(row.get("adm_nm", "")))
        dong_geom = row.geometry
        if dong_geom is None or dong_geom.is_empty:
            continue
        dong_area = dong_geom.area
        if dong_area == 0:
            continue

        frac_15 = dong_geom.intersection(cov15_geom).area / dong_area
        frac_30 = dong_geom.intersection(cov30_geom).area / dong_area
        # 행정동 분리로 이름이 다른 경우 합산 처리
        lookup_keys = _DONG_SPLIT_MAP.get((gu, dong), [(gu, dong)])
        pop = sum(dong_pop.get(k, 0) for k in lookup_keys)

        acc = Acc[gu]
        acc["pop65"] += pop
        acc["cov15"] += pop * frac_15
        acc["cov30"] += pop * frac_30

    # 자치구 단위 면적 계산
    district_25_proj = district_proj.dissolve(by="district")

    rows_out: list[dict] = []
    for gu_name, geom in district_25_proj.geometry.items():
        dist_area = geom.area

        uninh_area = 0.0
        if uninh_proj_geom is not None:
            uninh_area = geom.intersection(uninh_proj_geom).area
        habitable_area = max(dist_area - uninh_area, 1.0)

        # 커버면적 = (coverage ∩ district) − 비거주
        raw_15 = geom.intersection(cov15_geom)
        raw_30 = geom.intersection(cov30_geom)
        if uninh_proj_geom is not None:
            cov15_area = raw_15.difference(uninh_proj_geom).area
            cov30_area = raw_30.difference(uninh_proj_geom).area
        else:
            cov15_area = raw_15.area
            cov30_area = raw_30.area

        acc = Acc[gu_name]
        pop65 = acc["pop65"]
        est_cov15 = round(acc["cov15"])
        est_cov30 = round(acc["cov30"])
        pop_ratio_15 = est_cov15 / pop65 if pop65 else None
        pop_ratio_30 = est_cov30 / pop65 if pop65 else None

        rows_out.append({
            "자치구": gu_name,
            "자치구면적_m2": round(dist_area),
            "비거주면적_m2": round(uninh_area),
            "거주가능면적_m2": round(habitable_area),
            "15분_커버면적_m2": round(cov15_area),
            "30분_커버면적_m2": round(cov30_area),
            "15분_면적커버율": f"{cov15_area / habitable_area:.4f}",
            "30분_면적커버율": f"{cov30_area / habitable_area:.4f}",
            "65세이상_인구수": pop65,
            "15분_추정커버인구": est_cov15,
            "30분_추정커버인구": est_cov30,
            "15분_인구커버율": f"{pop_ratio_15:.4f}" if pop_ratio_15 is not None else "",
            "30분_인구커버율": f"{pop_ratio_30:.4f}" if pop_ratio_30 is not None else "",
        })

    rows_out.sort(key=lambda r: r["자치구"])

    fieldnames = [
        "자치구", "자치구면적_m2", "비거주면적_m2", "거주가능면적_m2",
        "15분_커버면적_m2", "30분_커버면적_m2",
        "15분_면적커버율", "30분_면적커버율",
        "65세이상_인구수", "15분_추정커버인구", "30분_추정커버인구",
        "15분_인구커버율", "30분_인구커버율",
    ]
    with output_path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows_out)

    print(f"  저장: {output_path}  ({len(rows_out)}개 자치구)")


# ── 진입점 ───────────────────────────────────────────────────


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    print("[1/6] 시설 데이터 로드 중...")
    facilities = load_all_facilities()
    if not facilities:
        raise RuntimeError("시설 데이터를 하나도 읽지 못했습니다.")

    print("[2/6] 보행 네트워크 로드 중...")
    network_path = RAW_DIR / "서울시 자치구별 도보 네트워크 공간정보.csv"
    network = read_network(network_path)
    print(f"  노드 {len(network['nodes']):,}개 / 링크 {len(network['edges']):,}개")

    print("[3/6] 15분·30분 등시선 계산 중... (수 분 소요)")
    coverage_15, coverage_30 = compute_dual_isochrones(facilities, network)

    print("[4/6] 서울 경계 및 비거주 지역 로드 중...")
    district_gdf = load_district_gdf()

    ratio_15: float | None = None
    ratio_30: float | None = None
    uninhabitable_gdf: gpd.GeoDataFrame | None = None

    if district_gdf is not None:
        seoul_geom = district_gdf.dissolve().geometry.iloc[0]
        uninhabitable_gdf = fetch_uninhabitable_gdf(seoul_geom)

        if uninhabitable_gdf is not None:
            uninhabitable_union = unary_union(uninhabitable_gdf.geometry)
            ratio_15 = calc_habitable_coverage_ratio(coverage_15, seoul_geom, uninhabitable_union)
            ratio_30 = calc_habitable_coverage_ratio(coverage_30, seoul_geom, uninhabitable_union)
            if ratio_15 is not None:
                print(f"  15분 커버율 (거주가능 기준): {ratio_15:.1%}")
            if ratio_30 is not None:
                print(f"  30분 커버율 (거주가능 기준): {ratio_30:.1%}")
    else:
        print("  SGIS 없음 — 커버율 계산 생략")

    print("[5/6] 자치구별 통계 CSV 저장 중...")
    pop_csv = RAW_DIR / "서울시_행정동별_연령별_등록인구_2026_1분기.csv"
    if district_gdf is not None and pop_csv.exists():
        dong_pop = _read_dong_pop_65plus(pop_csv)
        print(f"  행정동 인구 로드: {len(dong_pop)}개 (구, 동) 키")
        export_dual_coverage_csv(
            district_gdf,
            coverage_15,
            coverage_30,
            uninhabitable_gdf,
            dong_pop,
            OUTPUT_DIR / "dual_coverage_district_stats.csv",
        )
    else:
        print("  인구 CSV 또는 자치구 경계 없음 — 통계 CSV 생략")

    print("[6/6] 지도 저장 중...")
    plot_dual_coverage(
        coverage_15,
        coverage_30,
        district_gdf,
        uninhabitable_gdf,
        ratio_15,
        ratio_30,
        len(facilities),
        OUTPUT_DIR / "dual_coverage_map.png",
    )
    print("완료.")


if __name__ == "__main__":
    main()
