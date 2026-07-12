"""
케어시설 유형별 자치구 간 분포 히트맵
X축: 시설유형  /  Y축: 자치구
셀 값: 추정 치매환자 천 명당 시설 수

데이터 소스:
  주야간보호·방문요양  : 시·군·구별_급여종류별_장기요양기관_현황 (KOSIS, 2024년)
  노인요양시설
  노인요양공동생활가정 : 서울시 사회복지시설(노인의료복지시설) 목록.csv (2026.05.09)
  요양병원             : 서울_노인시설_스크랩.csv (nid.or.kr 지도 기반, 유일 소스)

색상은 컬럼(시설유형)별로 독립 정규화 (0→1) 적용

출력:
  output/facility_heatmap.png
"""
from __future__ import annotations

from pathlib import Path

import matplotlib
import matplotlib.colors as mcolors
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

matplotlib.rcParams["font.family"] = "Malgun Gothic"
matplotlib.rcParams["axes.unicode_minus"] = False

BASE_DIR     = Path(__file__).resolve().parent
KOSIS_PATH   = BASE_DIR / "data" / "시·군·구별_급여종류별_장기요양기관_현황_20260509050933.csv"
의료_PATH    = BASE_DIR / "data" / "서울시 사회복지시설(노인의료복지시설) 목록.csv"
스크랩_PATH  = BASE_DIR / "data" / "서울_노인시설_스크랩.csv"
DEMENTIA_PATH = BASE_DIR / "data" / "서울특별시_치매관련현황_20260423.xls"
OUTPUT_DIR   = BASE_DIR / "output"

FACILITY_ORDER = ["주야간보호", "방문요양", "노인요양시설", "노인요양공동생활가정", "요양병원"]

CMAP = mcolors.LinearSegmentedColormap.from_list(
    "heatmap_pink", ["#fce9f3", "#e1a4c4", "#7a2d5a"]
)


# ── 데이터 로드 (자치구별 피벗 형태로 반환) ─────────────────


def load_재가_kosis() -> pd.DataFrame:
    """주야간보호·방문요양 자치구별 기관 수 (KOSIS 2024).

    KOSIS 컬럼 구조 (header=None 기준):
      col[0]=시도, col[1]=시군구
      col[2]=재가 방문요양 기관수, col[5]=재가 주야간보호 기관수
    """
    df = pd.read_csv(KOSIS_PATH, encoding="cp949", header=None)
    seoul = df.iloc[3:][df.iloc[3:][0] == "서울"].copy()
    seoul = seoul[seoul[1].astype(str).str.endswith("구")].copy()

    for c in [2, 5]:
        seoul[c] = pd.to_numeric(seoul[c], errors="coerce").fillna(0).astype(int)

    pivot = pd.DataFrame({
        "방문요양":  seoul.set_index(1)[2],
        "주야간보호": seoul.set_index(1)[5],
    })
    pivot.index.name = "자치구"
    return pivot


def load_의료() -> pd.DataFrame:
    """노인요양시설·노인요양공동생활가정 자치구별 기관 수 (2026.05.09)."""
    df = pd.read_csv(의료_PATH, encoding="cp949")
    type_col = df.columns[2]   # 시설명칭(시설분류)
    gu_col   = df.columns[6]   # 관할구명

    df["시설유형"] = df[type_col].str.split(") ", regex=False).str[-1]
    df["자치구"]  = df[gu_col].astype(str).str.strip()
    df = df[df["자치구"].str.endswith("구")]

    pivot = (
        df.groupby(["자치구", "시설유형"])
        .size()
        .unstack(fill_value=0)
        .reindex(columns=["노인요양시설", "노인요양공동생활가정"], fill_value=0)
    )
    return pivot


def load_요양병원() -> pd.DataFrame:
    """요양병원 자치구별 기관 수 (스크랩, 유일 소스)."""
    df = pd.read_csv(스크랩_PATH, encoding="utf-8")
    df = df[df["시설유형"] == "요양병원"].copy()

    def _gu(addr: str) -> str | None:
        if pd.isna(addr):
            return None
        for w in str(addr).replace("서울특별시", "서울").split():
            if w.endswith("구"):
                return w
        return None

    df["자치구"] = df["주소"].apply(_gu)
    df = df[df["자치구"].notna()]

    pivot = df.groupby("자치구").size().rename("요양병원").to_frame()
    return pivot


