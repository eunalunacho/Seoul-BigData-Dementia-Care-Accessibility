import json, sys, ast

sys.stdout.reconfigure(encoding='utf-8')

with open('seoul_dementia_viz.ipynb', 'r', encoding='utf-8') as f:
    nb = json.load(f)

# Cell 4 바로 뒤(index 5)에 삽입
lines = [
    '# ============================================================\n',
    '# 자치구별 80세 이상 인구수 코로플레스 지도 (geopandas + matplotlib)\n',
    '# ============================================================\n',
    'import pandas as pd\n',
    'import geopandas as gpd\n',
    'import matplotlib.pyplot as plt\n',
    'import matplotlib.colors as mcolors\n',
    'import matplotlib\n',
    'from matplotlib.colors import Normalize\n',
    '\n',
    'matplotlib.rcParams["font.family"] = "Malgun Gothic"\n',
    'matplotlib.rcParams["axes.unicode_minus"] = False\n',
    '\n',
    '# ── 80세 이상 인구 산출 ───────────────────────────────────\n',
    '# 80~89세 + 90~99세 + 100세이상 (2025년 기준)\n',
    'df_pop = pd.read_csv(\n',
    '    "data/서울시_연령별인구현황_연간(2020~2025).csv", encoding="cp949"\n',
    ')\n',
    'mask_gu = (\n',
    '    df_pop["행정구역"].str.contains("서울특별시", na=False) &\n',
    '    ~df_pop["행정구역"].str.match(r"^서울특별시\\s{2,}")\n',
    ')\n',
    'df_gu = df_pop[mask_gu].copy()\n',
    'df_gu["gu_name"] = df_gu["행정구역"].str.extract(r"서울특별시\\s+(\\S+구)")\n',
    '\n',
    'def to_int(v):\n',
    '    return int(str(v).replace(",", ""))\n',
    '\n',
    'df_gu["80세이상"] = (\n',
    '    df_gu["2025년_계_80~89세"].apply(to_int) +\n',
    '    df_gu["2025년_계_90~99세"].apply(to_int) +\n',
    '    df_gu["2025년_계_100세 이상"].apply(to_int)\n',
    ')\n',
    '\n',
    '# ── GeoJSON 로드 & merge ─────────────────────────────────\n',
    'GEOJSON_URL = (\n',
    '    "https://raw.githubusercontent.com/southkorea/seoul-maps"\n',
    '    "/master/juso/2015/json/seoul_municipalities_geo.json"\n',
    ')\n',
    'gdf = gpd.read_file(GEOJSON_URL)\n',
    'gdf = gdf.rename(columns={"SIG_KOR_NM": "name"})\n',
    'gdf["name"] = gdf["name"].str.strip()\n',
    'gdf = gdf.merge(\n',
    '    df_gu[["gu_name", "80세이상"]], left_on="name", right_on="gu_name", how="left"\n',
    ')\n',
    '\n',
    'print("merge NaN: {}개".format(gdf["80세이상"].isna().sum()))\n',
    'print("인구 범위: {:,} ~ {:,}명".format(int(gdf["80세이상"].min()), int(gdf["80세이상"].max())))\n',
    '\n',
    '# ── 시각화 ───────────────────────────────────────────────\n',
    'fig, ax = plt.subplots(figsize=(11, 10))\n',
    'ax.set_facecolor("white")\n',
    'fig.patch.set_facecolor("white")\n',
    '\n',
    'cmap = mcolors.LinearSegmentedColormap.from_list(\n',
    '    "orange_mono", ["#fef3e8", "#f4a261", "#b94f10"]\n',
    ')\n',
    'vmin, vmax = gdf["80세이상"].min(), gdf["80세이상"].max()\n',
    '\n',
    'gdf.plot(\n',
    '    column="80세이상",\n',
    '    ax=ax,\n',
    '    cmap=cmap,\n',
    '    vmin=vmin,\n',
    '    vmax=vmax,\n',
    '    edgecolor="white",\n',
    '    linewidth=1.0,\n',
    '    missing_kwds={"color": "#dddddd"},\n',
    '    legend=False,\n',
    ')\n',
    '\n',
    '# 자치구명 + 인구수 레이블\n',
    'for _, row in gdf.iterrows():\n',
    '    if row.geometry is None:\n',
    '        continue\n',
    '    cx, cy = row.geometry.centroid.x, row.geometry.centroid.y\n',
    '    pop = row["80세이상"]\n',
    '    if pd.notna(pop):\n',
    '        label = row["name"] + chr(10) + "{:,}명".format(int(pop))\n',
    '        ax.text(cx, cy, label,\n',
    '                ha="center", va="center", fontsize=6.5,\n',
    '                color="#2d1200", fontweight="bold", linespacing=1.5)\n',
    '\n',
    '# 컬러바\n',
    'sm = plt.cm.ScalarMappable(cmap=cmap, norm=Normalize(vmin=vmin, vmax=vmax))\n',
    'sm.set_array([])\n',
    'cbar = fig.colorbar(sm, ax=ax, fraction=0.025, pad=0.02, aspect=30)\n',
    'cbar.set_label("80세 이상 인구 (명)", fontsize=10, labelpad=8)\n',
    'cbar.ax.tick_params(labelsize=9)\n',
    'cbar.ax.yaxis.set_major_formatter(\n',
    '    plt.FuncFormatter(lambda x, _: "{:,}".format(int(x)))\n',
    ')\n',
    '\n',
    'ax.set_title("서울시 자치구별 80세 이상 인구 (2025)",\n',
    '             fontsize=15, fontweight="bold", pad=16)\n',
    'ax.axis("off")\n',
    'plt.tight_layout()\n',
    'plt.show()\n',
]

src = ''.join(lines)
try:
    ast.parse(src)
    print('AST 검증: 통과')
except SyntaxError as e:
    print(f'SyntaxError: {e}')
    sys.exit(1)

new_cell = {
    'cell_type': 'code',
    'execution_count': None,
    'metadata': {},
    'outputs': [],
    'source': lines,
}
nb['cells'].insert(5, new_cell)

with open('seoul_dementia_viz.ipynb', 'w', encoding='utf-8') as f:
    json.dump(nb, f, ensure_ascii=False, indent=1)
print(f'저장 완료. 총 셀 수: {len(nb["cells"])}')
