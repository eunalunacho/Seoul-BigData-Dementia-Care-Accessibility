"""
서울시 치매안심센터 도보 커버리지 시각화 (osmnx 버전)

viz_coverage_map.py 의 Overpass 직접 파싱 방식을 osmnx 로 교체한 버전입니다.
osmnx는 OSM relation(관계)형 대형 시설(북한산국립공원, 용산기지 전체 등)까지
포함하므로 단순 way 파싱보다 비거주 지역을 더 정확하게 산출합니다.

실행 전 패키지 설치:
    uv sync   (pyproject.toml 에 osmnx>=1.9 이미 추가됨)

출력:
    output/coverage_map_osmnx.png          - 서울 경계 + 파란 커버리지 + 회색 빗금(비거주) + 커버율 박스
    output/uninhabitable_check.png         - 비거주 지역 확인용 (검증용)
    output/elderly_coverage_choropleth.png - 자치구별 노인인구 커버율 코로플레스

캐시:
    data/cache/osmnx/uninhabitable.geojson - 최초 실행 후 저장, 이후 재사용
"""
from __future__ import annotations

import csv as _csv
from pathlib import Path

import geopandas as gpd
import matplotlib
import matplotlib.colors as mcolors
import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
import osmnx as ox
import pandas as pd
from matplotlib.cm import ScalarMappable
from shapely.geometry import Polygon
from shapely.ops import unary_union

from generate_dementia_accessibility_map import (
    SGIS_BOUNDARY_YEAR,
    SGIS_CACHE_DIR,
    age_lower_bound,
    build_analysis,
    fetch_sgis_hadmarea,
    find_csv_files,
    normalize_dong_name,
    parse_int_from_text,
    read_sgis_credentials,
)

matplotlib.rcParams["font.family"] = "Malgun Gothic"
matplotlib.rcParams["axes.unicode_minus"] = False

BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / "output"
OSMNX_CACHE_DIR = BASE_DIR / "data" / "cache" / "osmnx"

# 면적 계산용 투영 좌표계 (Korea 2000 Unified CS, 단위: m)
PROJ_CRS = "EPSG:5179"

UNINHABITABLE_TAGS: dict = {
    "landuse": ["military", "park", "forest", "cemetery", "recreation_ground", "nature_reserve"],
    "leisure": "park",
    "natural": ["water", "wood"],
    "boundary": ["national_park", "protected_area"],
}


# ── 데이터 준비 ──────────────────────────────────────────────


def build_coverage_geometry(centers: list[dict]):
    """각 센터 등시선 폴리곤을 합쳐 단일 커버리지 도형 반환."""
    polys = []
    for center in centers:
        pts = center["isochrone_polygon"]  # [[lat, lon], ...]
        if len(pts) < 4:
            continue
        poly = Polygon([(pt[1], pt[0]) for pt in pts])
        if not poly.is_valid:
            poly = poly.buffer(0)
        if poly.is_valid:
            polys.append(poly)
    return unary_union(polys)


def load_district_gdf() -> gpd.GeoDataFrame | None:
    """서울 자치구 경계 로드. 캐시 우선, 없으면 SGIS API 호출. 실패 시 None."""

    def _parse_features(features: list) -> gpd.GeoDataFrame:
        # SGIS OpenAPI3 경계 데이터는 EPSG:5179 (Korea 2000 / Unified CS) 투영 좌표계
        gdf = gpd.GeoDataFrame.from_features(features, crs="EPSG:5179")
        gdf = gdf.to_crs("EPSG:4326")
        # "서울특별시 종로구" → "종로구"
        gdf["district"] = gdf["adm_nm"].apply(
            lambda nm: str(nm).strip().split()[-1] if nm else ""
        )
        return gdf

    # 캐시가 있으면 credentials 없이 바로 사용
    cache_path = SGIS_CACHE_DIR / f"hadmarea_11_{SGIS_BOUNDARY_YEAR}_2.json"
    if cache_path.exists():
        import json
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if cached and cached.get("features"):
                print("  SGIS 캐시에서 자치구 경계 로드")
                return _parse_features(cached["features"])
        except Exception as exc:
            print(f"  캐시 파싱 실패: {exc}")

    creds = read_sgis_credentials()
    if not creds:
        print("  SGIS 인증 없음 — 환경변수 SGIS_SERVICE_ID / SGIS_SECURITY_KEY 설정 필요")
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


