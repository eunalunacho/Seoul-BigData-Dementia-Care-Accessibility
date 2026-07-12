# -*- coding: utf-8 -*-
"""
서울특별시 5개 시설 유형 합집합 개수 - 최종 분석
주소 정규화 강화: '서울시' = '서울특별시', 괄호 내용 제거 등
"""

import pandas as pd
import re
import sys
import warnings
warnings.filterwarnings('ignore')
sys.stdout.reconfigure(encoding='utf-8')

DATA_DIR = "data"
TARGET_TYPES = ['주야간보호', '방문요양', '노인요양시설', '노인요양공동생활가정', '요양병원']


# ────────────────────────────────────────────────────────────
# 정규화 함수 (강화판)
# ────────────────────────────────────────────────────────────
def normalize_name(s):
    """시설명 정규화"""
    if pd.isna(s):
        return ''
    s = str(s).strip()
    # 괄호 안 내용 제거 (법인구분 등)
    s = re.sub(r'\([^)]*\)', '', s)
    s = re.sub(r'\[[^\]]*\]', '', s)
    # 공백·특수문자 제거
    s = re.sub(r'[\s\-\_\.\,\/\\]', '', s)
    return s.lower()


def normalize_address(s):
    """주소 정규화"""
    if pd.isna(s):
        return ''
    s = str(s).strip()
    # 서울시 / 서울특별시 통일
    s = re.sub(r'서울특별시', '서울', s)
    s = re.sub(r'서울시', '서울', s)
    # 괄호 안 내용 제거 (동이름 등)
    s = re.sub(r'\([^)]*\)', '', s)
    # 층·호수 제거
    s = re.sub(r'\d+층.*', '', s)
    s = re.sub(r'\d+호.*', '', s)
    # 공백·특수문자 제거
    s = re.sub(r'[\s\-\_\.\,\/\\]', '', s)
    return s.lower()


def make_key(name, address):
    return normalize_name(name) + '|' + normalize_address(address)


# ────────────────────────────────────────────────────────────
# 파일 로드 및 전처리
# ────────────────────────────────────────────────────────────
print("=" * 70)
print("데이터 로드 및 전처리")
print("=" * 70)

# 파일 1: 재가노인복지시설 (서울 전용)
df1 = pd.read_csv(f"{DATA_DIR}/서울시 사회복지시설(재가노인복지시설) 목록.csv", encoding='cp949')

def classify_jaga(name):
    n = str(name)
    if any(k in n for k in ['데이케어', '주간보호', '야간보호', '주야간', '단기보호']):
        return '주야간보호'
    elif any(k in n for k in ['방문요양', '재가', '가정봉사', '방문간호', '방문목욕']):
        return '방문요양'
    return None

df1['시설유형_분류'] = df1['시설명'].apply(classify_jaga)

# 파일 2: 노인의료복지시설 (서울 전용)
df2 = pd.read_csv(f"{DATA_DIR}/서울시 사회복지시설(노인의료복지시설) 목록.csv", encoding='cp949')
df2['시설유형_분류'] = df2['시설종류명(시설유형)'].map({
    '(노인복지시설) 노인요양시설': '노인요양시설',
    '(노인복지시설) 노인요양공동생활가정': '노인요양공동생활가정',
})

# 파일 3: xlsx
xl = pd.ExcelFile(f"{DATA_DIR}/서울시 노인의료복지시설현황.xlsx")

def parse_xlsx_sheet(df_raw, facility_type):
    header_row = None
    for i in range(min(5, len(df_raw))):
        if '기관명칭' in [str(v) for v in df_raw.iloc[i].tolist()]:
            header_row = i
            break
    if header_row is None:
        return pd.DataFrame()
    data_start = header_row + 2
    df_data = df_raw.iloc[data_start:].copy()
    df_data.columns = range(len(df_data.columns))
    header_vals = df_raw.iloc[header_row].tolist()
    name_col, addr_col = None, None
    for ci, v in enumerate(header_vals):
        v_str = str(v)
        if '기관명칭' in v_str:
            name_col = ci
        if '기관소재지' in v_str or '주소' in v_str:
            addr_col = ci
    if name_col is None:
        return pd.DataFrame()
    df_data = df_data[df_data[name_col].notna()]
    df_data = df_data[~df_data[name_col].astype(str).str.contains('기관명칭|연번|합계|계|소계', na=False)]
    result = pd.DataFrame()
    result['시설명'] = df_data[name_col].astype(str).str.strip()
    result['시설주소'] = df_data[addr_col].astype(str).str.strip() if addr_col else ''
    result['시설유형_분류'] = facility_type
    return result.reset_index(drop=True)

