"""
final_viz.ipynb 생성기
12개 시각화를 순서대로 모은 최종 노트북을 만듭니다.
"""
import json, re
from pathlib import Path

BASE = Path(__file__).resolve().parent


# ── 유틸 ─────────────────────────────────────────────────────


def strip_docstring(code: str) -> str:
    """모듈 맨 앞 triple-quoted docstring 제거."""
    s = code.strip()
    for q in ('"""', "'''"):
        if s.startswith(q):
            end = s.find(q, len(q))
            if end != -1:
                return s[end + len(q):].strip()
    return s


def strip_main_guard(code: str) -> str:
    """if __name__ == '__main__': 블록 제거."""
    for pat in ('if __name__ == "__main__"', "if __name__ == '__main__'"):
        idx = code.rfind(pat)
        if idx != -1:
            return code[:idx].rstrip()
    return code


def prep_py(path: Path) -> str:
    code = path.read_text(encoding="utf-8")
    code = strip_docstring(code)
    code = strip_main_guard(code)
    # 노트북 환경에서는 __file__ 미정의 → CWD(프로젝트 루트)로 대체
    code = code.replace("Path(__file__).resolve().parent", "Path().resolve()")
    return code


def add_savefig(code: str, fname: str) -> str:
    """plt.tight_layout() 직후에 savefig 삽입 (첫 번째 등장 위치)."""
    replacement = (
        'plt.tight_layout()\n'
        f'Path("output").mkdir(exist_ok=True)\n'
        f'plt.savefig("output/{fname}", dpi=150, bbox_inches="tight")\n'
        'plt.show()'
    )
    new, n = re.subn(r'plt\.tight_layout\(\)\nplt\.show\(\)', replacement, code, count=1)
    if n == 0:
        # tight_layout 없이 plt.show()만 있는 경우
        replacement2 = (
            f'Path("output").mkdir(exist_ok=True)\n'
            f'plt.savefig("output/{fname}", dpi=150, bbox_inches="tight")\n'
            'plt.show()'
        )
        new = code.replace('plt.show()', replacement2, 1)
    return new


def run_and_display(*fnames: str) -> str:
    """main() 실행 + IPython 인라인 표시 코드 반환."""
    lines = ["\n\nmain()\n", "\nfrom IPython.display import Image, display"]
    for f in fnames:
        lines.append(f'display(Image("{f}"))')
    return "\n".join(lines) + "\n"


def md(src: str):
    return {"cell_type": "markdown", "metadata": {}, "source": src}


def code(src: str):
    return {
        "cell_type": "code",
        "execution_count": None,
        "metadata": {},
        "outputs": [],
        "source": src,
    }


# ── 기존 노트북에서 셀 추출 ───────────────────────────────────


with open(BASE / "seoul_dementia_viz.ipynb", "r", encoding="utf-8") as f:
    old_nb = json.load(f)

code_cells = [c for c in old_nb["cells"] if c["cell_type"] == "code"]

# 각 시각화에 해당하는 셀 인덱스
VIZ_CELL_IDX = {
    "고령인구추이":    0,   # i=1
    "치매유병률":      2,   # i=3
    "노인인구65":     3,   # i=4
    "추정vs등록":     5,   # i=6
}

def nb_cell(key: str) -> str:
    return "".join(code_cells[VIZ_CELL_IDX[key]]["source"])


viz1 = nb_cell("고령인구추이")
viz2 = nb_cell("치매유병률")
viz3 = nb_cell("노인인구65")
viz4 = nb_cell("추정vs등록")

# 공통 임포트 헤더 (Path 사용)
_PATH_IMPORT = "from pathlib import Path\n"

viz1 = _PATH_IMPORT + add_savefig(viz1, "서울특별시_고령_인구추이.png")
viz2 = _PATH_IMPORT + add_savefig(viz2, "서울시_자치구별_치매유병률(65세).png")
viz3 = _PATH_IMPORT + add_savefig(viz3, "서울시_자치구별_노인인구(65세).png")
viz4 = _PATH_IMPORT + add_savefig(viz4, "2023년_서울시_추정치매환자vs등록치매환자.png")

# ── 외부 .py 파일에서 코드 준비 ──────────────────────────────


viz_new = prep_py(BASE / "viz_dementia_patients_choropleth.py") + run_and_display(
    "output/dementia_patients_choropleth.png"
)

viz5 = prep_py(BASE / "viz_dual_coverage.py") + run_and_display(
    "output/dual_coverage_map.png"
)

viz67 = prep_py(BASE / "viz_coverage_choropleth.py") + run_and_display(
    "output/coverage_choropleth_area.png",
    "output/coverage_choropleth_pop.png",
)

viz89 = prep_py(BASE / "viz_diagnostic_coverage.py") + run_and_display(
    "output/diagnostic_coverage_bar.png",
    "output/diagnostic_coverage_bubble.png",
)