def fetch_uninhabitable_gdf(seoul_geom, cache_path: Path) -> gpd.GeoDataFrame | None:
    """
    osmnx로 서울 내 공원·군사·수계 등 비거주 지역 폴리곤 GDF 반환.
    - relation형 대형 시설(북한산, 용산기지 등) 포함
    - cache_path 에 GeoJSON으로 캐시해 재사용
    """
    if cache_path.exists():
        try:
            gdf = gpd.read_file(cache_path)
            print(f"  캐시 사용: {len(gdf)}개 비거주 폴리곤 ({cache_path.name})")
            return gdf
        except Exception:
            cache_path.unlink(missing_ok=True)

    print("  osmnx로 비거주 지역 조회 중... (최초 1회, 이후 캐시)")
    try:
        raw = ox.features_from_polygon(seoul_geom, tags=UNINHABITABLE_TAGS)
    except Exception as exc:
        print(f"  osmnx 조회 실패: {exc}")
        return None

    if raw is None or raw.empty:
        print("  비거주 지역 데이터 없음")
        return None

    # 폴리곤 / 멀티폴리곤만 사용
    poly_mask = raw.geometry.type.isin(["Polygon", "MultiPolygon"])
    gdf = raw.loc[poly_mask, ["geometry"]].copy().reset_index(drop=True)

    if gdf.crs is None:
        gdf = gdf.set_crs("EPSG:4326")
    elif gdf.crs.to_epsg() != 4326:
        gdf = gdf.to_crs("EPSG:4326")

    gdf["geometry"] = gdf.geometry.apply(lambda g: g.buffer(0) if not g.is_valid else g)
    gdf = gdf[gdf.geometry.is_valid & ~gdf.geometry.is_empty].reset_index(drop=True)

    if gdf.empty:
        print("  유효한 비거주 폴리곤 없음")
        return None

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    gdf.to_file(cache_path, driver="GeoJSON")
    print(f"  {len(gdf)}개 비거주 폴리곤 캐시 저장: {cache_path.name}")
    return gdf


def compute_adjusted_coverage_ratio(
    coverage_geom,
    seoul_geom,
    uninhabitable_union,
) -> float | None:
    """비거주 지역을 제외한 거주가능 면적 대비 커버리지 비율 반환."""
    try:
        habitable = seoul_geom.difference(uninhabitable_union)
        if habitable.is_empty or habitable.area == 0:
            return None
        covered_habitable = coverage_geom.intersection(habitable)
        ratio = covered_habitable.area / habitable.area
        uninhabitable_frac = uninhabitable_union.intersection(seoul_geom).area / seoul_geom.area
        print(f"  서울 내 비거주 면적 비율: {uninhabitable_frac:.1%}")
        return ratio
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


def _draw_uninhabitable_hatch(ax, uninhabitable_gdf: gpd.GeoDataFrame) -> None:
    """비거주 지역을 회색 빗금으로 표시 (미계산 구역 표식)."""
    uninhabitable_gdf.plot(
        ax=ax,
        facecolor="none",
        edgecolor="#777777",
        linewidth=0.4,
        hatch="///",
    )


