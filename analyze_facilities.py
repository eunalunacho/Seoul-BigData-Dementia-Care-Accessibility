# -*- coding: utf-8 -*-
"""
서울특별시 5개 시설 유형 합집합 개수 분석
- 주야간보호, 방문요양, 노인요양시설, 노인요양공동생활가정, 요양병원
"""

import pandas as pd
import re
import sys
import warnings
warnings.filterwarnings('ignore')
sys.stdout.reconfigure(encoding='utf-8')

DATA_DIR = "data"
TARGET_TYPES = ['주야간보호', '방문요양', '노인요양시설', '노인요양공동생활가정', '요양병원']


# ──────────────────────────────────────────────────────────────
# 헬퍼: 키 정규화 (시설명 + 주소 조합)
# ──────────────────────────────────────────────────────────────
def normalize_key(name: str, address: str) -> str:
    """시설명 + 주소를 정규화하여 중복제거 키 생성"""
    def clean(s):
        if pd.isna(s):
            return ''
        s = str(s)
        # 공백·특수문자·괄호 제거, 소문자
        s = re.sub(r'[\s\(\)\[\]\{\}\.\,\-\_\/\\]', '', s)
        return s.lower()
    return clean(name) + '|' + clean(address)


# ──────────────────────────────────────────────────────────────
# STEP 2: 파일별 데이터 로드 및 시설유형 매핑
# ──────────────────────────────────────────────────────────────

# ── 파일 1: 재가노인복지시설 (주야간보호, 방문요양)
# 시설명 + 서울 전체 데이터
# 유형 구분이 없으므로 시설명 키워드로 분류
df1 = pd.read_csv(f"{DATA_DIR}/서울시 사회복지시설(재가노인복지시설) 목록.csv", encoding='cp949')
# 이미 서울 전용 파일
df1['시설유형_분류'] = None

def classify_jaga(row):
    """재가노인복지시설에서 주야간보호/방문요양 분류"""
    name = str(row.get('시설명', ''))
    # 시설코드 또는 시설명 기반 분류
    # 실제 시설명에서 키워드 추출
    if any(k in name for k in ['데이케어', '주간보호', '야간보호', '주야간', '단기보호']):
        return '주야간보호'
    elif any(k in name for k in ['방문요양', '재가', '가정봉사', '방문간호', '방문목욕']):
        return '방문요양'
    else:
        # 시설명으로 판단 어려운 경우: 재가복지시설은 주야간보호/방문요양 두 유형
        # 추가 확인을 위해 None 반환
        return None

df1['시설유형_분류'] = df1.apply(classify_jaga, axis=1)

print("[파일 1] 재가노인복지시설 - 시설유형 분류 결과:")
print(df1['시설유형_분류'].value_counts(dropna=False))
print(f"  분류 안된 행: {df1['시설유형_분류'].isna().sum()}")
# 분류 안된 샘플 확인
unclassified = df1[df1['시설유형_분류'].isna()]['시설명'].unique()
print(f"  분류 안된 시설명 샘플 (상위 20개): {list(unclassified[:20])}")

# ── 파일 2: 노인의료복지시설 (노인요양시설, 노인요양공동생활가정)
df2 = pd.read_csv(f"{DATA_DIR}/서울시 사회복지시설(노인의료복지시설) 목록.csv", encoding='cp949')
# 시설종류명(시설유형) 컬럼 사용
type_col2 = '시설종류명(시설유형)'
print(f"\n[파일 2] 노인의료복지시설 - 시설유형 값:")
print(df2[type_col2].value_counts())
# 매핑
type_map2 = {
    '(노인복지시설) 노인요양시설': '노인요양시설',
    '(노인복지시설) 노인요양공동생활가정': '노인요양공동생활가정',
}
df2['시설유형_분류'] = df2[type_col2].map(type_map2)

# ── 파일 3: 노인의료복지시설현황.xlsx (노인요양시설, 노인요양공동생활가정)
xl = pd.ExcelFile(f"{DATA_DIR}/서울시 노인의료복지시설현황.xlsx")
# 시트1: 노인요양시설(241), 시트2: 노인요양공동생활가정시설(246)
# 헤더가 여러 행이므로 skiprows 처리 필요
df3a_raw = xl.parse('시트1 노인요양시설(241)', header=None)
df3b_raw = xl.parse('시트2 노인요양공동생활가정시설(246)', header=None)

print(f"\n[파일 3] xlsx 시트1 (노인요양시설) raw shape: {df3a_raw.shape}")
print(df3a_raw.iloc[0:5, 0:8].to_string())
print(f"\n[파일 3] xlsx 시트2 (공동생활가정) raw shape: {df3b_raw.shape}")
print(df3b_raw.iloc[0:5, 0:8].to_string())

