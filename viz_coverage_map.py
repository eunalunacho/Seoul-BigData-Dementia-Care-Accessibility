"""
서울시 치매안심센터 도보 커버리지 시각화

출력:
  output/coverage_map.png               - 서울 경계 + 파란색 커버리지 + 커버율 텍스트 박스
  output/elderly_coverage_choropleth.png - 자치구별 노인인구 커버율 코로플레스 (SGIS 필요)

비거주 지역(공원·군사·수계) 제외 커버율은 OSM Overpass API를 사용하며,
첫 실행 시 data/cache/overpass/uninhabitable.json 에 캐시합니다.
관계(relation)형 대형 공원/군사시설(북한산, 용산기지 등)은 way 파싱 방식의
한계로 일부 누락될 수 있습니다 - 더 정확한 분석은 osmnx 라이브러리를 권장합니다.
"""
from __future__ import annotations

import json
import urllib.parse
import urllib.request
from pathlib import Path

import geopandas as gpd
import matplotlib
import matplotlib.colors as mcolors
import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.cm import ScalarMappable
from shapely.geometry import Polygon
from shapely.ops import unary_union

from generate_dementia_accessibility_map import (
    SGIS_BOUNDARY_YEAR,
    SGIS_CACHE_DIR,
    build_analysis,
    fetch_sgis_hadmarea,
    read_sgis_credentials,
)

matplotlib.rcParams["font.family"] = "Malgun Gothic"
matplotlib.rcParams["axes.unicode_minus"] = False

BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / "output"
CACHE_DIR = BASE_DIR / "data" / "cache"

OVERPASS_URL = "https://overpass-api.de/api/interpreter"
# 서울 bounding box (south, west, north, east)
SEOUL_BBOX = (37.42, 126.76, 37.70, 127.19)


# ── 캐시 유틸 ────────────────────────────────────────────────


def _load_json(path: Path):
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


# ── 데이터 준비 ──────────────────────────────────────────────


def build_coverage_geometry(centers: list[dict]):
    """각 센터 등시선 폴리곤을 합쳐 단일 커버리지 도형 반환."""
    polys = []
    for center in centers:
        pts = center["isochrone_polygon"]  # [[lat, lon], ...]
        if len(pts) < 4:
            continue
        # shapely Polygon은 (lon, lat) 순서
        poly = Polygon([(pt[1], pt[0]) for pt in pts])
        if not poly.is_valid:
            poly = poly.buffer(0)
        if poly.is_valid:
            polys.append(poly)
    return unary_union(polys)


def load_district_gdf() -> gpd.GeoDataFrame | None:
    """서울 자치구 경계(WGS84) 로드. 캐시 우선, 없으면 SGIS API 호출. 실패 시 None."""
    def _parse_features(features: list) -> gpd.GeoDataFrame:
        # SGIS OpenAPI3 경계 데이터는 EPSG:5179 (Korea 2000 / Unified CS) 투영 좌표계
        gdf = gpd.GeoDataFrame.from_features(features, crs="EPSG:5179")
        gdf = gdf.to_crs("EPSG:4326")
        # "서울특별시 종로구" → "종로구"
        gdf["district"] = gdf["adm_nm"].apply(
            lambda nm: str(nm).strip().split()[-1] if nm else ""
        )
        return gdf

    # 캐시가 있으면 credentials 없이도 바로 사용
    cache_path = SGIS_CACHE_DIR / f"hadmarea_11_{SGIS_BOUNDARY_YEAR}_2.json"
    cached = _load_json(cache_path)
    if cached and cached.get("features"):
        try:
            print("  SGIS 캐시에서 자치구 경계 로드")
            return _parse_features(cached["features"])
        except Exception as exc:
            print(f"  캐시 파싱 실패: {exc}")

    creds = read_sgis_credentials()
    if not creds:
        print("  SGIS 인증 없음 - 환경변수 SGIS_SERVICE_ID / SGIS_SECURITY_KEY 설정 시 경계 표시 가능")
        return None
    try:
        data = fetch_sgis_hadmarea(creds, adm_cd="11", low_search=2)
        features = data.get("features", [])
        if not features:
            print("  SGIS 응답에 features 없음")
            return None
        return _parse_features(features)
    except Exception as exc:
        print(f"  SGIS 경계 로드 실패: {exc}")
        return None


