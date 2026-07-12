# -*- coding: utf-8 -*-
"""
합집합 차이 원인 분석 - 데이터 품질 및 중복 상세 조사
"""

import pandas as pd
import re
import sys
import warnings
warnings.filterwarnings('ignore')
sys.stdout.reconfigure(encoding='utf-8')

DATA_DIR = "data"


def normalize_key(name: str, address: str) -> str:
    def clean(s):
        if pd.isna(s):
            return ''
        s = str(s)
        s = re.sub(r'[\s\(\)\[\]\{\}\.\,\-\_\/\\]', '', s)
        return s.lower()
    return clean(name) + '|' + clean(address)


# ────────────────────────────────────────────────────────────
# 파일 로드
# ────────────────────────────────────────────────────────────
df1 = pd.read_csv(f"{DATA_DIR}/서울시 사회복지시설(재가노인복지시설) 목록.csv", encoding='cp949')
df2 = pd.read_csv(f"{DATA_DIR}/서울시 사회복지시설(노인의료복지시설) 목록.csv", encoding='cp949')
df4 = pd.read_csv(f"{DATA_DIR}/서울_노인시설_스크랩.csv", encoding='utf-8')

# xlsx 파싱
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

# 파일1 유형 분류
def classify_jaga(name):
    if any(k in str(name) for k in ['데이케어', '주간보호', '야간보호', '주야간', '단기보호']):
        return '주야간보호'
    elif any(k in str(name) for k in ['방문요양', '재가', '가정봉사', '방문간호', '방문목욕']):
        return '방문요양'
    return None

df1['시설유형_분류'] = df1['시설명'].apply(classify_jaga)
df2['시설유형_분류'] = df2['시설종류명(시설유형)'].map({
    '(노인복지시설) 노인요양시설': '노인요양시설',
    '(노인복지시설) 노인요양공동생활가정': '노인요양공동생활가정',
})
df4['시설유형_분류'] = df4['시설유형']

# ────────────────────────────────────────────────────────────
# A. 방문요양: 파일1(1365) + 파일4(1426) = 2738 고유, 검증=1430
# 원인: 파일4 스크랩이 서울+비서울 혼재? 주소 확인
# ────────────────────────────────────────────────────────────
print("=" * 70)
print("A. 방문요양 - 파일4 스크랩 주소 서울 여부 확인")
print("=" * 70)
df4_방문 = df4[df4['시설유형_분류'] == '방문요양'].copy()
print(f"파일4 방문요양 전체: {len(df4_방문)}")

# 주소에 '서울' 포함 여부
df4_방문_서울 = df4_방문[df4_방문['주소'].astype(str).str.contains('서울')]
df4_방문_비서울 = df4_방문[~df4_방문['주소'].astype(str).str.contains('서울')]
print(f"  서울 주소 포함: {len(df4_방문_서울)}")
print(f"  서울 주소 미포함: {len(df4_방문_비서울)}")
if len(df4_방문_비서울) > 0:
    print(f"  비서울 주소 샘플:")
    print(df4_방문_비서울[['시설명', '주소']].head(10).to_string())

print()
df4_주야 = df4[df4['시설유형_분류'] == '주야간보호'].copy()
print(f"파일4 주야간보호 전체: {len(df4_주야)}")
df4_주야_서울 = df4_주야[df4_주야['주소'].astype(str).str.contains('서울')]
df4_주야_비서울 = df4_주야[~df4_주야['주소'].astype(str).str.contains('서울')]
print(f"  서울 주소 포함: {len(df4_주야_서울)}")
print(f"  서울 주소 미포함: {len(df4_주야_비서울)}")

print()
df4_요양 = df4[df4['시설유형_분류'] == '노인요양시설'].copy()
df4_공동 = df4[df4['시설유형_분류'] == '노인요양공동생활가정'].copy()
df4_병원 = df4[df4['시설유형_분류'] == '요양병원'].copy()
for name, df_sub in [('노인요양시설', df4_요양), ('노인요양공동생활가정', df4_공동), ('요양병원', df4_병원)]:
    서울 = df_sub[df_sub['주소'].astype(str).str.contains('서울')]
    비서울 = df_sub[~df_sub['주소'].astype(str).str.contains('서울')]
    print(f"파일4 {name}: 전체={len(df_sub)}, 서울={len(서울)}, 비서울={len(비서울)}")

# ────────────────────────────────────────────────────────────
# B. 노인요양시설: 파일2(297) + xlsx(238) + 파일4(193) = 588, 검증=233
# 파일2와 xlsx가 같은 데이터인지 확인 (동일 목록일 수 있음)
# ────────────────────────────────────────────────────────────
print("\n" + "=" * 70)
print("B. 노인요양시설 - 파일2 vs xlsx 중복 분석")
print("=" * 70)

