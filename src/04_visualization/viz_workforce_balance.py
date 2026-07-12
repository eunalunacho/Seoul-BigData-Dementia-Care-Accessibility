"""
자치구별 장기요양 요양보호사 배분 균형 시각화 (2024)
데이터:
  - data/2024 서울시 자치구별 장기요양기관_인력_현황.csv
  - data/서울특별시_치매관련현황_20260423.xls

지표: 추정 치매환자 만 명당 요양보호사 수 (재가 / 시설)
목표: 자치구 간 배분 균형 비교 (절대적 충분함 X)

구성: 재가(좌) · 시설(우) 수평 막대 나란히
      서울 평균선 기준으로 초과 구는 진하게, 미달 구는 연하게

출력: output/workforce_balance.png
"""
from __future__ import annotations

from pathlib import Path

import matplotlib
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
import numpy as np
import pandas as pd

matplotlib.rcParams["font.family"] = "Malgun Gothic"
matplotlib.rcParams["axes.unicode_minus"] = False

BASE_DIR = Path(__file__).resolve().parent
WORKFORCE_PATH = BASE_DIR / "data" / "2024 서울시 자치구별 장기요양기관_인력_현황.csv"
DEMENTIA_PATH = BASE_DIR / "data" / "서울특별시_치매관련현황_20260423.xls"
OUTPUT_DIR = BASE_DIR / "output"

# 재가 / 시설 색상 (평균 초과 / 미달)
C_재가_HIGH = "#e1a4c4"
C_재가_LOW  = "#f5d4e8"
C_시설_HIGH = "#7a2d5a"
C_시설_LOW  = "#c490b2"
C_AVG       = "#555555"


# ── 데이터 로드 ──────────────────────────────────────────────


def load_workforce() -> pd.DataFrame:
    df = pd.read_csv(WORKFORCE_PATH, encoding="cp949")
    df.columns = ["시도", "자치구", "계", "재가", "시설"]
    # 상위 2행(서브헤더) 제거, 숫자형 변환
    df = df.iloc[2:].copy()
    df["재가"] = pd.to_numeric(df["재가"], errors="coerce")
    df["시설"] = pd.to_numeric(df["시설"], errors="coerce")
    # 서울 25개 자치구만
    return df[(df["시도"] == "서울") & (df["자치구"] != "소계")].reset_index(drop=True)


def load_dementia() -> pd.DataFrame:
    tables = pd.read_html(str(DEMENTIA_PATH), encoding="utf-8")
    t = tables[0]
    rows = t.iloc[1:26].copy()
    gu = rows.iloc[:, 2].tolist()
    patients = rows.iloc[:, 9].apply(
        lambda x: int(str(x).replace(",", "").replace("명", ""))
    ).tolist()
    return pd.DataFrame({"자치구": gu, "치매환자수": patients})


# ── 집계 ─────────────────────────────────────────────────────


def build_rate(df_w: pd.DataFrame, df_d: pd.DataFrame) -> pd.DataFrame:
    df = df_w.merge(df_d, on="자치구")
    denom = df["치매환자수"] / 10_000
    df["재가_만명당"] = (df["재가"] / denom).round(0)
    df["시설_만명당"] = (df["시설"] / denom).round(0)
    return df


# ── 시각화 ───────────────────────────────────────────────────