# 실제 데이터는 행3(index=3)부터, 컬럼: 연번(0), 자치구(1), 기관기호(2), 기관명칭(3), ..., 주소(31)
def parse_xlsx_sheet(df_raw, facility_type):
    """xlsx 시트 파싱 - 헤더 스킵 후 시설명+주소 추출"""
    # 행 1이 헤더 (연번, 관할자치구, 장기요양기관기호, 기관명칭, ..., 전화, 기관소재지)
    # 실제 데이터는 행 3(0-indexed)부터
    # 컬럼 위치 확인
    header_row = None
    for i in range(min(5, len(df_raw))):
        row_vals = df_raw.iloc[i].tolist()
        if '기관명칭' in [str(v) for v in row_vals]:
            header_row = i
            break

    if header_row is None:
        print(f"  헤더 행을 찾지 못함, 컬럼 0~5 값:")
        print(df_raw.iloc[:5, :6].to_string())
        return pd.DataFrame()

    print(f"  헤더 행 index: {header_row}")
    print(f"  헤더 값: {df_raw.iloc[header_row].tolist()}")

    # 헤더 다음 행부터 데이터 (header_row+2 - 세부 헤더 행 1개 더 스킵)
    data_start = header_row + 2
    df_data = df_raw.iloc[data_start:].copy()
    df_data.columns = range(len(df_data.columns))

    # 기관명칭은 컬럼 3, 주소는 컬럼 31 또는 32 (전화=31, 주소=32 확인)
    # 헤더에서 컬럼 위치 찾기
    header_vals = df_raw.iloc[header_row].tolist()
    name_col = None
    addr_col = None
    for ci, v in enumerate(header_vals):
        v_str = str(v)
        if '기관명칭' in v_str:
            name_col = ci
        if '기관소재지' in v_str or '주소' in v_str:
            addr_col = ci

    print(f"  기관명칭 컬럼: {name_col}, 주소 컬럼: {addr_col}")

    if name_col is None:
        print("  기관명칭 컬럼 못 찾음")
        return pd.DataFrame()

    # 빈 행 제거 (기관명칭이 NaN인 행)
    df_data = df_data[df_data[name_col].notna()]
    # '연번' 같은 문자열 행 제거
    df_data = df_data[~df_data[name_col].astype(str).str.contains('기관명칭|연번|합계|계|소계', na=False)]

    result = pd.DataFrame()
    result['시설명'] = df_data[name_col].astype(str).str.strip()
    result['시설주소'] = df_data[addr_col].astype(str).str.strip() if addr_col else ''
    result['시설유형_분류'] = facility_type
    result = result.reset_index(drop=True)

    print(f"  파싱 결과: {len(result)}개 시설")
    if len(result) > 0:
        print(f"  샘플: {result.head(3).to_string()}")

    return result

print("\n[파일 3] 시트1 파싱:")
df3a = parse_xlsx_sheet(df3a_raw, '노인요양시설')

print("\n[파일 3] 시트2 파싱:")
df3b = parse_xlsx_sheet(df3b_raw, '노인요양공동생활가정')

# ── 파일 4: 서울_노인시설_스크랩 (모든 유형)
df4 = pd.read_csv(f"{DATA_DIR}/서울_노인시설_스크랩.csv", encoding='utf-8')
df4['시설유형_분류'] = df4['시설유형']
print(f"\n[파일 4] 스크랩 - 시설유형 분포:")
print(df4['시설유형_분류'].value_counts())

# ──────────────────────────────────────────────────────────────
# STEP 3: 통합 키 생성 및 합집합 계산
# ──────────────────────────────────────────────────────────────
print("\n" + "=" * 80)
print("STEP 3: 시설유형별 합집합 계산")
print("=" * 80)

# 각 파일을 시설유형별로 정리
# 컬럼 통일: 시설명, 시설주소, 시설유형_분류

# 파일1: 재가노인복지시설
src1 = df1[['시설명', '시설주소', '시설유형_분류']].copy()
src1['source'] = '파일1_재가'

# 파일2: 노인의료복지시설
src2 = df2[['시설명', '시설주소', '시설유형_분류']].copy()
src2['source'] = '파일2_의료'

# 파일3a: xlsx 노인요양시설
if len(df3a) > 0:
    src3a = df3a.copy()
    src3a.columns = ['시설명', '시설주소', '시설유형_분류']
    src3a['source'] = '파일3a_xlsx요양시설'
else:
    src3a = pd.DataFrame(columns=['시설명', '시설주소', '시설유형_분류', 'source'])

# 파일3b: xlsx 공동생활가정
if len(df3b) > 0:
    src3b = df3b.copy()
    src3b.columns = ['시설명', '시설주소', '시설유형_분류']
    src3b['source'] = '파일3b_xlsx공동생활'