df3a_raw = xl.parse('시트1 노인요양시설(241)', header=None)
df3b_raw = xl.parse('시트2 노인요양공동생활가정시설(246)', header=None)
df3a = parse_xlsx_sheet(df3a_raw, '노인요양시설')
df3b = parse_xlsx_sheet(df3b_raw, '노인요양공동생활가정')

# 파일 4: 스크랩 (서울 전용 확인됨)
df4 = pd.read_csv(f"{DATA_DIR}/서울_노인시설_스크랩.csv", encoding='utf-8')
df4['시설유형_분류'] = df4['시설유형']
df4 = df4.rename(columns={'주소': '시설주소'})

print(f"파일1(재가): {len(df1)} → 분류됨: {df1['시설유형_분류'].notna().sum()}")
print(f"파일2(의료): {len(df2)}")
print(f"파일3a(xlsx요양시설): {len(df3a)}")
print(f"파일3b(xlsx공동생활): {len(df3b)}")
print(f"파일4(스크랩): {len(df4)}")

# ────────────────────────────────────────────────────────────
# 통합 및 키 생성
# ────────────────────────────────────────────────────────────
def build_source(df, name_col, addr_col, type_col, label):
    sub = df[df[type_col].notna()].copy()
    sub = sub.rename(columns={name_col: '시설명', addr_col: '시설주소', type_col: '시설유형_분류'})
    sub = sub[['시설명', '시설주소', '시설유형_분류']].copy()
    sub['source'] = label
    sub['key'] = sub.apply(lambda r: make_key(r['시설명'], r['시설주소']), axis=1)
    return sub

src1 = build_source(df1, '시설명', '시설주소', '시설유형_분류', '파일1_재가')
src2 = build_source(df2, '시설명', '시설주소', '시설유형_분류', '파일2_의료')

if len(df3a) > 0:
    df3a['시설유형_분류'] = '노인요양시설'
    src3a = build_source(df3a, '시설명', '시설주소', '시설유형_분류', '파일3a_xlsx요양')
else:
    src3a = pd.DataFrame(columns=['시설명','시설주소','시설유형_분류','source','key'])

if len(df3b) > 0:
    df3b['시설유형_분류'] = '노인요양공동생활가정'
    src3b = build_source(df3b, '시설명', '시설주소', '시설유형_분류', '파일3b_xlsx공동')
else:
    src3b = pd.DataFrame(columns=['시설명','시설주소','시설유형_분류','source','key'])

src4 = build_source(df4, '시설명', '시설주소', '시설유형_분류', '파일4_스크랩')

all_data = pd.concat([src1, src2, src3a, src3b, src4], ignore_index=True)

# ────────────────────────────────────────────────────────────
# 파일2 vs xlsx 중복 재확인 (강화된 정규화)
# ────────────────────────────────────────────────────────────
print("\n" + "=" * 70)
print("강화된 정규화 후 파일2 vs xlsx 중복 재확인")
print("=" * 70)

for ftype, s2_sub, s3_sub, label in [
    ('노인요양시설', src2[src2['시설유형_분류']=='노인요양시설'], src3a, 'xlsx시트1'),
    ('노인요양공동생활가정', src2[src2['시설유형_분류']=='노인요양공동생활가정'], src3b, 'xlsx시트2'),
]:
    k2 = set(s2_sub['key'])
    k3 = set(s3_sub['key']) if len(s3_sub) > 0 else set()
    print(f"\n{ftype}:")
    print(f"  파일2 고유: {len(k2)}")
    print(f"  {label} 고유: {len(k3)}")
    print(f"  교집합: {len(k2 & k3)}")
    print(f"  합집합: {len(k2 | k3)}")
    # 교집합 샘플
    common_keys = k2 & k3
    if common_keys:
        sample = s2_sub[s2_sub['key'].isin(list(common_keys)[:5])][['시설명','시설주소']]
        print(f"  교집합 샘플 (파일2 기준):")
        print(sample.head(5).to_string())

# ────────────────────────────────────────────────────────────
# 최종 합집합 계산
# ────────────────────────────────────────────────────────────
print("\n" + "=" * 70)
print("최종 결과: 시설유형별 합집합")
print("=" * 70)

sources_labels = {
    '파일1_재가': '파일1(재가)',
    '파일2_의료': '파일2(의료)',
    '파일3a_xlsx요양': '파일3a(xlsx요양시설)',
    '파일3b_xlsx공동': '파일3b(xlsx공동생활)',
    '파일4_스크랩': '파일4(스크랩)',
}

result_rows = []
for ftype in TARGET_TYPES:
    subset = all_data[all_data['시설유형_분류'] == ftype]
    counts = {}
    all_keys = set()
    for src_key, src_label in sources_labels.items():
        ks = set(subset[subset['source'] == src_key]['key'])
        counts[src_label] = len(ks)
        all_keys |= ks

    result_rows.append({
        '시설유형': ftype,
        **counts,
        '합집합(중복제거)': len(all_keys),
    })

