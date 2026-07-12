"""
서울시 자치구 4분면 산점도 (2개)

[산점도 1]
  X: 추정 치매환자 만명당 진단시설 수  (서울 평균 기준선)
  Y: 추정 치매환자 만명당 요양보호사 수 (합계)  (서울 평균 기준선)

[산점도 2]
  X: 자치구 거주가능면적 대비 진단시설 30분 도보 커버리지 비율  (서울 평균 기준선)
  Y: 추정 치매환자 만명당 요양보호사 수 (합계)  (서울 평균 기준선)

진단시설 = 치매안심센터 + 치매협약·안심병원 + 치매안심센터 분소 (서울)
커버리지 데이터 출처: output/dual_coverage_district_stats.csv (viz_dual_coverage.py 결과)

출력: output/quadrant_scatter.png
"""
from __future__ import annotations

from pathlib import Path

import matplotlib
import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

matplotlib.rcParams["font.family"] = "Malgun Gothic"
matplotlib.rcParams["axes.unicode_minus"] = False

BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / "output"

# ── 색상 ─────────────────────────────────────────────────────
# 4분면 배경 (매우 옅게)
Q_BG = {
    "TL": "#fff8e1",   # X 미달, Y 초과  → 인력 편중형
    "TR": "#e8f5e9",   # X 초과, Y 초과  → 공급 충분형
    "BL": "#fce4ec",   # X 미달, Y 미달  → 공급 부족형
    "BR": "#e3f2fd",   # X 초과, Y 미달  → 시설 편중형
}
# 분면별 점 색상
Q_DOT = {
    "TL": "#f9a825",
    "TR": "#2e7d32",
    "BL": "#c62828",
    "BR": "#1565c0",
}
REF_COLOR = "#555555"


# ── 데이터 로드 ───────────────────────────────────────────────


def _gu_from_addr(addr: str) -> str | None:
    for word in str(addr).replace("서울특별시", "서울").split():
        if word.endswith("구"):
            return word
    return None


def load_diagnostic_facilities() -> pd.Series:
    """자치구별 진단시설 합계 (안심센터 + 협약병원 + 분소)."""
    counts: dict[str, int] = {}

    # 1. 치매안심센터
    df1 = pd.read_csv(
        BASE_DIR / "data" / "raw" / "서울시 치매안심센터(표준데이터).csv",
        encoding="cp949",
    )
    for addr in df1["소재지도로명주소"]:
        gu = _gu_from_addr(addr)
        if gu:
            counts[gu] = counts.get(gu, 0) + 1

    # 2. 치매협약·안심병원
    df2 = pd.read_csv(
        BASE_DIR / "data" / "서울_의료기관_스크랩.csv",
        encoding="utf-8-sig",
    )
    for addr in df2["주소"]:
        gu = _gu_from_addr(addr)
        if gu:
            counts[gu] = counts.get(gu, 0) + 1

    # 3. 치매안심센터 분소 (서울만)
    df3 = pd.read_csv(
        BASE_DIR / "data" / "국립중앙의료원_치매안심센터 분소 정보_20250807.csv",
        encoding="utf-8-sig",
    )
    for gu in df3.loc[df3["시도"] == "서울특별시", "시군구"]:
        counts[str(gu)] = counts.get(str(gu), 0) + 1

    return pd.Series(counts, name="진단시설수")


def load_dementia() -> pd.Series:
    """자치구별 65세이상 추정 치매환자 수."""
    tables = pd.read_html(
        str(BASE_DIR / "data" / "서울특별시_치매관련현황_20260423.xls"),
        encoding="utf-8",
    )
    t = tables[0]
    rows = t.iloc[1:26]
    return pd.Series(
        [int(str(v).replace(",", "").replace("명", "")) for v in rows.iloc[:, 9]],
        index=rows.iloc[:, 2].tolist(),
        name="치매환자수",
    )


def load_workforce() -> pd.Series:
    """자치구별 요양보호사 합계."""
    df = pd.read_csv(
        BASE_DIR / "data" / "2024 서울시 자치구별 장기요양기관_인력_현황.csv",
        encoding="cp949",
    )
    df.columns = ["시도", "자치구", "계", "재가", "시설"]
    df = df.iloc[2:].copy()
    df["계"] = pd.to_numeric(df["계"], errors="coerce")
    seoul = df[(df["시도"] == "서울") & (df["자치구"] != "소계")]
    return seoul.set_index("자치구")["계"].rename("요양보호사계")


def load_coverage() -> pd.Series:
    """자치구별 거주가능면적 대비 30분 커버리지 비율."""
    df = pd.read_csv(OUTPUT_DIR / "dual_coverage_district_stats.csv", encoding="utf-8-sig")
    return df.set_index("자치구")["30분_면적커버율"].rename("커버리지율")