def plot_balance(df: pd.DataFrame) -> None:
    # 서울 전체 평균 (가중 평균)
    total_dem = df["치매환자수"].sum() / 10_000
    avg_재가 = df["재가"].sum() / total_dem
    avg_시설 = df["시설"].sum() / total_dem

    # 재가 기준 내림차순 정렬 (barh 에서 위쪽이 큰 값)
    df = df.sort_values("재가_만명당", ascending=True).reset_index(drop=True)
    y = np.arange(len(df))

    # 평균 초과 여부에 따라 색상 결정
    color_재가 = [C_재가_HIGH if v >= avg_재가 else C_재가_LOW for v in df["재가_만명당"]]
    color_시설 = [C_시설_HIGH if v >= avg_시설 else C_시설_LOW for v in df["시설_만명당"]]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(17, 12))
    fig.patch.set_facecolor("white")
    fig.subplots_adjust(wspace=0.06, left=0.09, right=0.97, top=0.90, bottom=0.06)

    BAR_H = 0.62

    # ── 재가 ──
    ax1.barh(y, df["재가_만명당"], color=color_재가, edgecolor="white",
             linewidth=0.5, height=BAR_H)
    ax1.axvline(avg_재가, color=C_AVG, linewidth=1.6, linestyle="--", zorder=5)
    ax1.text(avg_재가 + 30, len(df) - 0.2,
             f"서울 평균\n{avg_재가:,.0f}명", fontsize=8, color=C_AVG, va="top")

    ax1.set_yticks(y)
    ax1.set_yticklabels(df["자치구"], fontsize=9.5)
    ax1.set_xlabel("요양보호사 수 (만명당)", fontsize=10, labelpad=8)
    ax1.set_title("재가 요양보호사", fontsize=13, fontweight="bold", pad=10)
    ax1.spines[["top", "right"]].set_visible(False)
    ax1.tick_params(axis="x", labelsize=8.5)

    for i, (bar_v, val) in enumerate(zip(color_재가, df["재가_만명당"])):
        ax1.text(val + 60, y[i], f"{val:,.0f}", va="center", fontsize=7.5,
                 color="#333333")

    # ── 시설 ──
    ax2.barh(y, df["시설_만명당"], color=color_시설, edgecolor="white",
             linewidth=0.5, height=BAR_H)
    ax2.axvline(avg_시설, color=C_AVG, linewidth=1.6, linestyle="--", zorder=5)
    ax2.text(avg_시설 + 5, len(df) - 0.2,
             f"서울 평균\n{avg_시설:,.0f}명", fontsize=8, color=C_AVG, va="top")

    ax2.set_yticks(y)
    ax2.set_yticklabels([])
    ax2.set_xlabel("요양보호사 수 (만명당)", fontsize=10, labelpad=8)
    ax2.set_title("시설 요양보호사", fontsize=13, fontweight="bold", pad=10)
    ax2.spines[["top", "right"]].set_visible(False)
    ax2.tick_params(axis="x", labelsize=8.5)

    for i, (bar_v, val) in enumerate(zip(color_시설, df["시설_만명당"])):
        ax2.text(val + 3, y[i], f"{val:,.0f}", va="center", fontsize=7.5,
                 color="#333333")

    # ── 범례 ──
    legend_handles = [
        mpatches.Patch(color=C_재가_HIGH, label="재가 — 평균 이상"),
        mpatches.Patch(color=C_재가_LOW,  label="재가 — 평균 미만"),
        mpatches.Patch(color=C_시설_HIGH, label="시설 — 평균 이상"),
        mpatches.Patch(color=C_시설_LOW,  label="시설 — 평균 미만"),
    ]
    fig.legend(handles=legend_handles, loc="lower center", ncol=4,
               fontsize=8.5, frameon=False, bbox_to_anchor=(0.5, 0.005))

    # ── 변동계수(CV) 계산 → 균형 정도 요약 ──
    cv_재가 = df["재가_만명당"].std() / df["재가_만명당"].mean() * 100
    cv_시설 = df["시설_만명당"].std() / df["시설_만명당"].mean() * 100

    fig.suptitle(
        "자치구별 장기요양 요양보호사 배분 현황 (2024)\n"
        f"추정 치매환자 만 명당 요양보호사 수  │  "
        f"변동계수 CV:  재가 {cv_재가:.1f}%  ·  시설 {cv_시설:.1f}%",
        fontsize=13, fontweight="bold", y=0.97,
    )

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUTPUT_DIR / "workforce_balance.png"
    fig.savefig(out, dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print(f"저장: {out}")


# ── 메인 ─────────────────────────────────────────────────────


def main() -> None:
    df_w = load_workforce()
    df_d = load_dementia()
    df = build_rate(df_w, df_d)
    plot_balance(df)


if __name__ == "__main__":
    main()