def fetch_uninhabitable_polys() -> list[Polygon]:
    """
    OSM Overpass API로 서울 내 공원·군사시설·수계 등 비거주 지역 폴리곤 반환.
    결과는 data/cache/overpass/uninhabitable.json에 캐시.
    (way 요소만 파싱 - 대형 relation 누락 가능)
    """
    cache_path = CACHE_DIR / "overpass" / "uninhabitable.json"
    cached = _load_json(cache_path)
    if cached is not None:
        polys = [Polygon(c) for c in cached if len(c) >= 3]
        print(f"  캐시 사용: {len(polys)}개 비거주 폴리곤")
        return polys

    s, w, n, e = SEOUL_BBOX
    bbox_str = f"{s},{w},{n},{e}"
    query = (
        f"[out:json][timeout:120];"
        f"("
        f'way["landuse"~"^(military|park|forest|cemetery|recreation_ground)$"]({bbox_str});'
        f'way["leisure"="park"]({bbox_str});'
        f'way["natural"~"^(water|wood)$"]({bbox_str});'
        f");"
        f"out geom;"
    )
    print("  Overpass API 조회 중... (최초 1회, 이후 캐시 사용)")
    req_data = urllib.parse.urlencode({"data": query}).encode("utf-8")
    req = urllib.request.Request(
        OVERPASS_URL,
        data=req_data,
        headers={
            "User-Agent": "Seoul-Dementia-Coverage-Map/1.0",
            "Accept": "*/*",
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    with urllib.request.urlopen(req, timeout=150) as resp:
        result = json.loads(resp.read().decode("utf-8"))

    polys: list[Polygon] = []
    coords_list: list[list] = []
    for elem in result.get("elements", []):
        geom = elem.get("geometry", [])
        if len(geom) < 3:
            continue
        coords = [(pt["lon"], pt["lat"]) for pt in geom]
        try:
            poly = Polygon(coords)
            if not poly.is_valid:
                poly = poly.buffer(0)
            if poly.is_valid and poly.area > 0:
                polys.append(poly)
                coords_list.append(coords)
        except Exception:
            continue

    _save_json(cache_path, coords_list)
    print(f"  Overpass 완료: {len(polys)}개 폴리곤 캐시 저장")
    return polys


def compute_adjusted_coverage_ratio(
    coverage_geom,
    seoul_geom,
    uninhabitable_union,
) -> float | None:
    """
    비거주 지역을 제외한 거주가능 면적 대비 커버리지 비율 반환.
    geometry 모두 WGS84 (비율 계산이므로 단위 변환 불필요).
    """
    try:
        habitable = seoul_geom.difference(uninhabitable_union)
        if habitable.is_empty or habitable.area == 0:
            return None
        covered_habitable = coverage_geom.intersection(habitable)
        return covered_habitable.area / habitable.area
    except Exception as exc:
        print(f"  조정 커버리지 계산 실패: {exc}")
        return None


def merge_district_stats(
    district_gdf: gpd.GeoDataFrame,
    district_summary: list[dict],
) -> gpd.GeoDataFrame:
    """자치구 경계 GDF에 분석 결과 병합."""
    rows = []
    for d in district_summary:
        ep = d.get("elderly_population")
        ce = d.get("estimated_covered_elderly")
        rows.append(
            {
                "district": d["district"],
                "coverage_ratio": d.get("coverage_ratio"),
                "elderly_population": ep,
                "estimated_covered_elderly": ce,
                "elderly_coverage_ratio": (ce / ep) if ep and ce is not None else None,
            }
        )
    return district_gdf.merge(pd.DataFrame(rows), on="district", how="left")


# ── 시각화 ───────────────────────────────────────────────────


def _draw_coverage_textbox(
    ax,
    spatial_ratio: float,
    elderly_ratio: float | None,
    adjusted_ratio: float | None,
) -> None:
    """커버율 통계를 지도 좌하단 텍스트 박스로 표시."""
    lines = [
        "[ 커버리지 현황 ]",
        f"도로망 기준:       {spatial_ratio:.1%}",
    ]
    if elderly_ratio is not None:
        lines.append(f"노인인구 기준:     {elderly_ratio:.1%}")
    if adjusted_ratio is not None:
        lines.append(f"거주가능 면적 기준: {adjusted_ratio:.1%}")
    ax.text(
        0.02,
        0.03,
        "\n".join(lines),
        transform=ax.transAxes,
        fontsize=10.5,
        verticalalignment="bottom",
        bbox=dict(
            boxstyle="round,pad=0.6",
            facecolor="white",
            edgecolor="#aaaaaa",
            alpha=0.92,
        ),
    )


def plot_coverage_map(
    coverage_geom,
    district_gdf: gpd.GeoDataFrame | None,
    spatial_ratio: float,
    elderly_ratio: float | None,
    adjusted_ratio: float | None,
    output_path: Path,
) -> None:
    """
    서울 자치구 경계(회색) + 서울 외곽선(검정 두꺼운 선) + 도보 커버리지(파란색)
    + 좌하단 커버율 텍스트 박스.
    """
    fig, ax = plt.subplots(figsize=(12, 12))
    ax.set_facecolor("#f0f0f0")
    fig.patch.set_facecolor("#ffffff")

    if district_gdf is not None:
        # 자치구 내부 채우기 (연회색)
        district_gdf.plot(ax=ax, color="#d8d8d8", edgecolor="#999999", linewidth=0.6)
        # 서울 외곽선 - dissolve로 전체를 하나로 합친 뒤 boundary만 그림
        seoul_boundary = district_gdf.dissolve()
        seoul_boundary.boundary.plot(ax=ax, color="#111111", linewidth=2.5)

    # 도보 커버리지 (파란색 반투명)
    coverage_gdf = gpd.GeoDataFrame(geometry=[coverage_geom], crs="EPSG:4326")
    coverage_gdf.plot(ax=ax, color="#2563eb", alpha=0.55, edgecolor="none")

    # 범례
    handles = [
        mpatches.Patch(facecolor="#d8d8d8", edgecolor="#999999", label="서울 자치구"),
        mpatches.Patch(facecolor="#2563eb", alpha=0.55, label="도보 15분 커버리지"),
    ]
    ax.legend(handles=handles, loc="lower right", fontsize=12, framealpha=0.92)

    # 커버율 텍스트 박스
    _draw_coverage_textbox(ax, spatial_ratio, elderly_ratio, adjusted_ratio)

    ax.set_title("서울시 치매안심센터  도보 15분 커버리지", fontsize=17, pad=14)
    ax.set_axis_off()
    plt.tight_layout()
    plt.savefig(output_path, dpi=150, bbox_inches="tight")
    print(f"  저장: {output_path}")
    plt.close(fig)


def plot_elderly_coverage_choropleth(
    merged_gdf: gpd.GeoDataFrame,
    output_path: Path,
) -> None:
    """자치구별 65세 이상 노인인구 커버율 코로플레스 지도."""
    col = "elderly_coverage_ratio"
    if not merged_gdf[col].notna().any():
        print("  노인 커버율 데이터 없음 - 코로플레스 생략")
        return

    fig, ax = plt.subplots(figsize=(12, 12))
    ax.set_facecolor("#f0f0f0")
    fig.patch.set_facecolor("#ffffff")

    cmap = plt.cm.Blues
    vmin, vmax = 0.0, 1.0

    valid = merged_gdf[merged_gdf[col].notna()]
    missing = merged_gdf[merged_gdf[col].isna()]

    valid.plot(
        column=col,
        cmap=cmap,
        vmin=vmin,
        vmax=vmax,
        edgecolor="#555555",
        linewidth=0.7,
        ax=ax,
        legend=False,
    )
    if not missing.empty:
        missing.plot(ax=ax, color="#cccccc", edgecolor="#555555", linewidth=0.7)

    # 구 이름 + 커버율 레이블
    for _, row in merged_gdf.iterrows():
        centroid = row.geometry.centroid
        val = row[col]
        label = (
            f"{row['district']}\n{val * 100:.0f}%"
            if pd.notna(val)
            else row["district"]
        )
        ax.annotate(
            label,
            xy=(centroid.x, centroid.y),
            ha="center",
            va="center",
            fontsize=7,
            color="#111111",
            fontweight="bold",
        )

    # 서울 외곽선
    merged_gdf.dissolve().boundary.plot(ax=ax, color="#111111", linewidth=2.0)

    # 컬러바
    sm = ScalarMappable(cmap=cmap, norm=mcolors.Normalize(vmin=vmin, vmax=vmax))
    sm.set_array([])
    cbar = fig.colorbar(sm, ax=ax, fraction=0.03, pad=0.02)
    cbar.set_label("노인인구 커버율 (추정)", fontsize=12)
    cbar.set_ticks([0.0, 0.25, 0.5, 0.75, 1.0])
    cbar.set_ticklabels(["0%", "25%", "50%", "75%", "100%"])

    ax.set_title(
        "자치구별 65세 이상 노인인구 커버율\n(도보 15분 기준, 추정치)",
        fontsize=15,
        pad=14,
    )
    ax.set_axis_off()
    plt.tight_layout()
    plt.savefig(output_path, dpi=150, bbox_inches="tight")
    print(f"  저장: {output_path}")
    plt.close(fig)


# ── 진입점 ───────────────────────────────────────────────────


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    print("[1/5] 보행 네트워크 분석 실행 중... (수 분 소요)")
    analysis = build_analysis()
    overview = analysis["dataset_overview"]
    elderly_overview = analysis.get("elderly_overview")

    print("[2/5] 커버리지 폴리곤 생성 중...")
    coverage_geom = build_coverage_geometry(analysis["centers"])

    print("[3/5] 서울 자치구 경계 로드 중...")
    district_gdf = load_district_gdf()

    # 커버율 수집
    spatial_ratio: float = overview.get("city_coverage_ratio", 0.0)
    elderly_ratio: float | None = (
        elderly_overview.get("elderly_coverage_ratio") if elderly_overview else None
    )

    # 비거주 지역 제외 커버율
    adjusted_ratio: float | None = None
    if district_gdf is not None:
        print("[4/5] 비거주 지역 제외 커버율 계산 중 (공원·군사·수계)...")
        try:
            uninhabitable_polys = fetch_uninhabitable_polys()
            if uninhabitable_polys:
                uninhabitable_union = unary_union(uninhabitable_polys)
                seoul_geom = district_gdf.dissolve().geometry.iloc[0]
                adjusted_ratio = compute_adjusted_coverage_ratio(
                    coverage_geom, seoul_geom, uninhabitable_union
                )
        except Exception as exc:
            print(f"  비거주 지역 조회 실패 (생략): {exc}")
    else:
        print("[4/5] SGIS 없음 - 비거주 지역 조정 계산 생략")

    print("[5/5] 지도 저장 중...")
    plot_coverage_map(
        coverage_geom,
        district_gdf,
        spatial_ratio,
        elderly_ratio,
        adjusted_ratio,
        OUTPUT_DIR / "coverage_map.png",
    )

    if district_gdf is not None and analysis.get("district_summary"):
        merged = merge_district_stats(district_gdf, analysis["district_summary"])
        plot_elderly_coverage_choropleth(
            merged, OUTPUT_DIR / "elderly_coverage_choropleth.png"
        )

    # 최종 요약 출력
    print("\n── 커버리지 요약 ──────────────────────────")
    print(f"  도로망 기준       : {spatial_ratio:.1%}")
    if elderly_ratio is not None:
        print(f"  노인인구 기준     : {elderly_ratio:.1%}")
    if adjusted_ratio is not None:
        print(f"  거주가능 면적 기준: {adjusted_ratio:.1%}")
    print("──────────────────────────────────────────")
    print("완료.")


if __name__ == "__main__":
    main()
