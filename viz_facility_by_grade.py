"""
장기요양등급별 서울시 노인시설 자치구별 분포 코로플레스 시각화
data/서울_노인시설_스크랩.csv 기반

[시각화 1] 인지지원등급 → 주야간보호 (자치구별 개수)
[시각화 2] 3~5등급      → 방문요양 + 주야간보호 (자치구별 합산 개수)
[시각화 3] 1~2등급      → 노인요양시설 + 노인요양공동생활가정 (자치구별 합산 개수)

출력:
  output/facility_grade_cognitive.png   — 인지지원등급 주야간보호
  output/facility_grade_3to5.png        — 3~5등급 방문요양+주야간보호
  output/facility_grade_1to2.png        — 1~2등급 노인요양시설+공동생활가정
"""
from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
import matplotlib
import matplotlib.colors as mcolors
import matplotlib.pyplot as plt
import pandas as pd

matplotlib.rcParams["font.family"] = "Malgun Gothic"
matplotlib.rcParams["axes.unicode_minus"] = False

BASE_DIR = Path(__file__).resolve().parent
DATA_PATH = BASE_DIR / "data" / "서울_노인시설_스크랩.csv"
SGIS_CACHE_PATH = BASE_DIR / "data" / "cache" / "sgis" / "hadmarea_11_2025_2.json"
OUTPUT_DIR = BASE_DIR / "output"

CMAP = mcolors.LinearSegmentedColormap.from_list(
    "facility_cmap", ["#fce9f3", "#e1a4c4", "#7a2d5a"]
)


# ── 데이터 로드 ──────────────────────────────────────────────


def load_district_25() -> gpd.GeoDataFrame:
    """SGIS 캐시 → 25개 자치구 GeoDataFrame (EPSG:4326)."""
    data = json.loads(SGIS_CACHE_PATH.read_text(encoding="utf-8"))
    gdf = gpd.GeoDataFrame.from_features(data["features"], crs="EPSG:5179").to_crs("EPSG:4326")

    def _gu(nm: str) -> str:
        for word in str(nm).strip().split():
            if word.endswith("구"):
                return word
        return str(nm).strip().split()[-1]

    gdf["district"] = gdf["adm_nm"].apply(_gu)
    return gdf.dissolve(by="district").reset_index()


def load_facilities() -> pd.DataFrame:
    df = pd.read_csv(DATA_PATH, encoding="utf-8-sig")

    def _gu(addr: str) -> str | None:
        if pd.isna(addr):
            return None
        for word in str(addr).replace("서울특별시", "서울").split():
            if word.endswith("구"):
                return word
        return None

    df["자치구"] = df["주소"].apply(_gu)
    return df


# ── 카운트 집계 ──────────────────────────────────────────────


def count_by_district(df: pd.DataFrame, types: list[str]) -> pd.Series:
    """지정 시설유형 필터링 후 자치구별 개수 집계."""
    filtered = df[df["시설유형"].isin(types)]
    return filtered.groupby("자치구").size().rename("count")


# ── 단일 코로플레스 그리기 ────────────────────────────────────


def plot_choropleth(
    gdf: gpd.GeoDataFrame,
    counts: pd.Series,
    title: str,
    subtitle: str,
    output_path: Path,
) -> None:
    merged = gdf.merge(
        counts.reset_index().rename(columns={"자치구": "district"}),
        on="district",
        how="left",
    )
    merged["count"] = merged["count"].fillna(0).astype(int)

    vmin = merged["count"].min()
    vmax = merged["count"].max()

    fig, ax = plt.subplots(figsize=(13, 11))
    fig.patch.set_facecolor("white")
    fig.subplots_adjust(right=0.85)

    merged.plot(
        column="count",
        ax=ax,
        cmap=CMAP,
        vmin=vmin,
        vmax=vmax,
        edgecolor="white",
        linewidth=1.2,
        missing_kwds={"color": "#dddddd"},
    )

    # 서울 외곽선
    merged.dissolve().boundary.plot(ax=ax, color="#111111", linewidth=2.0)

    # 자치구 이름 + 개수 라벨
    for _, row in merged.iterrows():
        if row.geometry is None or row.geometry.is_empty:
            continue
        pt = row.geometry.centroid
        ax.annotate(
            f"{row['district']}\n{int(row['count'])}개",
            xy=(pt.x, pt.y),
            ha="center",
            va="center",
            fontsize=7.5,
            color="#111111",
            fontweight="bold",
        )

    ax.set_title(title, fontsize=15, pad=14, fontweight="bold")
    ax.set_xlabel(subtitle, fontsize=10, labelpad=8, color="#555555")
    ax.set_axis_off()

    # 컬러바
    cbar_ax = fig.add_axes([0.87, 0.20, 0.020, 0.60])
    sm = plt.cm.ScalarMappable(
        cmap=CMAP,
        norm=mcolors.Normalize(vmin=vmin, vmax=vmax),
    )
    sm.set_array([])
    cbar = fig.colorbar(sm, cax=cbar_ax)
    cbar.set_label("시설 수 (개)", fontsize=10, labelpad=10)
    cbar.ax.tick_params(labelsize=9)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print(f"저장: {output_path}")


# ── 메인 ─────────────────────────────────────────────────────


def main() -> None:
    gdf = load_district_25()
    df = load_facilities()

    # ── 시각화 1: 인지지원등급 → 주야간보호 ──────────────────
    counts_cog = count_by_district(df, ["주야간보호"])
    plot_choropleth(
        gdf=gdf,
        counts=counts_cog,
        title="인지지원등급 이용 가능 주야간보호 시설 (자치구별)",
        subtitle="대상: 인지지원등급 | 시설유형: 주야간보호",
        output_path=OUTPUT_DIR / "facility_grade_cognitive.png",
    )

    # ── 시각화 2: 3~5등급 → 방문요양 + 주야간보호 ────────────
    counts_3to5 = count_by_district(df, ["방문요양", "주야간보호"])
    plot_choropleth(
        gdf=gdf,
        counts=counts_3to5,
        title="3~5등급 이용 가능 재가서비스 시설 (자치구별)",
        subtitle="대상: 장기요양 3~5등급 | 시설유형: 방문요양 + 주야간보호",
        output_path=OUTPUT_DIR / "facility_grade_3to5.png",
    )

    # ── 시각화 3: 1~2등급 → 노인요양시설 + 공동생활가정 ──────
    counts_1to2 = count_by_district(df, ["노인요양시설", "노인요양공동생활가정"])
    plot_choropleth(
        gdf=gdf,
        counts=counts_1to2,
        title="1~2등급 이용 가능 입소시설 (자치구별)",
        subtitle="대상: 장기요양 1~2등급 | 시설유형: 노인요양시설 + 노인요양공동생활가정",
        output_path=OUTPUT_DIR / "facility_grade_1to2.png",
    )


if __name__ == "__main__":
    main()