# ── 조립 ─────────────────────────────────────────────────────


def build_df() -> pd.DataFrame:
    fac    = load_diagnostic_facilities()
    dem    = load_dementia()
    work   = load_workforce()
    cov    = load_coverage()

    df = pd.DataFrame({"치매환자수": dem, "진단시설수": fac, "요양보호사계": work, "커버리지율": cov})
    df = df.dropna()

    denom = df["치매환자수"] / 10_000
    df["진단시설_만명당"]  = (df["진단시설수"]  / denom).round(2)
    df["요양보호사_만명당"] = (df["요양보호사계"] / denom).round(0)
    return df


# ── 4분면 산점도 공통 함수 ────────────────────────────────────


def _quadrant(x: float, y: float, avg_x: float, avg_y: float) -> str:
    if   x >= avg_x and y >= avg_y: return "TR"
    elif x <  avg_x and y >= avg_y: return "TL"
    elif x <  avg_x and y <  avg_y: return "BL"
    else:                            return "BR"


Q_LABEL = {
    "TR": "시설·인력\n공급형",
    "TL": "인력\n편중형",
    "BL": "공급\n부족형",
    "BR": "시설\n편중형",
}


def _draw_quadrant(
    ax: plt.Axes,
    df: pd.DataFrame,
    xcol: str,
    ycol: str,
    avg_x: float,
    avg_y: float,
    xlabel: str,
    title: str,
    xfmt: str = ".1f",  # "%" or ".1f"
) -> None:
    xlim = ax.get_xlim()
    ylim = ax.get_ylim()

    # 4분면 배경
    for quad, color in Q_BG.items():
        if quad == "TL":
            rect = mpatches.FancyArrowPatch  # placeholder
            x0, x1 = xlim[0], avg_x
            y0, y1 = avg_y, ylim[1]
        elif quad == "TR":
            x0, x1 = avg_x, xlim[1]
            y0, y1 = avg_y, ylim[1]
        elif quad == "BL":
            x0, x1 = xlim[0], avg_x
            y0, y1 = ylim[0], avg_y
        else:  # BR
            x0, x1 = avg_x, xlim[1]
            y0, y1 = ylim[0], avg_y
        ax.fill_between([x0, x1], [y0, y0], [y1, y1], color=color, alpha=0.55, zorder=0)

    # 기준선
    ax.axvline(avg_x, color=REF_COLOR, linewidth=1.4, linestyle="--", zorder=2)
    ax.axhline(avg_y, color=REF_COLOR, linewidth=1.4, linestyle="--", zorder=2)

    # 산점도
    for _, row in df.iterrows():
        x, y = row[xcol], row[ycol]
        q = _quadrant(x, y, avg_x, avg_y)
        ax.scatter(x, y, color=Q_DOT[q], s=80, zorder=4, edgecolors="white", linewidths=0.8)

    # 자치구 레이블 (겹침 최소화: 축 범위 기반 오프셋)
    x_range = xlim[1] - xlim[0]
    y_range = ylim[1] - ylim[0]
    for _, row in df.iterrows():
        x, y = row[xcol], row[ycol]
        dx = 0.012 * x_range if x >= avg_x else -0.012 * x_range
        dy = 0.018 * y_range if y >= avg_y else -0.022 * y_range
        ha = "left" if x >= avg_x else "right"
        ax.annotate(
            row.name,
            xy=(x, y),
            xytext=(x + dx, y + dy),
            fontsize=7.2,
            color="#222222",
            ha=ha,
            va="center",
            zorder=5,
        )

    # 4분면 구석 레이블
    pad_x = 0.01 * x_range
    pad_y = 0.02 * y_range
    corner_style = dict(fontsize=8, alpha=0.7, fontweight="bold", zorder=3)
    ax.text(xlim[0] + pad_x, ylim[1] - pad_y, Q_LABEL["TL"], va="top", ha="left",
            color=Q_DOT["TL"], **corner_style)
    ax.text(xlim[1] - pad_x, ylim[1] - pad_y, Q_LABEL["TR"], va="top", ha="right",
            color=Q_DOT["TR"], **corner_style)
    ax.text(xlim[0] + pad_x, ylim[0] + pad_y, Q_LABEL["BL"], va="bottom", ha="left",
            color=Q_DOT["BL"], **corner_style)
    ax.text(xlim[1] - pad_x, ylim[0] + pad_y, Q_LABEL["BR"], va="bottom", ha="right",
            color=Q_DOT["BR"], **corner_style)

    # 평균선 레이블
    ax.text(avg_x + 0.005 * x_range, ylim[1] - pad_y * 2,
            f"평균 {avg_x:{xfmt}}", fontsize=7.5, color=REF_COLOR, va="top")
    ax.text(xlim[1] - pad_x, avg_y + 0.01 * y_range,
            f"평균 {avg_y:,.0f}명", fontsize=7.5, color=REF_COLOR, ha="right")

    ax.set_xlabel(xlabel, fontsize=10, labelpad=8)
    ax.set_title(title, fontsize=12, fontweight="bold", pad=11)
    ax.spines[["top", "right"]].set_visible(False)
    ax.tick_params(labelsize=8.5)