result_df = pd.DataFrame(result_rows).set_index('시설유형')
print(result_df.to_string())

# ────────────────────────────────────────────────────────────
# 검증 비교 + 해석
# ────────────────────────────────────────────────────────────
print("\n" + "=" * 70)
print("검증 파일 기준 (서울, 2024) 비교")
print("=" * 70)

verification = {
    '방문요양': {
        '검증_재가사회복지': 1154,
        '검증_재가장기요양': 1430,
        '비고': '재가장기요양기관이 재가사회복지시설보다 많음 (두 계통 합산 아님, 각각 다른 집계)'
    },
    '주야간보호': {
        '검증_재가사회복지': 483,
        '검증_재가장기요양': 27,
        '비고': '재가사회복지시설 기준이 주류'
    },
    '노인요양시설': {
        '검증_기관수': 233,
        '비고': 'xlsx 238개 (2024.12.31 운영중), 파일2 297개 (폐업포함 가능)'
    },
    '노인요양공동생활가정': {
        '검증_기관수': 247,
        '비고': 'xlsx 246개 (2024.12.31 운영중), 파일2 322개 (폐업포함 가능)'
    },
    '요양병원': {
        '비고': '장기요양기관 현황에 미포함 (건강보험 적용 의료기관, 별도 집계)'
    },
}

print(f"\n{'시설유형':<20} {'합집합':>8}  {'검증값':>15}  {'비고'}")
print("-" * 90)
for ftype in TARGET_TYPES:
    union_cnt = result_df.loc[ftype, '합집합(중복제거)']
    v = verification.get(ftype, {})
    if '검증_기관수' in v:
        vstr = f"{v['검증_기관수']}"
    elif '검증_재가장기요양' in v:
        vstr = f"재가사회복지={v['검증_재가사회복지']}, 재가장기요양={v['검증_재가장기요양']}"
    else:
        vstr = "N/A (별도 집계)"
    print(f"{ftype:<20} {union_cnt:>8}  {vstr:>15}  {v.get('비고','')}")

print("\n" + "=" * 70)
print("데이터 품질 해석")
print("=" * 70)
print("""
[방문요양] 합집합 2738 vs 검증 1154/1430
  → 파일1(재가)은 '재가노인복지기관' 단위로 등록된 것으로,
    하나의 기관이 방문요양+방문목욕+방문간호 등 복수 서비스를 제공
    즉, 기관 수가 아닌 '서비스 제공 기관 코드' 기준으로 더 많이 잡힌 것
  → 파일4 스크랩(1426개)은 건보공단 장기요양기관 포털 기준으로 1430에 근사

[주야간보호] 합집합 753 vs 검증 483
  → 파일1 571개: 재가노인복지시설 기준 (다기능 기관 포함)
  → 파일4 316개: 장기요양 포털 기준 (전용 기관)
  → 검증값 483이 재가사회복지시설 기준이므로 파일1 571과 유사

[노인요양시설] 합집합 588 vs 검증 233
  → xlsx 238개 ≈ 검증 233개 (2024.12.31 운영중 기준, 가장 신뢰도 높음)
  → 파일2 291개: 서울시 사회복지시설 목록 (폐업/휴업 포함 가능)
  → 파일4 189개: 스크랩 데이터 (수집 시점 다를 수 있음)
  → 3개 소스가 거의 겹치지 않아 합집합이 큰 것

[노인요양공동생활가정] 합집합 730 vs 검증 247
  → xlsx 246개 ≈ 검증 247개 (2024.12.31 운영중 기준)
  → 파일2 307개 + 파일4 278개가 각각 다른 시점 데이터로 추정

[요양병원] 합집합 95
  → 장기요양기관이 아닌 의료기관 (건보공단 장기요양 통계 미포함)
  → 파일4 스크랩 단독 소스이므로 수집 기준/시점 별도 확인 필요
""")

print("=" * 70)
print("★ 가장 신뢰도 높은 추정치 (현재 운영중 기준)")
print("=" * 70)
best_estimates = {
    '주야간보호': ('xlsx 없음, 파일4(스크랩) 기준', 316, '검증파일 483'),
    '방문요양': ('파일4(스크랩) ≈ 검증파일 기준', 1426, '검증파일 1430'),
    '노인요양시설': ('xlsx 2024.12.31 기준', 238, '검증파일 233'),
    '노인요양공동생활가정': ('xlsx 2024.12.31 기준', 246, '검증파일 247'),
    '요양병원': ('파일4(스크랩) 단독', 95, '검증파일 미포함'),
}
print(f"\n{'시설유형':<22} {'추천 수치':>10}  {'근거'}")
print("-" * 70)
for ftype, (note, cnt, vref) in best_estimates.items():
    print(f"{ftype:<22} {cnt:>10}  {note}  [{vref}]")