def _draw_coverage_textbox(
    ax,
    spatial_ratio: float,
    elderly_ratio: float | None,
    adjusted_ratio: float | None,
) -> None:
    """커버율 통계를 지도 좌하단 텍스트 박스로 표시."""
    lines = [
        "[ 커버리지 현황 ]",
        f"도로망 기준:        {spatial_ratio:.1%}",
    ]
    if elderly_ratio is not None:
        lines.append(f"노인인구 기준:      {elderly_ratio:.1%}")
    if adjusted_ratio is not None:
        lines.append(f"거주가능 면적 기준:  {adjusted_ratio:.1%}")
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
    uninhabitable_gdf: gpd.GeoDataFrame | None,
    spatial_ratio: float,
    elderly_ratio: float | None,
    adjusted_ratio: float | None,
    output_path: Path,
) -> None:
    """
    서울 경계(회색) + 파란 커버리지 + 회색 빗금(비거주 미계산 구역) + 커버율 박스.
    빗금 구역은 도로망이 있어도 커버리지 계산에서 제외된 영역임을 표시합니다.
    """
    fig, ax = plt.subplots(figsize=(12, 12))
    ax.set_facecolor("#f0f0f0")
    fig.patch.set_facecolor("#ffffff")

    if district_gdf is not None:
        district_gdf.plot(ax=ax, color="#d8d8d8", edgecolor="#999999", linewidth=0.6)
        district_gdf.dissolve().boundary.plot(ax=ax, color="#111111", linewidth=2.5)

    # 파란 커버리지
    coverage_gdf = gpd.GeoDataFrame(geometry=[coverage_geom], crs="EPSG:4326")
    coverage_gdf.plot(ax=ax, color="#2563eb", alpha=0.55, edgecolor="none")

    # 회색 빗금 — 비거주 미계산 구역 (커버리지 위에 덮어서 "제외됨" 표시)
    if uninhabitable_gdf is not None:
        _draw_uninhabitable_hatch(ax, uninhabitable_gdf)

    # 범례
    hatch_patch = mpatches.Patch(
        facecolor="none", edgecolor="#777777", hatch="///", label="비거주 미계산 구역 (공원·군사·수계)"
    )
    handles = [
        mpatches.Patch(facecolor="#d8d8d8", edgecolor="#999999", label="서울 자치구"),
        mpatches.Patch(facecolor="#2563eb", alpha=0.55, label="도보 15분 커버리지"),
        hatch_patch,
    ]
    ax.legend(handles=handles, loc="lower right", fontsize=11, framealpha=0.92)
    _draw_coverage_textbox(ax, spatial_ratio, elderly_ratio, adjusted_ratio)

    ax.set_title("서울시 치매안심센터  도보 15분 커버리지", fontsize=17, pad=14)
    ax.set_axis_off()
    plt.tight_layout()
    plt.savefig(output_path, dpi=150, bbox_inches="tight")
    print(f"  저장: {output_path}")
    plt.close(fig)


def plot_uninhabitable_check(
    district_gdf: gpd.GeoDataFrame,
    uninhabitable_gdf: gpd.GeoDataFrame,
    output_path: Path,
) -> None:
    """비거주 지역이 올바르게 감지됐는지 확인하는 검증용 지도."""
    fig, ax = plt.subplots(figsize=(12, 12))
    ax.set_facecolor("#f0f0f0")
    fig.patch.set_facecolor("#ffffff")

    district_gdf.plot(ax=ax, color="#e8e8e8", edgecolor="#999999", linewidth=0.6)
    district_gdf.dissolve().boundary.plot(ax=ax, color="#111111", linewidth=2.5)

    # 연초록 채우기 + 빗금 (검증용은 채우기로 보기 쉽게)
    uninhabitable_gdf.plot(ax=ax, color="#86efac", alpha=0.5, edgecolor="none")
    _draw_uninhabitable_hatch(ax, uninhabitable_gdf)

    handles = [
        mpatches.Patch(facecolor="#e8e8e8", edgecolor="#999999", label="서울 자치구"),
        mpatches.Patch(facecolor="#86efac", alpha=0.5, edgecolor="#777777", hatch="///",
                       label="비거주 지역 (공원·군사·수계)"),
    ]
    ax.legend(handles=handles, loc="lower right", fontsize=12, framealpha=0.92)
    ax.set_title(
        f"비거주 지역 확인 (osmnx, {len(uninhabitable_gdf):,}개 폴리곤)",
        fontsize=15,
        pad=14,
    )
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
        print("  노인 커버율 데이터 없음 — 코로플레스 생략")
        return

    fig, ax = plt.subplots(figsize=(12, 12))
    ax.set_facecolor("#f0f0f0")
    fig.patch.set_facecolor("#ffffff")

    cmap = plt.cm.Blues
    vmin, vmax = 0.0, 1.0

    merged_gdf[merged_gdf[col].notna()].plot(
        column=col, cmap=cmap, vmin=vmin, vmax=vmax,
        edgecolor="#555555", linewidth=0.7, ax=ax, legend=False,
    )
    missing = merged_gdf[merged_gdf[col].isna()]
    if not missing.empty:
        missing.plot(ax=ax, color="#cccccc", edgecolor="#555555", linewidth=0.7)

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
            ha="center", va="center",
            fontsize=7, color="#111111", fontweight="bold",
        )

    merged_gdf.dissolve().boundary.plot(ax=ax, color="#111111", linewidth=2.0)

    sm = ScalarMappable(cmap=cmap, norm=mcolors.Normalize(vmin=vmin, vmax=vmax))
    sm.set_array([])
    cbar = fig.colorbar(sm, ax=ax, fraction=0.03, pad=0.02)
    cbar.set_label("노인인구 커버율 (추정)", fontsize=12)
    cbar.set_ticks([0.0, 0.25, 0.5, 0.75, 1.0])
    cbar.set_ticklabels(["0%", "25%", "50%", "75%", "100%"])

    ax.set_title(
        "자치구별 65세 이상 노인인구 커버율\n(도보 15분 기준, 추정치)",
        fontsize=15, pad=14,
    )
    ax.set_axis_off()
    plt.tight_layout()
    plt.savefig(output_path, dpi=150, bbox_inches="tight")
    print(f"  저장: {output_path}")
    plt.close(fig)


