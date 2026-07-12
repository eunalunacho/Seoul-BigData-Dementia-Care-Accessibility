"""
4분면 산점도 [2]  —  지리 관점 공간 커버리지 × 케어 인력

X: 거주가능면적 대비 30분 도보 커버리지 비율  (서울 평균 기준선)
   = 자치구 거주 면적 중 진단시설 30분 도보권이 차지하는 비율
   → "구 전체 거주지가 지리적으로 얼마나 커버되는가" (면적 관점)
   출처: output/dual_coverage_district_stats.csv  30분_면적커버율

Y: 추정 치매환자 만 명당 요양보호사 수 (합계)  (서울 평균 기준선)
   출처: data/2024 서울시 자치구별 장기요양기관_인력_현황.csv

출력: output/quadrant_2_coverage.png
"""
from __future__ import annotations
from pathlib import Path
import matplotlib
import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import pandas as pd

matplotlib.rcParams["font.family"] = "Malgun Gothic"
matplotlib.rcParams["axes.unicode_minus"] = False

BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / "output"

Q_BG  = {"TR": "#e8f5e9", "TL": "#fff8e1", "BL": "#fce4ec", "BR": "#e3f2fd"}
Q_DOT = {"TR": "#2e7d32", "TL": "#f9a825", "BL": "#c62828", "BR": "#1565c0"}
Q_LABEL = {"TR": "공간커버리지·인력\n공급형", "TL": "인력\n편중형",
           "BL": "공급\n부족형",            "BR": "공간커버리지\n편중형"}
REF = "#555555"


# ── 데이터 ────────────────────────────────────────────────────

def load_dementia() -> pd.Series:
    t = pd.read_html(str(BASE_DIR / "data" / "서울특별시_치매관련현황_20260423.xls"), encoding="utf-8")[0]
    rows = t.iloc[1:26]
    return pd.Series(
        [int(str(v).replace(",", "").replace("명", "")) for v in rows.iloc[:, 9]],
        index=rows.iloc[:, 2].tolist(), name="치매환자수",
    )


def load_workforce() -> pd.Series:
    df = pd.read_csv(BASE_DIR / "data" / "2024 서울시 자치구별 장기요양기관_인력_현황.csv", encoding="cp949")
    df.columns = ["시도", "자치구", "계", "재가", "시설"]
    df = df.iloc[2:].copy()
    df["계"] = pd.to_numeric(df["계"], errors="coerce")
    return df[(df["시도"] == "서울") & (df["자치구"] != "소계")].set_index("자치구")["계"]


def load_coverage() -> pd.Series:
    df = pd.read_csv(OUTPUT_DIR / "dual_coverage_district_stats.csv", encoding="utf-8-sig")
    return df.set_index("자치구")["30분_면적커버율"]


def build_df() -> pd.DataFrame:
    dem  = load_dementia()
    work = load_workforce()
    cov  = load_coverage()
    df = pd.DataFrame({"치매환자수": dem, "요양보호사계": work, "커버리지율": cov}).dropna()
    df["x"] = df["커버리지율"]
    df["y"] = (df["요양보호사계"] / (df["치매환자수"] / 10_000)).round(0)
    return df


# ── 플롯 ──────────────────────────────────────────────────────