viz10 = prep_py(BASE / "viz_facility_heatmap.py") + run_and_display(
    "output/facility_heatmap.png"
)

viz11 = prep_py(BASE / "viz_workforce_balance.py") + run_and_display(
    "output/workforce_balance.png"
)

# quadrant_1_facility는 if __name__ 블록이 plot(build_df()) 형태
_viz12_base = prep_py(BASE / "viz_quadrant_1_facility.py")
viz12 = (
    _viz12_base
    + "\n\nplot(build_df())\n"
    + "\nfrom IPython.display import Image, display\n"
    + 'display(Image("output/quadrant_1_facility.png"))\n'
)


# ── 노트북 셀 조립 ────────────────────────────────────────────


TITLE_MD = """\
# 서울시 치매 관련 시설 접근성 시각화 분석

| # | 시각화 | 주요 데이터 |
|---|--------|------------|
| 1 | 서울시 고령 인구 추이 (2020~2025) | 서울시_연령별인구현황_연간(2020~2025).csv |
| 2 | 자치구별 치매 유병률 — 65세 이상 기준 (2025) | 서울특별시_치매관련현황_20260423.xls |
| 3 | 자치구별 추정 치매환자수 (2025) | 서울특별시_치매관련현황_20260423.xls |
| 4 | 자치구별 65세 이상 노인인구 (2025) | 서울특별시_치매관련현황_20260423.xls |
| 5 | 2023년 추정 치매환자 수 vs 등록 치매환자 수 | 서울시_등록인구(연령별_동별).csv + 보건복지부 |
| 6 | 도보 15·30분 이중 커버리지 지도 ⚠️ | 도보 네트워크 + 3종 시설 CSV + SGIS + OSM |
| 7 | 자치구별 거주가능 면적 커버율 (15·30분) | dual_coverage_district_stats.csv |
| 8 | 자치구별 65세 이상 인구 커버율 (15·30분) | dual_coverage_district_stats.csv |
| 9 | 자치구별 치매 진단시설 커버리지 바 차트 | 서울특별시_치매관련현황 + 3종 시설 CSV |
| 10 | 자치구별 치매 진단시설 커버리지 버블 차트 | 위와 동일 |
| 11 | 케어시설 유형별 자치구 분포 히트맵 | KOSIS 장기요양 + 노인의료복지 + 스크랩 |
| 12 | 자치구별 요양보호사 배분 균형 (2024) | 2024 자치구별 장기요양기관_인력_현황.csv |
| 13 | 자치구 치매 돌봄 인프라 4분면 (접근성 × 인력) | dual_coverage_district_stats.csv + 인력 현황 |

> ⚠️ **[6]** 는 보행 네트워크 Dijkstra 계산으로 **약 10~20분** 소요됩니다.
> `output/dual_coverage_map.png` 와 `output/dual_coverage_district_stats.csv` 가
> 이미 생성된 경우 **[6]를 건너뛰고 [7]~[13]는 독립 실행** 가능합니다.\
"""