else:
    src3b = pd.DataFrame(columns=['시설명', '시설주소', '시설유형_분류', 'source'])

# 파일4: 스크랩
src4 = df4[['시설명', '주소', '시설유형_분류']].copy()
src4.columns = ['시설명', '시설주소', '시설유형_분류']
src4['source'] = '파일4_스크랩'

# 전체 합치기
all_data = pd.concat([src1, src2, src3a, src3b, src4], ignore_index=True)
# 정규화 키 생성
all_data['key'] = all_data.apply(
    lambda r: normalize_key(r['시설명'], r['시설주소']), axis=1
)

print(f"\n전체 데이터 통합: {len(all_data)}행")
print(f"시설유형_분류 분포:")
print(all_data['시설유형_분류'].value_counts(dropna=False))

# ──────────────────────────────────────────────────────────────
# STEP 4: 유형별 소스별 개수 및 합집합
# ──────────────────────────────────────────────────────────────
print("\n" + "=" * 80)
print("STEP 4: 유형별 [각 파일 개수, 합집합 개수] 테이블")
print("=" * 80)

sources = ['파일1_재가', '파일2_의료', '파일3a_xlsx요양시설', '파일3b_xlsx공동생활', '파일4_스크랩']
source_labels = ['파일1(재가)', '파일2(의료)', '파일3a(xlsx요양)', '파일3b(xlsx공동)', '파일4(스크랩)']

result_rows = []

for ftype in TARGET_TYPES:
    subset = all_data[all_data['시설유형_분류'] == ftype]

    counts_by_src = {}
    for src in sources:
        cnt = len(subset[subset['source'] == src])
        counts_by_src[src] = cnt

    # 합집합: 중복 제거
    union_keys = subset['key'].dropna().unique()
    union_count = len(union_keys)

    # 중복 상세
    total_before_dedup = len(subset)
    duplicates = total_before_dedup - union_count

    row = {
        '시설유형': ftype,
        '파일1(재가)': counts_by_src['파일1_재가'],
        '파일2(의료)': counts_by_src['파일2_의료'],
        '파일3a(xlsx요양)': counts_by_src['파일3a_xlsx요양시설'],
        '파일3b(xlsx공동)': counts_by_src['파일3b_xlsx공동생활'],
        '파일4(스크랩)': counts_by_src['파일4_스크랩'],
        '합계(중복포함)': total_before_dedup,
        '합집합(중복제거)': union_count,
        '제거된중복': duplicates,
    }
    result_rows.append(row)

result_df = pd.DataFrame(result_rows)
result_df = result_df.set_index('시설유형')
print(result_df.to_string())

# ──────────────────────────────────────────────────────────────
# STEP 5: 검증 - 급여종류별 파일에서 서울 데이터
# ──────────────────────────────────────────────────────────────
print("\n" + "=" * 80)
print("STEP 5: 검증용 파일 (시·군·구별_급여종류별) 서울 집계")
print("=" * 80)

df5 = pd.read_csv(
    f"{DATA_DIR}/시·군·구별_급여종류별_장기요양기관_현황_20260509050933.csv",
    encoding='cp949'
)

# 헤더가 3행: 0=대분류, 1=중분류, 2=세분류 (기관수/정원)
# 실제 데이터는 3번째 행(index=3)부터
# 컬럼 구조: 시군구별(1), 시군구별(2), 방문요양(기관수), 방문목욕(기관수), ..., 노인요양시설(기관수/정원), 노인요양공동생활가정(기관수/정원)
# 검증용 파일에는 요양병원이 없을 것 (장기요양기관 현황이므로)

# 헤더 행 파싱
row0 = df5.iloc[0].tolist()  # 대분류
row1 = df5.iloc[1].tolist()  # 중분류
row2 = df5.iloc[2].tolist()  # 기관수/정원

print("\n검증 파일 헤더:")
for i, (r0, r1, r2) in enumerate(zip(row0, row1, row2)):
    print(f"  col{i}: {r0} / {r1} / {r2}")

# 서울 데이터만 필터 (행 3~27이 서울)
seoul_data = df5[df5['시·군·구별(1)'] == '서울'].copy()
print(f"\n서울 데이터 행 수: {len(seoul_data)}")

# 컬럼 매핑 (헤더 3행 기반)
# 방문요양 기관수: '2024' (col2 = 방문요양, row2 = 기관수)
# 주야간보호 기관수: '2024.3' 또는 '2024.11' (재가노인 또는 재가장기요양)
# 노인요양시설 기관수: '2024.16'
# 노인요양공동생활가정 기관수: '2024.18'