def plot(df: pd.DataFrame) -> None:
    # X 평균: 치매환자수 가중 평균
    avg_x = (df["커버리지율"] * df["치매환자수"]).sum() / df["치매환자수"].sum()
    avg_y = df["요양보호사계"].sum() / (df["치매환자수"].sum() / 10_000)

    xpad = (df["x"].max() - df["x"].min()) * 0.20
    ypad = (df["y"].max() - df["y"].min()) * 0.20
    xlim = (df["x"].min() - xpad, df["x"].max() + xpad)
    ylim = (df["y"].min() - ypad, df["y"].max() + ypad)

    fig, ax = plt.subplots(figsize=(13, 11))
    fig.patch.set_facecolor("white")
    fig.subplots_adjust(left=0.10, right=0.96, top=0.90, bottom=0.10)

    def quad(x, y):
        return ("TR" if x >= avg_x else "TL") if y >= avg_y else ("BR" if x >= avg_x else "BL")

    # 4분면 배경
    for q, c in Q_BG.items():
        x0 = avg_x if q in ("TR", "BR") else xlim[0]
        x1 = xlim[1] if q in ("TR", "BR") else avg_x
        y0 = avg_y if q in ("TR", "TL") else ylim[0]
        y1 = ylim[1] if q in ("TR", "TL") else avg_y
        ax.fill_between([x0, x1], [y0, y0], [y1, y1], color=c, alpha=0.55, zorder=0)

    # 기준선
    ax.axvline(avg_x, color=REF, linewidth=1.5, linestyle="--", zorder=2)
    ax.axhline(avg_y, color=REF, linewidth=1.5, linestyle="--", zorder=2)

    # 점
    for idx, row in df.iterrows():
        q = quad(row["x"], row["y"])
        ax.scatter(row["x"], row["y"], color=Q_DOT[q], s=90, zorder=4,
                   edgecolors="white", linewidths=0.9)

    # 레이블
    xr = xlim[1] - xlim[0]
    yr = ylim[1] - ylim[0]
    for idx, row in df.iterrows():
        x, y = row["x"], row["y"]
        ha = "left"   if x >= avg_x else "right"
        va = "bottom" if y >= avg_y else "top"
        dx = +0.013 * xr if x >= avg_x else -0.013 * xr
        dy = +0.015 * yr if y >= avg_y else -0.015 * yr
        ax.annotate(str(idx), xy=(x, y), xytext=(x + dx, y + dy),
                    fontsize=8, color="#222222", ha=ha, va=va, zorder=5)

    # 분면 라벨
    p = dict(fontsize=9.5, fontweight="bold", alpha=0.75, zorder=3)
    px, py = 0.012 * xr, 0.022 * yr
    ax.text(xlim[0]+px, ylim[1]-py, Q_LABEL["TL"], va="top",    ha="left",  color=Q_DOT["TL"], **p)
    ax.text(xlim[1]-px, ylim[1]-py, Q_LABEL["TR"], va="top",    ha="right", color=Q_DOT["TR"], **p)
    ax.text(xlim[0]+px, ylim[0]+py, Q_LABEL["BL"], va="bottom", ha="left",  color=Q_DOT["BL"], **p)
    ax.text(xlim[1]-px, ylim[0]+py, Q_LABEL["BR"], va="bottom", ha="right", color=Q_DOT["BR"], **p)

    # 평균선 레이블
    ax.text(avg_x + 0.005*xr, ylim[1]-py*1.5,
            f"서울 평균\n{avg_x:.1%}", fontsize=8, color=REF, va="top")
    ax.text(xlim[1]-px, avg_y + 0.008*yr,
            f"서울 평균 {avg_y:,.0f}명", fontsize=8, color=REF, ha="right")

    ax.set_xlim(*xlim); ax.set_ylim(*ylim)
    ax.xaxis.set_major_formatter(mticker.PercentFormatter(xmax=1.0, decimals=0))
    ax.set_xlabel("거주가능면적 대비 30분 도보 커버리지 비율  (지리적 면적 커버)", fontsize=11, labelpad=9)
    ax.set_ylabel("추정 치매환자 만 명당 요양보호사 수 (명)", fontsize=11, labelpad=9)
    ax.set_title("자치구 치매 돌봄 인프라 4분면 [2]\n"
                 "지리 관점 공간 커버리지 × 케어 인력 배분",
                 fontsize=13, fontweight="bold", pad=12)
    ax.spines[["top", "right"]].set_visible(False)
    ax.tick_params(labelsize=9)

    handles = [mpatches.Patch(color=Q_DOT[q], label=f"{Q_LABEL[q].replace(chr(10), ' ')} (n={sum(1 for _,r in df.iterrows() if quad(r['x'],r['y'])==q)})")
               for q in ["TR","TL","BL","BR"]]
    ax.legend(handles=handles, fontsize=8.5, loc="upper left",
              bbox_to_anchor=(0.01, 0.99), framealpha=0.9)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUTPUT_DIR / "quadrant_2_coverage.png"
    fig.savefig(out, dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print(f"저장: {out}")


if __name__ == "__main__":
    plot(build_df())