df2_요양 = df2[df2['시설유형_분류'] == '노인요양시설'][['시설명', '시설주소']].copy()
df3a_요양 = df3a[['시설명', '시설주소']].copy()
df4_요양_서울 = df4_요양[df4_요양['주소'].astype(str).str.contains('서울')].copy()
df4_요양_서울 = df4_요양_서울.rename(columns={'주소': '시설주소'})

df2_요양['key'] = df2_요양.apply(lambda r: normalize_key(r['시설명'], r['시설주소']), axis=1)
df3a_요양['key'] = df3a_요양.apply(lambda r: normalize_key(r['시설명'], r['시설주소']), axis=1)
df4_요양_서울['key'] = df4_요양_서울.apply(lambda r: normalize_key(r['시설명'], r['시설주소']), axis=1)

keys2 = set(df2_요양['key'])
keys3a = set(df3a_요양['key'])
keys4 = set(df4_요양_서울['key'])

print(f"파일2 고유키: {len(keys2)}")
print(f"xlsx 고유키: {len(keys3a)}")
print(f"파일4(서울) 고유키: {len(keys4)}")
print(f"파일2 ∩ xlsx: {len(keys2 & keys3a)}")
print(f"파일2 ∩ 파일4: {len(keys2 & keys4)}")
print(f"xlsx ∩ 파일4: {len(keys3a & keys4)}")
print(f"합집합(3파일): {len(keys2 | keys3a | keys4)}")

# 파일2에만 있고 xlsx에는 없는 것 (실제 추가 데이터인지 폐업/추가 여부)
only_in_2 = keys2 - keys3a
print(f"\n파일2에만 있고 xlsx에 없는 것: {len(only_in_2)}개")
only2_df = df2_요양[df2_요양['key'].isin(only_in_2)]
print(only2_df[['시설명', '시설주소']].head(10).to_string())

only_in_3a = keys3a - keys2
print(f"\nxlsx에만 있고 파일2에 없는 것: {len(only_in_3a)}개")
only3a_df = df3a_요양[df3a_요양['key'].isin(only_in_3a)]
print(only3a_df[['시설명', '시설주소']].head(10).to_string())

# ────────────────────────────────────────────────────────────
# C. 노인요양공동생활가정 동일 분석
# ────────────────────────────────────────────────────────────
print("\n" + "=" * 70)
print("C. 노인요양공동생활가정 - 파일2 vs xlsx 중복 분석")
print("=" * 70)

df2_공동 = df2[df2['시설유형_분류'] == '노인요양공동생활가정'][['시설명', '시설주소']].copy()
df3b_공동 = df3b[['시설명', '시설주소']].copy()
df4_공동_서울 = df4_공동[df4_공동['주소'].astype(str).str.contains('서울')].copy()
df4_공동_서울 = df4_공동_서울.rename(columns={'주소': '시설주소'})

df2_공동['key'] = df2_공동.apply(lambda r: normalize_key(r['시설명'], r['시설주소']), axis=1)
df3b_공동['key'] = df3b_공동.apply(lambda r: normalize_key(r['시설명'], r['시설주소']), axis=1)
df4_공동_서울['key'] = df4_공동_서울.apply(lambda r: normalize_key(r['시설명'], r['시설주소']), axis=1)

keys2c = set(df2_공동['key'])
keys3b = set(df3b_공동['key'])
keys4c = set(df4_공동_서울['key'])

print(f"파일2 고유키: {len(keys2c)}")
print(f"xlsx 고유키: {len(keys3b)}")
print(f"파일4(서울) 고유키: {len(keys4c)}")
print(f"파일2 ∩ xlsx: {len(keys2c & keys3b)}")
print(f"합집합(3파일): {len(keys2c | keys3b | keys4c)}")

# ────────────────────────────────────────────────────────────
# D. 방문요양 - 파일1 vs 파일4(서울만) 중복 분석
# ────────────────────────────────────────────────────────────
print("\n" + "=" * 70)
print("D. 방문요양 - 파일1 vs 파일4(서울만) 중복 분석")
print("=" * 70)

df1_방문 = df1[df1['시설유형_분류'] == '방문요양'][['시설명', '시설주소']].copy()
df4_방문_서울 = df4_방문_서울.rename(columns={'주소': '시설주소'})

df1_방문['key'] = df1_방문.apply(lambda r: normalize_key(r['시설명'], r['시설주소']), axis=1)
df4_방문_서울['key'] = df4_방문_서울.apply(lambda r: normalize_key(r['시설명'], r['시설주소']), axis=1)

k1b = set(df1_방문['key'])
k4b = set(df4_방문_서울['key'])

print(f"파일1 방문요양 고유키: {len(k1b)}")
print(f"파일4(서울) 방문요양 고유키: {len(k4b)}")
print(f"파일1 ∩ 파일4: {len(k1b & k4b)}")
print(f"합집합: {len(k1b | k4b)}")