# 실제 컬럼명 확인
print("\ndf5 컬럼 구조 (row0/row1/row2 조합):")
for col in df5.columns:
    val0 = df5.iloc[0][col]
    val1 = df5.iloc[1][col]
    val2 = df5.iloc[2][col]
    print(f"  [{col}]: {val0} | {val1} | {val2}")

# 서울 구별 합산
# 각 유형별 기관수 컬럼 파악
# 방문요양 기관수: col '2024' (재가노인복지시설 방문요양 기관수)
# 주야간보호 기관수: '2024.3' (재가노인복지시설) + '2024.11' (재가장기요양기관) - 이중 포함 주의
# 노인요양시설 기관수: '2024.16'
# 노인요양공동생활가정 기관수: '2024.18'

# 재가노인복지시설 vs 재가장기요양기관: 중복 가능
# 안전하게 최대값(OR 기준) 또는 각각 합산 후 비교

def safe_sum(series):
    return pd.to_numeric(series, errors='coerce').fillna(0).astype(int).sum()

# 각 유형 집계
verify = {}

# 방문요양: '2024' (재가노인복지시설), '2024.8' (재가장기요양)
방문요양_재가사회복지 = safe_sum(seoul_data['2024'])
방문요양_재가장기요양 = safe_sum(seoul_data['2024.8'])
verify['방문요양'] = {
    '재가사회복지시설_기관수': int(방문요양_재가사회복지),
    '재가장기요양기관_기관수': int(방문요양_재가장기요양),
    '(참고)max합': int(max(방문요양_재가사회복지, 방문요양_재가장기요양)),
}

# 주야간보호: '2024.3' (재가노인복지시설), '2024.11' (재가장기요양기관)
주야간_재가사회복지 = safe_sum(seoul_data['2024.3'])
주야간_재가장기요양 = safe_sum(seoul_data['2024.11'])
verify['주야간보호'] = {
    '재가사회복지시설_기관수': int(주야간_재가사회복지),
    '재가장기요양기관_기관수': int(주야간_재가장기요양),
    '(참고)max합': int(max(주야간_재가사회복지, 주야간_재가장기요양)),
}

# 노인요양시설: '2024.16'
노인요양시설_cnt = safe_sum(seoul_data['2024.16'])
verify['노인요양시설'] = {
    '노인요양시설_기관수': int(노인요양시설_cnt),
}

# 노인요양공동생활가정: '2024.18'
공동생활_cnt = safe_sum(seoul_data['2024.18'])
verify['노인요양공동생활가정'] = {
    '공동생활가정_기관수': int(공동생활_cnt),
}

# 요양병원: 이 파일에는 없음 (장기요양기관 현황, 의료기관 아님)
verify['요양병원'] = {'참고': '장기요양기관 현황에 포함 안됨 (의료기관)'}

print("\n검증 파일 - 서울 유형별 기관수:")
for k, v in verify.items():
    print(f"  {k}: {v}")

# ──────────────────────────────────────────────────────────────
# STEP 6: 최종 결과 비교 테이블
# ──────────────────────────────────────────────────────────────
print("\n" + "=" * 80)
print("STEP 6: 최종 결과 (합집합) vs 검증 파일 비교")
print("=" * 80)

print("\n■ 시설유형별 소스별 개수 및 합집합:")
print(result_df.to_string())

print("\n■ 검증 파일 기준 (서울, 2024 기준):")
verify_summary = {
    '방문요양': f"재가사회복지={verify['방문요양']['재가사회복지시설_기관수']}, 재가장기요양={verify['방문요양']['재가장기요양기관_기관수']}",
    '주야간보호': f"재가사회복지={verify['주야간보호']['재가사회복지시설_기관수']}, 재가장기요양={verify['주야간보호']['재가장기요양기관_기관수']}",
    '노인요양시설': f"기관수={verify['노인요양시설']['노인요양시설_기관수']}",
    '노인요양공동생활가정': f"기관수={verify['노인요양공동생활가정']['공동생활가정_기관수']}",
    '요양병원': "검증파일에 미포함 (의료기관)",
}
for k, v in verify_summary.items():
    our_count = result_df.loc[k, '합집합(중복제거)'] if k in result_df.index else 'N/A'
    print(f"  {k}: 우리결과={our_count}  /  검증={v}")

# 파일 1에서 분류 안된 항목 상세 확인
print("\n" + "=" * 80)
print("STEP 7: 파일1 분류 안된 시설 상세 (주야간보호/방문요양 외 재가시설)")
print("=" * 80)
unclassified_df = df1[df1['시설유형_분류'].isna()].copy()
print(f"분류 안된 시설 수: {len(unclassified_df)}")
if len(unclassified_df) > 0:
    print(unclassified_df[['시설명', '시설주소']].head(30).to_string())
