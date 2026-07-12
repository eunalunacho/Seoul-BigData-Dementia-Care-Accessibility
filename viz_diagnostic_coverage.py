"""
자치구별 치매 진단시설 커버리지 시각화 (추정 치매환자 기준)
seoul_dementia_viz.ipynb의 두 시각화를 추정 치매환자수 기준으로 재계산

[시각화 1] 자치구별 치매 진단시설 수 및 커버리지 바 차트
  Y축: 추정 치매환자 만명당 진단시설 수
  기존: 65세이상 노인인구 기준 → 변경: 추정 치매환자수 기준

[시각화 2] 자치구별 추정 치매환자수 vs 진단시설 커버리지 버블 차트
  X축: 추정 치매환자수
  Y축: 추정 치매환자 만명당 진단시설 수
  기존: 65세이상 인구 기준 → 변경: 추정 치매환자수 기준

진단시설 = 치매안심센터 + 치매협약·안심병원 + 치매안심센터 분소 (서울)

출력:
  output/diagnostic_coverage_bar.png
  output/diagnostic_coverage_bubble.png
"""
from __future__ import annotations
from pathlib import Path

import matplotlib
import matplotlib.colors as mcolors
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import pandas as pd

matplotlib.rcParams["font.family"] = "Malgun Gothic"
matplotlib.rcParams["axes.unicode_minus"] = False

BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / "output"


# ── 데이터 로드 ──────────────────────────────────────────────

def _gu_from_addr(addr: str) -> str | None:
    for w in str(addr).replace("서울특별시", "서울").split():
        if w.endswith("구"):
            return w
    return None


def load_facilities_by_type() -> pd.DataFrame:
    """자치구별 시설 유형별 개수 (안심센터 본소 / 분소 / 의료기관)."""
    center, branch, hospital = {}, {}, {}

    for addr in pd.read_csv(
        BASE_DIR / "data" / "raw" / "서울시 치매안심센터(표준데이터).csv", encoding="cp949"
    )["소재지도로명주소"]:
        g = _gu_from_addr(addr)
        if g:
            center[g] = center.get(g, 0) + 1

    df3 = pd.read_csv(
        BASE_DIR / "data" / "국립중앙의료원_치매안심센터 분소 정보_20250807.csv",
        encoding="utf-8-sig",
    )
    for g in df3.loc[df3["시도"] == "서울특별시", "시군구"]:
        branch[str(g)] = branch.get(str(g), 0) + 1

    for addr in pd.read_csv(
        BASE_DIR / "data" / "서울_의료기관_스크랩.csv", encoding="utf-8-sig"
    )["주소"]:
        g = _gu_from_addr(addr)
        if g:
            hospital[g] = hospital.get(g, 0) + 1

    df = pd.DataFrame({
        "안심센터": pd.Series(center),
        "분소":    pd.Series(branch),
        "의료기관": pd.Series(hospital),
    }).fillna(0).astype(int)
    df["진단시설수"] = df.sum(axis=1)
    return df


def load_dementia() -> pd.Series:
    """자치구별 65세이상 추정 치매환자수 (공식 현황 데이터)."""
    t = pd.read_html(
        str(BASE_DIR / "data" / "서울특별시_치매관련현황_20260423.xls"),
        encoding="utf-8",
    )[0]
    rows = t.iloc[1:26]
    return pd.Series(
        [int(str(v).replace(",", "").replace("명", "")) for v in rows.iloc[:, 9]],
        index=rows.iloc[:, 2].tolist(),
        name="치매환자수",
    )


def build_df() -> pd.DataFrame:
    fac = load_facilities_by_type()
    dem = load_dementia()
    df = fac.join(dem, how="inner")
    denom = df["치매환자수"] / 1_000
    df["안심센터_천명당"] = (df["안심센터"] / denom).round(2)
    df["분소_천명당"]    = (df["분소"]    / denom).round(2)
    df["의료기관_천명당"] = (df["의료기관"] / denom).round(2)
    df["천명당시설수"]    = (df["진단시설수"] / denom).round(2)
    return df


# ── 시각화 1: 수평 스택 바 차트 (시설 유형별) ────────────────