def load_dementia() -> pd.Series:
    tables = pd.read_html(str(DEMENTIA_PATH), encoding="utf-8")
    t = tables[0]
    rows = t.iloc[1:26].copy()
    return pd.Series(
        [int(str(v).replace(",", "").replace("명", "")) for v in rows.iloc[:, 9]],
        index=rows.iloc[:, 2].tolist(),
        name="치매환자수",
    )


# ── 집계 ─────────────────────────────────────────────────────


def build_rate_table(dem: pd.Series):
    """소스별 피벗을 합쳐 자치구 × 시설유형 천명당 테이블 반환."""
    pivot_재가  = load_재가_kosis()
    pivot_의료  = load_의료()
    pivot_병원  = load_요양병원()

    # 자치구 기준으로 합치기
    pivot = (
        pivot_재가
        .join(pivot_의료,  how="outer")
        .join(pivot_병원,  how="outer")
        .fillna(0)
        .astype(int)
        .reindex(columns=FACILITY_ORDER, fill_value=0)
    )

    common = pivot.index.intersection(dem.index)
    pivot  = pivot.loc[common]
    dem_   = dem.loc[common]

    rate  = pivot.div(dem_ / 1_000, axis=0).round(2)
    order = dem_.sort_values(ascending=False).index
    return rate.loc[order], dem_.loc[order]


# ── 시각화 ───────────────────────────────────────────────────


def plot_heatmap(rate: pd.DataFrame, dem: pd.Series) -> None:
    n_gu, n_type = rate.shape

    norm_arr = np.zeros_like(rate.values, dtype=float)
    for j in range(n_type):
        col_vals = rate.iloc[:, j].values.astype(float)
        lo, hi = col_vals.min(), col_vals.max()
        norm_arr[:, j] = (col_vals - lo) / (hi - lo) if hi > lo else 0.5

    fig, ax = plt.subplots(figsize=(13, 14))
    fig.patch.set_facecolor("white")
    fig.subplots_adjust(left=0.13, right=0.92, top=0.91, bottom=0.10)

    im = ax.imshow(norm_arr, cmap=CMAP, aspect="auto", vmin=0, vmax=1)

    for j in range(n_type - 1):
        ax.axvline(j + 0.5, color="white", linewidth=2.0)
    for i in range(n_gu - 1):
        ax.axhline(i + 0.5, color="white", linewidth=0.8)

    for i in range(n_gu):
        for j in range(n_type):
            val = rate.iloc[i, j]
            bg  = norm_arr[i, j]
            ax.text(
                j, i, f"{val:.2f}",
                ha="center", va="center",
                fontsize=8.5,
                color="white" if bg > 0.55 else "#222222",
                fontweight="bold" if bg > 0.75 else "normal",
            )

    ax.set_xticks(range(n_type))
    ax.set_xticklabels(rate.columns, fontsize=10.5, rotation=10, ha="right")
    ax.set_yticks(range(n_gu))
    ax.set_yticklabels(
        [f"{gu}  ({dem[gu]:,}명)" for gu in rate.index],
        fontsize=9.5,
    )

    ax.xaxis.set_ticks_position("bottom")
    ax.tick_params(axis="x", length=0, pad=6)
    ax.tick_params(axis="y", length=0, pad=4)
    ax.set_xlim(-0.5, n_type - 0.5)
    ax.set_ylim(n_gu - 0.5, -0.5)

    ax.set_title("자치구별 케어시설 유형 분포", fontsize=15, fontweight="bold", pad=14)

    cbar = fig.colorbar(im, ax=ax, fraction=0.025, pad=0.02, shrink=0.55)
    cbar.set_label("유형 내 상대 농도 (낮음 → 높음)", fontsize=9, labelpad=8)
    cbar.set_ticks([0, 0.5, 1])
    cbar.set_ticklabels(["최저", "중간", "최고"], fontsize=8)

    fig.text(
        0.5, 0.01,
        "색상: 해당 시설유형 내 자치구 간 상대적 농도",
        ha="center", fontsize=9, color="#555555",
    )

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUTPUT_DIR / "facility_heatmap.png"
    fig.savefig(out, dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print(f"저장: {out}")


# ── 메인 ─────────────────────────────────────────────────────


def main() -> None:
    dem = load_dementia()
    rate, dem_common = build_rate_table(dem)

    print("=== 소스별 서울 합계 ===")
    totals = rate.mul(dem_common / 1_000, axis=0).sum().round(0).astype(int)
    for col in FACILITY_ORDER:
        print(f"  {col}: {totals[col]}개")

    plot_heatmap(rate, dem_common)


if __name__ == "__main__":
    main()