# E. 주야간보호 분석
print("\n" + "=" * 70)
print("E. 주야간보호 - 파일1 vs 파일4(서울만)")
print("=" * 70)

df1_주야 = df1[df1['시설유형_분류'] == '주야간보호'][['시설명', '시설주소']].copy()
df4_주야_서울 = df4_주야_서울.rename(columns={'주소': '시설주소'})
df4_주야_서울2 = df4_주야[df4_주야['주소'].astype(str).str.contains('서울')].copy()
df4_주야_서울2 = df4_주야_서울2.rename(columns={'주소': '시설주소'})

df1_주야['key'] = df1_주야.apply(lambda r: normalize_key(r['시설명'], r['시설주소']), axis=1)
df4_주야_서울2['key'] = df4_주야_서울2.apply(lambda r: normalize_key(r['시설명'], r['시설주소']), axis=1)

k1j = set(df1_주야['key'])
k4j = set(df4_주야_서울2['key'])

print(f"파일1 주야간보호 고유키: {len(k1j)}")
print(f"파일4(서울) 주야간보호 고유키: {len(k4j)}")
print(f"파일1 ∩ 파일4: {len(k1j & k4j)}")
print(f"합집합: {len(k1j | k4j)}")

# ────────────────────────────────────────────────────────────
# F. 서울 필터링 후 최종 재계산
# ────────────────────────────────────────────────────────────
print("\n" + "=" * 70)
print("F. 서울 주소만 필터링 후 최종 합집합 재계산")
print("=" * 70)

TARGET_TYPES = ['주야간보호', '방문요양', '노인요양시설', '노인요양공동생활가정', '요양병원']

# 파일4: 서울만
df4_seoul = df4[df4['주소'].astype(str).str.contains('서울')].copy()
df4_seoul['시설유형_분류'] = df4_seoul['시설유형']
df4_seoul = df4_seoul.rename(columns={'주소': '시설주소'})

result_rows = []
for ftype in TARGET_TYPES:
    # 파일1
    s1 = df1[df1['시설유형_분류'] == ftype][['시설명', '시설주소']].copy()
    # 파일2
    s2 = df2[df2['시설유형_분류'] == ftype][['시설명', '시설주소']].copy()
    # 파일3a
    s3a = df3a[df3a['시설유형_분류'] == ftype][['시설명', '시설주소']].copy() if len(df3a) > 0 else pd.DataFrame(columns=['시설명','시설주소'])
    # 파일3b
    s3b = df3b[df3b['시설유형_분류'] == ftype][['시설명', '시설주소']].copy() if len(df3b) > 0 else pd.DataFrame(columns=['시설명','시설주소'])
    # 파일4 서울만
    s4 = df4_seoul[df4_seoul['시설유형_분류'] == ftype][['시설명', '시설주소']].copy()

    # 각 소스별 키 집합
    def get_keys(df):
        if len(df) == 0:
            return set()
        return set(df.apply(lambda r: normalize_key(r['시설명'], r['시설주소']), axis=1))

    k1 = get_keys(s1)
    k2 = get_keys(s2)
    k3a = get_keys(s3a)
    k3b = get_keys(s3b)
    k4 = get_keys(s4)

    union = k1 | k2 | k3a | k3b | k4

    result_rows.append({
        '시설유형': ftype,
        '파일1(재가)': len(k1),
        '파일2(의료)': len(k2),
        '파일3a(xlsx요양)': len(k3a),
        '파일3b(xlsx공동)': len(k3b),
        '파일4(스크랩_서울)': len(k4),
        '합집합': len(union),
    })

result_df = pd.DataFrame(result_rows).set_index('시설유형')
print(result_df.to_string())

print("\n※ 검증 파일 기준값 (서울, 2024):")
print("  방문요양       : 재가사회복지 1154 / 재가장기요양 1430  → 실제 기관 ≈ 1430 (재가장기요양이 더 최신)")
print("  주야간보호      : 재가사회복지 483  / 재가장기요양  27  → 실제 기관 ≈ 483  (재가사회복지가 주요)")
print("  노인요양시설     : 233")
print("  노인요양공동생활가정: 247")
print("  요양병원        : 장기요양기관 현황에 미포함 (별도 의료기관 통계)")

print("\n※ 데이터 특성 해석:")
print("  - 방문요양 합집합이 검증값보다 큰 이유:")
print("    파일1(재가복지시설 1365개)은 방문요양 전용 기관이 아닌 다종 서비스 제공 기관 포함")
print("    파일4 스크랩은 전국+서울 혼재 가능성 있음 → 서울 필터 후 재계산 필요")
print("  - 노인요양시설/공동생활가정 합집합이 큰 이유:")
print("    파일2(297/322)는 현재 운영+폐업 포함, xlsx(238/246)는 2024.12.31 기준 운영중만")
print("    파일4 스크랩도 최신 데이터와 다를 수 있음")