# ── 메인 시각화 ──────────────────────────────────────────────


def plot_quadrants(df: pd.DataFrame) -> None:
    # 서울 가중 평균
    total_dem = df["치매환자수"].sum() / 10_000
    avg_fac  = df["진단시설수"].sum()  / total_dem
    avg_work = df["요양보호사계"].sum() / total_dem
    avg_cov  = (df["커버리지율"] * df["치매환자수"]).sum() / df["치매환자수"].sum()

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(20, 11))
    fig.patch.set_facecolor("white")
    fig.subplots_adjust(wspace=0.22, left=0.06, right=0.97, top=0.90, bottom=0.08)

    # 두 축의 Y 범위를 동일하게 맞추기
    y_all = df["요양보호사_만명당"]
    y_pad = (y_all.max() - y_all.min()) * 0.18
    ylim = (y_all.min() - y_pad, y_all.max() + y_pad)

    # ── 산점도 1: 만명당 진단시설 수 ──────────────────────────
    x1 = df["진단시설_만명당"]
    x1_pad = (x1.max() - x1.min()) * 0.18
    ax1.set_xlim(x1.min() - x1_pad, x1.max() + x1_pad)
    ax1.set_ylim(*ylim)
    _draw_quadrant(
        ax1, df,
        xcol="진단시설_만명당",
        ycol="요양보호사_만명당",
        avg_x=avg_fac,
        avg_y=avg_work,
        xlabel="추정 치매환자 만 명당 진단시설 수 (개)",
        title="[1] 진단시설 수 × 요양보호사 수",
        xfmt=".2f",
    )
    ax1.set_ylabel("추정 치매환자 만 명당 요양보호사 수 (명)", fontsize=10, labelpad=8)

    # ── 산점도 2: 거주면적 커버리지율 ─────────────────────────
    x2 = df["커버리지율"]
    x2_pad = (x2.max() - x2.min()) * 0.18
    ax2.set_xlim(x2.min() - x2_pad, x2.max() + x2_pad)
    ax2.set_ylim(*ylim)
    _draw_quadrant(
        ax2, df,
        xcol="커버리지율",
        ycol="요양보호사_만명당",
        avg_x=avg_cov,
        avg_y=avg_work,
        xlabel="거주가능면적 대비 30분 도보 커버리지 비율",
        title="[2] 면적 커버리지율 × 요양보호사 수",
        xfmt=".2f",
    )
    # x축 퍼센트 형식
    ax2.xaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(xmax=1.0, decimals=0))

    # 범례
    handles = [
        mpatches.Patch(color=Q_DOT["TR"], label="시설·인력 공급형 (둘 다 평균 이상)"),
        mpatches.Patch(color=Q_DOT["TL"], label="인력 편중형 (인력↑, 시설·커버리지↓)"),
        mpatches.Patch(color=Q_DOT["BL"], label="공급 부족형 (둘 다 평균 미만)"),
        mpatches.Patch(color=Q_DOT["BR"], label="시설 편중형 (시설·커버리지↑, 인력↓)"),
    ]
    fig.legend(handles=handles, loc="lower center", ncol=4,
               fontsize=8.5, frameon=False, bbox_to_anchor=(0.5, 0.005))

    fig.suptitle(
        "서울시 자치구 치매 돌봄 인프라 4분면 분석 (2024·2025)\n"
        "추정 치매환자 만 명당 기준 · Y축 동일 스케일",
        fontsize=13, fontweight="bold", y=0.97,
    )

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUTPUT_DIR / "quadrant_scatter.png"
    fig.savefig(out, dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print(f"저장: {out}")


# ── 메인 ─────────────────────────────────────────────────────


def main() -> None:
    import matplotlib.ticker
    globals()["matplotlib"] = matplotlib  # ticker 접근용
    df = build_df()
    print("=== 데이터 요약 ===")
    print(df[["진단시설_만명당", "요양보호사_만명당", "커버리지율"]].describe().round(2).to_string())
    plot_quadrants(df)


if __name__ == "__main__":
    main()