cells = [
    md(TITLE_MD),

    # [1]
    md(
        "## [1] 서울시 고령 인구 추이 (2020~2025)\n\n"
        "**데이터**: `data/서울시_연령별인구현황_연간(2020~2025).csv`  \n"
        "**출처**: 서울 열린데이터광장  \n"
        "**출력**: `output/서울특별시_고령_인구추이.png`"
    ),
    code(viz1),

    # [2]
    md(
        "## [2] 서울시 자치구별 치매 유병률 — 65세 이상 기준 (2025)\n\n"
        "**데이터**: `data/서울특별시_치매관련현황_20260423.xls` + southkorea/seoul-maps GeoJSON  \n"
        "**출력**: `output/서울시_자치구별_치매유병률(65세).png`"
    ),
    code(viz2),

    # [3]
    md(
        "## [3] 서울시 자치구별 추정 치매환자수 (2025)\n\n"
        "**데이터**: `data/서울특별시_치매관련현황_20260423.xls` + southkorea/seoul-maps GeoJSON  \n"
        "**기준**: 65세 이상 추정 치매환자수  \n"
        "**출력**: `output/dementia_patients_choropleth.png`"
    ),
    code(viz_new),

    # [4]
    md(
        "## [4] 서울시 자치구별 65세 이상 노인인구 (2025)\n\n"
        "**데이터**: `data/서울특별시_치매관련현황_20260423.xls` + southkorea/seoul-maps GeoJSON  \n"
        "**출력**: `output/서울시_자치구별_노인인구(65세).png`"
    ),
    code(viz3),

    # [5]
    md(
        "## [5] 2023년 서울시 추정 치매환자 수 vs 등록 치매환자 수\n\n"
        "**데이터**: `data/서울시_등록인구(연령별_동별).csv` + `data/보건복지부_치매환자 등록 현황_20231231.csv`  \n"
        "**유병률 기준**: 2023 치매역학조사 (연령대별)  \n"
        "**출력**: `output/2023년_서울시_추정치매환자vs등록치매환자.png`"
    ),
    code(viz4),

    # [6]
    md(
        "## [6] 서울시 치매 관련 시설 도보 15분·30분 이중 커버리지 지도\n\n"
        "> ⚠️ **약 10~20분 소요** — 전체 시설 Dijkstra 계산\n\n"
        "**시설 (3종 합산)**: 치매안심센터 + 협약·안심병원 + 안심센터 분소  \n"
        "**네트워크**: `data/raw/서울시 자치구별 도보 네트워크 공간정보.csv`  \n"
        "**경계**: SGIS OpenAPI (캐시: `data/cache/sgis/`)  \n"
        "**비거주지역**: OSM / osmnx (캐시: `data/cache/osmnx/uninhabitable.geojson`)  \n"
        "**출력**: `output/dual_coverage_map.png` + `output/dual_coverage_district_stats.csv`"
    ),
    code(viz5),

    # [7][8]
    md(
        "## [7] 면적 커버율 코로플레스 & [8] 인구 커버율 코로플레스\n\n"
        "> **의존**: `output/dual_coverage_district_stats.csv` — [6] 실행 후 생성\n\n"
        "**경계**: SGIS 캐시 (`data/cache/sgis/hadmarea_11_2025_2.json`)  \n"
        "**출력**: `output/coverage_choropleth_area.png` + `output/coverage_choropleth_pop.png`"
    ),
    code(viz67),

    # [9][10]
    md(
        "## [9] 치매 진단시설 커버리지 바 차트 & [10] 버블 차트\n\n"
        "**진단시설**: 치매안심센터 본소 + 분소 + 협약·안심병원  \n"
        "**기준**: 추정 치매환자 천 명당 시설 수  \n"
        "**데이터**: `data/서울특별시_치매관련현황_20260423.xls` + 3종 시설 CSV  \n"
        "**출력**: `output/diagnostic_coverage_bar.png` + `output/diagnostic_coverage_bubble.png`"
    ),
    code(viz89),

    # [11]
    md(
        "## [11] 케어시설 유형별 자치구 분포 히트맵\n\n"
        "| 시설유형 | 데이터 출처 |\n"
        "|----------|------------|\n"
        "| 주야간보호·방문요양 | `data/시·군·구별_급여종류별_장기요양기관_현황_20260509050933.csv` (KOSIS) |\n"
        "| 노인요양시설·공동생활가정 | `data/서울시 사회복지시설(노인의료복지시설) 목록.csv` |\n"
        "| 요양병원 | `data/서울_노인시설_스크랩.csv` (nid.or.kr) |\n\n"
        "**출력**: `output/facility_heatmap.png`"
    ),
    code(viz10),

    # [12]
    md(
        "## [12] 자치구별 장기요양 요양보호사 배분 균형 (2024)\n\n"
        "**지표**: 추정 치매환자 만 명당 요양보호사 수 (재가 / 시설)  \n"
        "**데이터**: `data/2024 서울시 자치구별 장기요양기관_인력_현황.csv` + `data/서울특별시_치매관련현황_20260423.xls`  \n"
        "**출력**: `output/workforce_balance.png`"
    ),
    code(viz11),

    # [13]
    md(
        "## [13] 자치구 치매 돌봄 인프라 4분면 — 접근성 × 케어 인력\n\n"
        "- **X축**: 진단시설 30분 도보권 내 노인 인구 커버율  \n"
        "- **Y축**: 추정 치매환자 만 명당 요양보호사 합계  \n\n"
        "> **의존**: `output/dual_coverage_district_stats.csv` — [6] 실행 후 생성\n\n"
        "**데이터**: `data/2024 서울시 자치구별 장기요양기관_인력_현황.csv` + `data/서울특별시_치매관련현황_20260423.xls`  \n"
        "**출력**: `output/quadrant_1_facility.png`"
    ),
    code(viz12),
]

nb = {
    "cells": cells,
    "metadata": {
        "kernelspec": {
            "display_name": "Python 3 (ipykernel)",
            "language": "python",
            "name": "python3",
        },
        "language_info": {
            "codemirror_mode": {"name": "ipython", "version": 3},
            "file_extension": ".py",
            "mimetype": "text/x-python",
            "name": "python",
            "version": "3.12.0",
        },
    },
    "nbformat": 4,
    "nbformat_minor": 5,
}

out = BASE / "final_viz.ipynb"
out.write_text(json.dumps(nb, ensure_ascii=False, indent=1), encoding="utf-8")
print(f"생성 완료: {out}")
print(f"  총 셀 수: {len(cells)}개 ({sum(1 for c in cells if c['cell_type']=='code')}개 코드 / {sum(1 for c in cells if c['cell_type']=='markdown')}개 마크다운)")