def plot_bar(df: pd.DataFrame) -> None:
    df_sorted = df.sort_values("천명당시설수", ascending=True)
    avg = df["진단시설수"].sum() / (df["치매환자수"].sum() / 1_000)

    # 핑크/보라 컬러 라인에서 시설 유형별 색상
    COLOR_HOSPITAL = "#7a2d5a"   # 의료기관 – 짙은 자주
    COLOR_BRANCH   = "#c96faa"   # 분소      – 중간 핑크
    COLOR_CENTER   = "#f0c0d8"   # 안심센터  – 연한 핑크

    segments = [
        ("의료기관_천명당", "의료기관 (협약·안심병원)", COLOR_HOSPITAL),
        ("분소_천명당",    "치매안심센터 분소",         COLOR_BRANCH),
        ("안심센터_천명당", "치매안심센터 본소",         COLOR_CENTER),
    ]

    fig, ax = plt.subplots(figsize=(12, 10))
    fig.patch.set_facecolor("white")
    fig.subplots_adjust(left=0.13, right=0.88, top=0.91, bottom=0.08)

    lefts = pd.Series(0.0, index=df_sorted.index)
    bar_patches = []
    for col, label, color in segments:
        vals = df_sorted[col]
        bars = ax.barh(
            df_sorted.index, vals, left=lefts,
            color=color, edgecolor="white", linewidth=0.5, height=0.65,
            label=label,
        )
        bar_patches.append(bars)
        lefts = lefts + vals

    # 서울 평균선
    ax.axvline(avg, color="#555555", linewidth=1.6, linestyle="--", zorder=5)
    ax.text(
        avg + 0.012, len(df_sorted) - 0.3,
        f"서울 평균\n{avg:.2f}개",
        fontsize=8.5, color="#555555", va="top",
    )

    # 총합 숫자 표기
    for gu, total in df_sorted["천명당시설수"].items():
        total_fac = int(df_sorted.loc[gu, "진단시설수"])
        ax.text(
            total + 0.008, df_sorted.index.get_loc(gu),
            f"{total:.2f}개  (총 {total_fac}개)",
            va="center", fontsize=8, color="#333333",
        )

    # 범례
    ax.legend(
        loc="lower right", fontsize=9,
        framealpha=0.85, edgecolor="#cccccc",
    )

    ax.set_xlabel("추정 치매환자 천 명당 진단시설 수 (개)", fontsize=11, labelpad=8)
    ax.set_title(
        "자치구별 치매 진단시설 커버리지\n(추정 치매환자 천 명당 기준, 2025)",
        fontsize=13, fontweight="bold", pad=12,
    )
    ax.spines[["top", "right"]].set_visible(False)
    ax.tick_params(axis="y", labelsize=9.5)
    ax.tick_params(axis="x", labelsize=9)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUTPUT_DIR / "diagnostic_coverage_bar.png"
    fig.savefig(out, dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print(f"저장: {out}")


# ── 시각화 2: 버블 차트 ──────────────────────────────────────

def plot_bubble(df: pd.DataFrame) -> None:
    avg_x = df["치매환자수"].mean()
    avg_y = df["진단시설수"].sum() / (df["치매환자수"].sum() / 1_000)

    # 버블 크기: 추정환자수 비례 (100 ~ 2000 pts²)
    s_vals = df["치매환자수"].values.astype(float)
    bubble_size = (
        (s_vals - s_vals.min()) / (s_vals.max() - s_vals.min()) * 1900 + 100
    )

    CMAP = mcolors.LinearSegmentedColormap.from_list(
        "bubble_cmap", ["#c0392b", "#f9c74f", "#2980b9"]
    )
    norm = mcolors.Normalize(
        vmin=df["천명당시설수"].min(), vmax=df["천명당시설수"].max()
    )

    fig, ax = plt.subplots(figsize=(13, 10))
    fig.patch.set_facecolor("white")
    fig.subplots_adjust(left=0.10, right=0.92, top=0.91, bottom=0.10)

    sc = ax.scatter(
        df["치매환자수"], df["천명당시설수"],
        s=bubble_size,
        c=df["천명당시설수"],
        cmap=CMAP, norm=norm,
        alpha=0.80, edgecolors="white", linewidths=1.5, zorder=3,
    )

    # 자치구 레이블
    y_range = df["천명당시설수"].max() - df["천명당시설수"].min()
    x_range = df["치매환자수"].max() - df["치매환자수"].min()
    for gu, row in df.iterrows():
        ax.annotate(
            gu,
            xy=(row["치매환자수"], row["천명당시설수"]),
            xytext=(0, 8), textcoords="offset points",
            ha="center", va="bottom", fontsize=8, color="#111111", fontweight="bold",
        )

    # 4분면 기준선 (서울 평균)
    ax.axvline(avg_x, color="#aaaaaa", linewidth=1.2, linestyle="--", zorder=1)
    ax.axhline(avg_y, color="#aaaaaa", linewidth=1.2, linestyle="--", zorder=1)

    # 기준선 레이블
    ax.text(
        avg_x + x_range * 0.01, df["천명당시설수"].max() * 0.98,
        f"평균\n{avg_x:,.0f}명", fontsize=8, color="#888888", va="top",
    )
    ax.text(
        df["치매환자수"].max() * 0.99, avg_y + y_range * 0.02,
        f"평균 {avg_y:.2f}개", fontsize=8, color="#888888", ha="right",
    )

    # 4분면 텍스트
    q_style = dict(fontsize=8.5, alpha=0.55, fontweight="bold")
    ax.text(df["치매환자수"].min(), avg_y * 1.02,  "↑ 시설 충분",  va="bottom", **q_style)
    ax.text(df["치매환자수"].min(), avg_y * 0.98,  "↓ 시설 부족",  va="top",    **q_style)

    # 컬러바
    cbar = fig.colorbar(sc, ax=ax, fraction=0.025, pad=0.02, shrink=0.6)
    cbar.set_label("천명당 진단시설 수\n(파랑=충분, 빨강=취약)", fontsize=9, labelpad=8)
    cbar.ax.tick_params(labelsize=8)

    ax.set_xlabel("추정 치매환자 수 (명)", fontsize=11, labelpad=8)
    ax.set_ylabel("추정 치매환자 천 명당 진단시설 수 (개)", fontsize=11, labelpad=8)
    ax.xaxis.set_major_formatter(mticker.FuncFormatter(lambda x, _: f"{x:,.0f}"))
    ax.set_title(
        "서울시 자치구별 추정 치매환자수 vs 진단시설 커버리지 (2025)\n"
        "버블 크기 = 추정 치매환자 수  |  색상: 파랑=시설 충분 / 빨강=시설 부족",
        fontsize=12, fontweight="bold", pad=14,
    )
    ax.spines[["top", "right"]].set_visible(False)
    ax.tick_params(labelsize=9)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUTPUT_DIR / "diagnostic_coverage_bubble.png"
    fig.savefig(out, dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print(f"저장: {out}")


# ── 메인 ─────────────────────────────────────────────────────

def main() -> None:
    df = build_df()
    print("=== 데이터 요약 ===")
    print(df[["진단시설수", "치매환자수", "천명당시설수"]]
          .describe().round(2).to_string())
    print()
    plot_bar(df)
    plot_bubble(df)


if __name__ == "__main__":
    main()