# ── CSV 집계 ─────────────────────────────────────────────────


def _read_pop_60plus_by_district(population_csvs: list[Path]) -> dict[str, int]:
    """
    인구 CSV에서 자치구별 60세 이상 인구를 합산해 반환.
    행정동별 형식(["동별", "연령별", "항목", ...])만 지원.
    """
    MIN_AGE = 60
    for path in population_csvs:
        rows: list[list[str]] = []
        for encoding in ("utf-8-sig", "utf-8", "cp949"):
            try:
                with path.open("r", encoding=encoding, newline="") as fh:
                    rows = list(_csv.reader(fh))
                break
            except Exception:
                rows = []

        if len(rows) < 3 or rows[0][:3] != ["동별", "연령별", "항목"]:
            continue

        first_header = rows[0]
        latest_period = max((c for c in first_header[4:] if c), default="")
        if not latest_period:
            continue
        period_idx = first_header.index(latest_period)

        by_district: dict[str, int] = {}
        for row in rows[1:]:
            if len(row) <= period_idx:
                continue
            area = normalize_dong_name(row[0])
            # 구 단위 행만 처리 (동 행은 건너뜀)
            if not area or not area.endswith("구"):
                continue
            if str(row[2]).strip() != "계":
                continue
            lb = age_lower_bound(str(row[1]).strip())
            if lb is None or lb < MIN_AGE:
                continue
            val = parse_int_from_text(row[period_idx])
            if val is not None:
                by_district[area] = by_district.get(area, 0) + val

        if by_district:
            print(f"  60세 이상 인구 로드: {path.name} ({len(by_district)}개 자치구)")
            return by_district

    print("  60세 이상 인구 CSV를 찾지 못했습니다")
    return {}


def export_district_coverage_csv(
    district_gdf: gpd.GeoDataFrame,
    coverage_geom,
    uninhabitable_gdf: gpd.GeoDataFrame | None,
    population_60plus: dict[str, int],
    output_path: Path,
) -> None:
    """
    자치구별 면적·커버리지·인구 집계를 CSV로 저장.

    컬럼:
        자치구 / 자치구면적(m²) / 자치구면적-비거주면적(m²) / 커버리지면적(m²)
        커버리지/자치구면적 / 커버리지/(자치구-비거주)
        60세이상인구수 / 인구추정커버수
    """
    # EPSG:5179 투영으로 면적(m²) 계산
    district_proj = district_gdf.to_crs(PROJ_CRS)
    coverage_gdf_proj = gpd.GeoDataFrame(
        geometry=[coverage_geom], crs="EPSG:4326"
    ).to_crs(PROJ_CRS)
    coverage_proj = coverage_gdf_proj.geometry.iloc[0]

    uninhabitable_proj_union = None
    if uninhabitable_gdf is not None:
        uninhabitable_proj_union = unary_union(
            uninhabitable_gdf.to_crs(PROJ_CRS).geometry
        )

    rows = []
    for _, row in district_proj.iterrows():
        name = row["district"]
        dgeom = row.geometry

        district_area = dgeom.area  # m²

        # 자치구 내 비거주 면적
        uninhabitable_area = 0.0
        if uninhabitable_proj_union is not None:
            try:
                uninhabitable_area = dgeom.intersection(uninhabitable_proj_union).area
            except Exception:
                uninhabitable_area = 0.0

        habitable_area = max(district_area - uninhabitable_area, 0.0)

        # 자치구 내 커버리지 면적
        try:
            coverage_area = coverage_proj.intersection(dgeom).area
        except Exception:
            coverage_area = 0.0

        raw_ratio = coverage_area / district_area if district_area > 0 else None
        adj_ratio = coverage_area / habitable_area if habitable_area > 0 else None

        pop_60plus = population_60plus.get(name)
        estimated_covered = (
            round(pop_60plus * adj_ratio) if pop_60plus and adj_ratio is not None else None
        )

        rows.append(
            {
                "자치구": name,
                "자치구면적(m²)": round(district_area),
                "자치구면적-비거주면적(m²)": round(habitable_area),
                "커버리지면적(m²)": round(coverage_area),
                "커버리지/자치구면적": round(raw_ratio, 4) if raw_ratio is not None else None,
                "커버리지/(자치구-비거주)": round(adj_ratio, 4) if adj_ratio is not None else None,
                "60세이상인구수": pop_60plus,
                "인구추정커버수": estimated_covered,
            }
        )

    df = pd.DataFrame(rows).sort_values("자치구").reset_index(drop=True)
    df.to_csv(output_path, index=False, encoding="utf-8-sig")
    print(f"  CSV 저장: {output_path}  ({len(df)}개 자치구)")


