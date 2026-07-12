"""
서울시 치매 관련 시설 도보 커버리지 자치구별 코로플레스 시각화
output/dual_coverage_district_stats.csv 기반

출력:
  output/coverage_choropleth_area.png  — 면적 커버율 (15분·30분)
  output/coverage_choropleth_pop.png   — 인구 커버율 (15분·30분)
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import geopandas as gpd
import matplotlib
import matplotlib.colors as mcolors
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import pandas as pd

from generate_dementia_accessibility_map import (
    SGIS_BOUNDARY_YEAR,
    SGIS_CACHE_DIR,
)

matplotlib.rcParams["font.family"] = "Malgun Gothic"
matplotlib.rcParams["axes.unicode_minus"] = False

BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / "output"


# ── 데이터 로드 ──────────────────────────────────────────────


def load_district_25() -> gpd.GeoDataFrame:
    """SGIS 캐시 → 25개 자치구 GDF (EPSG:4326)."""
    cache_path = SGIS_CACHE_DIR / f"hadmarea_11_{SGIS_BOUNDARY_YEAR}_2.json"
    if not cache_path.exists():
        raise FileNotFoundError(f"SGIS 캐시 없음: {cache_path}")

    data = json.loads(cache_path.read_text(encoding="utf-8"))
    features = data.get("features", [])
    if not features:
        raise ValueError("SGIS 캐시에 feature 없음")

    gdf = gpd.GeoDataFrame.from_features(features, crs="EPSG:5179").to_crs("EPSG:4326")

    def _gu_name(nm: str) -> str:
        for word in str(nm).strip().split():
            if word.endswith("구"):
                return word
        return str(nm).strip().split()[-1] if nm else ""

    gdf["district"] = gdf["adm_nm"].apply(_gu_name)
    return gdf.dissolve(by="district").reset_index()


def load_stats() -> pd.DataFrame:
    """dual_coverage_district_stats.csv → DataFrame."""
    path = OUTPUT_DIR / "dual_coverage_district_stats.csv"
    if not path.exists():
        raise FileNotFoundError(f"통계 CSV 없음: {path}\nviz_dual_coverage.py를 먼저 실행하세요.")

    rows = []
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            def _f(key: str) -> float | None:
                v = row.get(key, "").strip()
                return float(v) if v else None

            rows.append({
                "자치구":        row["자치구"],
                "15분_면적커버율": _f("15분_면적커버율"),
                "30분_면적커버율": _f("30분_면적커버율"),
                "15분_인구커버율": _f("15분_인구커버율"),
                "30분_인구커버율": _f("30분_인구커버율"),
            })
    return pd.DataFrame(rows)


# ── 커스텀 컬러맵 ────────────────────────────────────────────

# #e1a4c4 중심 단계별 핑크 팔레트 (연→진)
CMAP_PINK = mcolors.LinearSegmentedColormap.from_list(
    "pink_cov", ["#fce9f3", "#e1a4c4", "#7a2d5a"]
)


# ── 시각화 ───────────────────────────────────────────────────


def _plot_pair(
    merged: gpd.GeoDataFrame,
    col_15: str,
    col_30: str,
    title_15: str,
    title_30: str,
    cmap,
    colorbar_label: str,
    output_path: Path,
) -> None:
    """15분·30분 두 지표를 나란히 그린 PNG 저장."""
    # 오른쪽 여백을 컬러바 전용으로 확보
    fig, axes = plt.subplots(1, 2, figsize=(22, 11))
    fig.patch.set_facecolor("white")
    fig.subplots_adjust(right=0.87)

    seoul_outline = merged.dissolve()

    # 두 지표 공통 색상 범위 (직접 비교 가능하도록)
    combined = pd.concat([merged[col_15], merged[col_30]]).dropna()
    vmin, vmax = combined.min(), combined.max()

    for ax, col, title in [
        (axes[0], col_15, title_15),
        (axes[1], col_30, title_30),
    ]:
        merged.plot(
            column=col,
            ax=ax,
            cmap=cmap,
            vmin=vmin,
            vmax=vmax,
            edgecolor="white",
            linewidth=1.2,
            missing_kwds={"color": "#dddddd"},
        )

        # 서울 외곽선
        seoul_outline.boundary.plot(ax=ax, color="#111111", linewidth=2.2)

        # 자치구별 이름 + 수치 라벨
        for _, row in merged.iterrows():
            if row.geometry is None or row.geometry.is_empty:
                continue
            val = row[col]
            if val is None or pd.isna(val):
                continue
            pt = row.geometry.centroid
            ax.annotate(
                f"{row['district']}\n{val:.1%}",
                xy=(pt.x, pt.y),
                ha="center", va="center",
                fontsize=7.5,
                color="#111111",
            )

        ax.set_title(title, fontsize=14, pad=12)
        ax.set_axis_off()

    # 전용 컬러바 axes — 지도와 겹치지 않도록 fig 좌표로 고정
    cbar_ax = fig.add_axes([0.89, 0.20, 0.018, 0.60])
    sm = plt.cm.ScalarMappable(
        cmap=cmap,
        norm=mcolors.Normalize(vmin=vmin, vmax=vmax),
    )
    sm.set_array([])
    cbar = fig.colorbar(sm, cax=cbar_ax)
    cbar.ax.yaxis.set_major_formatter(
        mticker.FuncFormatter(lambda x, _: f"{x:.0%}")
    )
    cbar.ax.set_ylabel(colorbar_label, fontsize=10, rotation=270, labelpad=16)

    fig.suptitle(
        "서울시 치매 관련 시설 도보 커버리지  (치매안심센터 + 협약·안심병원 + 분소)",
        fontsize=15, y=0.98,
    )
    plt.savefig(output_path, dpi=150, bbox_inches="tight")
    print(f"  저장: {output_path}")
    plt.close(fig)


# ── 진입점 ───────────────────────────────────────────────────


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    print("[1/3] 자치구 경계 로드...")
    district_25 = load_district_25()

    print("[2/3] 통계 CSV 로드...")
    stats = load_stats()
    merged = district_25.merge(stats, left_on="district", right_on="자치구", how="left")
    print(f"  매칭: {merged['자치구'].notna().sum()}개 자치구")

    print("[3/3] 코로플레스 저장...")

    _plot_pair(
        merged,
        col_15="15분_면적커버율",
        col_30="30분_면적커버율",
        title_15="도보 15분  거주가능 면적 커버율",
        title_30="도보 30분  거주가능 면적 커버율",
        cmap="Blues",
        colorbar_label="면적 커버율 (%)",
        output_path=OUTPUT_DIR / "coverage_choropleth_area.png",
    )

    _plot_pair(
        merged,
        col_15="15분_인구커버율",
        col_30="30분_인구커버율",
        title_15="도보 15분  65세 이상 인구 커버율",
        title_30="도보 30분  65세 이상 인구 커버율",
        cmap=CMAP_PINK,
        colorbar_label="인구 커버율 (%)",
        output_path=OUTPUT_DIR / "coverage_choropleth_pop.png",
    )

    print("완료.")


if __name__ == "__main__":
    main()
