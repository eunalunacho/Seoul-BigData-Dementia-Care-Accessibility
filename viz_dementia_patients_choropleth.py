"""
서울시 자치구별 추정 치매환자수 코로플레스 시각화
data/서울특별시_치매관련현황_20260423.xls 기반 (65세 이상 추정 환자수)

출력:
  output/dementia_patients_choropleth.png
"""
from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import matplotlib
import matplotlib.colors as mcolors
import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.colors import Normalize

matplotlib.rcParams["font.family"] = "Malgun Gothic"
matplotlib.rcParams["axes.unicode_minus"] = False

GEOJSON_URL = (
    "https://raw.githubusercontent.com/southkorea/seoul-maps"
    "/master/juso/2015/json/seoul_municipalities_geo.json"
)


def load_data() -> pd.DataFrame:
    tables = pd.read_html(
        "data/서울특별시_치매관련현황_20260423.xls", encoding="utf-8"
    )
    t = tables[0]
    rows = t.iloc[1:26].copy()
    gu = rows.iloc[:, 2].tolist()
    patients = rows.iloc[:, 9].apply(
        lambda x: int(str(x).replace(",", "").replace("명", ""))
    ).tolist()
    return pd.DataFrame({"자치구": gu, "추정환자수": patients})


def main() -> None:
    df = load_data()

    gdf = gpd.read_file(GEOJSON_URL)
    gdf = gdf.rename(columns={"SIG_KOR_NM": "name"})
    gdf["name"] = gdf["name"].str.strip()
    gdf = gdf.merge(df, left_on="name", right_on="자치구", how="left")

    print(f"merge 후 NaN: {gdf['추정환자수'].isna().sum()}개")
    print(f"추정환자수 범위: {gdf['추정환자수'].min():,.0f} ~ {gdf['추정환자수'].max():,.0f}명")

    fig, ax = plt.subplots(figsize=(11, 10))
    ax.set_facecolor("white")
    fig.patch.set_facecolor("white")

    cmap = mcolors.LinearSegmentedColormap.from_list(
        "purple_mono", ["#f5f3f7", "#d8d2dc", "#4e4557"]
    )
    vmin, vmax = gdf["추정환자수"].min(), gdf["추정환자수"].max()

    gdf.plot(
        column="추정환자수",
        ax=ax,
        cmap=cmap,
        vmin=vmin,
        vmax=vmax,
        edgecolor="white",
        linewidth=1.0,
        missing_kwds={"color": "#dddddd"},
        legend=False,
    )

    for _, row in gdf.iterrows():
        if row.geometry is None:
            continue
        cx, cy = row.geometry.centroid.x, row.geometry.centroid.y
        val = row["추정환자수"]
        if pd.notna(val):
            label = row["name"] + "\n" + f"{int(val):,}명"
            ax.text(
                cx, cy, label,
                ha="center", va="center", fontsize=6.5,
                color="#1a1020", fontweight="bold", linespacing=1.5,
            )

    sm = plt.cm.ScalarMappable(cmap=cmap, norm=Normalize(vmin=vmin, vmax=vmax))
    sm.set_array([])
    cbar = fig.colorbar(sm, ax=ax, fraction=0.025, pad=0.02, aspect=30)
    cbar.set_label("65세 이상 추정 치매환자수 (명)", fontsize=10, labelpad=8)
    cbar.ax.tick_params(labelsize=9)
    cbar.ax.yaxis.set_major_formatter(
        plt.FuncFormatter(lambda x, _: f"{int(x):,}")
    )

    ax.set_title(
        "서울시 자치구별 추정 치매환자수 — 65세 이상 기준 (2025)",
        fontsize=15, fontweight="bold", pad=16,
    )
    ax.axis("off")
    plt.tight_layout()
    Path("output").mkdir(exist_ok=True)
    plt.savefig("output/dementia_patients_choropleth.png", dpi=150, bbox_inches="tight")
    plt.show()


if __name__ == "__main__":
    main()