# ── 진입점 ───────────────────────────────────────────────────


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    print("[1/6] 보행 네트워크 분석 실행 중... (수 분 소요)")
    analysis = build_analysis()
    overview = analysis["dataset_overview"]
    elderly_overview = analysis.get("elderly_overview")

    # 60세 이상 인구 CSV 로드 (자치구별)
    _, _, _, population_csvs, _ = find_csv_files()
    population_60plus = _read_pop_60plus_by_district(population_csvs)

    print("[2/6] 커버리지 폴리곤 생성 중...")
    coverage_geom = build_coverage_geometry(analysis["centers"])

    print("[3/6] 서울 자치구 경계 로드 중...")
    district_gdf = load_district_gdf()
    if district_gdf is None:
        print("  경고: SGIS 없이는 서울 경계 및 비거주 보정이 불가합니다.")

    spatial_ratio: float = overview.get("city_coverage_ratio", 0.0)
    elderly_ratio: float | None = (
        elderly_overview.get("elderly_coverage_ratio") if elderly_overview else None
    )

    adjusted_ratio: float | None = None
    uninhabitable_gdf: gpd.GeoDataFrame | None = None

    if district_gdf is not None:
        print("[4/6] 비거주 지역 조회 중 (osmnx — 공원·군사·수계·국립공원 relation 포함)...")
        seoul_geom = district_gdf.dissolve().geometry.iloc[0]
        uninhabitable_gdf = fetch_uninhabitable_gdf(
            seoul_geom, OSMNX_CACHE_DIR / "uninhabitable.geojson"
        )
        if uninhabitable_gdf is not None:
            uninhabitable_union = unary_union(uninhabitable_gdf.geometry)
            adjusted_ratio = compute_adjusted_coverage_ratio(
                coverage_geom, seoul_geom, uninhabitable_union
            )
    else:
        print("[4/6] SGIS 없음 — 비거주 지역 조정 생략")

    print("[5/6] 지도 저장 중...")
    plot_coverage_map(
        coverage_geom,
        district_gdf,
        uninhabitable_gdf,
        spatial_ratio,
        elderly_ratio,
        adjusted_ratio,
        OUTPUT_DIR / "coverage_map_osmnx.png",
    )

    if district_gdf is not None and uninhabitable_gdf is not None:
        plot_uninhabitable_check(
            district_gdf,
            uninhabitable_gdf,
            OUTPUT_DIR / "uninhabitable_check.png",
        )

    if district_gdf is not None and analysis.get("district_summary"):
        merged = merge_district_stats(district_gdf, analysis["district_summary"])
        plot_elderly_coverage_choropleth(
            merged, OUTPUT_DIR / "elderly_coverage_choropleth.png"
        )

    print("[6/6] 자치구별 CSV 내보내는 중...")
    if district_gdf is not None:
        export_district_coverage_csv(
            district_gdf,
            coverage_geom,
            uninhabitable_gdf,
            population_60plus,
            OUTPUT_DIR / "district_coverage_stats.csv",
        )
    else:
        print("  SGIS 없음 — CSV 내보내기 생략")

    print("\n── 커버리지 요약 ──────────────────────────────")
    print(f"  도로망 기준          : {spatial_ratio:.1%}")
    if elderly_ratio is not None:
        print(f"  노인인구 기준        : {elderly_ratio:.1%}")
    if adjusted_ratio is not None:
        print(f"  거주가능 면적 기준   : {adjusted_ratio:.1%}")
    print("────────────────────────────────────────────")
    print("완료.")


if __name__ == "__main__":
    main()
