import streamlit as st
import pandas as pd
import numpy as np
import re
import io
import json
from datetime import datetime

# ---------------------------------------------------------
# 0. 外部ライブラリ（Plotly & Google GenAI）の安全インポート
# ---------------------------------------------------------
try:
    import plotly.express as px
    HAS_PLOTLY = True
except ImportError:
    HAS_PLOTLY = False

try:
    import google.generativeai as genai
    HAS_GEMINI = True
except ImportError:
    HAS_GEMINI = False

# ---------------------------------------------------------
# 1. ページ基本設定 & カスタムCSS
# ---------------------------------------------------------
st.set_page_config(
    page_title="高度家計簿 & NISA資産管理ダッシュボード",
    page_icon="💰",
    layout="wide",
    initial_sidebar_state="expanded"
)

st.markdown("""
<style>
    .main .block-container {
        padding-top: 1.5rem;
        padding-bottom: 2rem;
        padding-left: 1rem;
        padding-right: 1rem;
    }
    .stButton>button {
        width: 100%;
        border-radius: 8px;
        font-weight: bold;
    }
</style>
""", unsafe_allow_html=True)

st.title("💰 高度家計簿 & NISA資産管理ダッシュボード")

# セッション状態の初期化
if 'manual_data' not in st.session_state:
    st.session_state.manual_data = pd.DataFrame(columns=['日付', '事柄', '値段', '現金', '交通系IC', '銀行', '合計', 'カテゴリ', '支払方法', 'NISA対象'])

if 'last_added_hash' not in st.session_state:
    st.session_state.last_added_hash = ""

if 'api_key_input' not in st.session_state:
    st.session_state.api_key_input = ""

if 'category_cache' not in st.session_state:
    st.session_state.category_cache = {}

if 'gemini_category_disabled' not in st.session_state:
    st.session_state.gemini_category_disabled = False

if 'gemini_category_notice_shown' not in st.session_state:
    st.session_state.gemini_category_notice_shown = False

# ---------------------------------------------------------
# 2. サイドバー：API設定 & ユーザーカスタマイズルール
# ---------------------------------------------------------
st.sidebar.header("🔑 Gemini API 設定")

entered_api_key = st.sidebar.text_input(
    "Gemini API Key", 
    type="password", 
    value=st.session_state.api_key_input, 
    help="AI自動分類・分析・自然言語パースに使用します",
    key="api_key_widget"
)

if entered_api_key != st.session_state.api_key_input:
    st.session_state.api_key_input = entered_api_key

ai_enabled = False
current_key = st.session_state.api_key_input.strip()
if current_key:
    if len(current_key) > 10:
        if HAS_GEMINI:
            try:
                genai.configure(api_key=current_key)
                ai_enabled = True
                st.sidebar.success("✅ APIキー設定完了（AI機能が有効です）")
            except Exception as e:
                st.sidebar.error(f"API初期化エラー: {e}")
        else:
            st.sidebar.warning("⚠️ google-generativeai ライブラリがインストールされていません。pip install google-generativeai を実行してください。")
    else:
        st.sidebar.warning("⚠️ キーの形式を確認してください。")
else:
    st.sidebar.info("💡 サイドバーにGemini APIキーを入力すると、AIによる高度なテキスト自動解析が有効になります。")

with st.sidebar.expander("❓ Gemini APIキーの取得手順"):
    st.markdown("""
    1. [Google AI Studio](https://aistudio.google.com/) にアクセスします。
    2. Googleアカウントでログインし **「Get API key」** を選択。
    3. キーを作成して上の入力欄に貼り付けてください。
    """)

st.sidebar.markdown("---")
st.sidebar.header("⚙️ 決済手段のマッピング設定")
paypay_mapping = st.sidebar.selectbox("PayPay/コード決済の分類先", ["現金", "交通系IC", "銀行"], index=0)
ic_as_cash = st.sidebar.checkbox("交通系ICを『現金』として集計する", value=False)

def remap_method(method_str):
    m = str(method_str).strip()
    if 'paypay' in m.lower() or 'コード決済' in m or 'ペイペイ' in m:
        m = paypay_mapping
    ic_aliases = ['PASMO', 'パスモ', 'Suica', 'スイカ', 'ICOCA', 'イコカ', 'TOICA', 'トイカ', 'manaca', 'マナカ', 'Kitaca', 'キタカ', 'nimoca', 'ニモカ', 'SUGOCA', 'スゴカ', 'はやかけん', 'PiTaPa', 'ピタパ', '交通系IC', '交通系電子マネー', 'ICカード']
    if any(alias.lower() == m.lower() for alias in ic_aliases):
        m = '交通系IC'
    if ic_as_cash and m == '交通系IC':
        m = '現金'
    if m not in ['現金', '交通系IC', '銀行']:
        m = '現金'
    return m

st.sidebar.markdown("---")
st.sidebar.header("📁 ファイル読み込み")

uploaded_files = st.sidebar.file_uploader(
    "家計簿ファイル (CSV / Excel)",
    type=["csv", "xlsx", "xls"],
    accept_multiple_files=True
)

# ---------------------------------------------------------
# 3. 日付正規化・数値変換・補助ロジック
# ---------------------------------------------------------
def normalize_date_str(date_str):
    if pd.isna(date_str):
        return datetime.now().strftime('%Y/%m/%d')
    s = str(date_str).strip().strip('"\'')
    m = re.match(r'^(\d{4})(\d{2})(\d{2})$', s)
    if m:
        return f"{m.group(1)}/{m.group(2)}/{m.group(3)}"
    m = re.match(r'^(?:令和|R)(\d{1,2})[/.年-](\d{1,2})[/.月-](\d{1,2})日?$', s, re.IGNORECASE)
    if m:
        y = int(m.group(1)) + 2018
        return f"{y}/{int(m.group(2)):02d}/{int(m.group(3)):02d}"
    m = re.match(r'^(\d{4})[/.年-](\d{1,2})[/.月-](\d{1,2})日?$', s)
    if m:
        return f"{m.group(1)}/{int(m.group(2)):02d}/{int(m.group(3)):02d}"
    m = re.match(r'^(\d{1,2})[/.](\d{1,2})$', s)
    if m:
        return f"{datetime.now().year}/{int(m.group(1)):02d}/{int(m.group(2)):02d}"
    s_clean = s.replace('年', '/').replace('月', '/').replace('日', '')
    try:
        dt = pd.to_datetime(s_clean, errors='coerce')
        if not pd.isna(dt):
            return dt.strftime('%Y/%m/%d')
    except:
        pass
    return s

def clean_num(val):
    if pd.isna(val):
        return 0.0
    s = str(val).strip()
    # 数式やセル参照（=200+100...）が入っている場合の簡易計算または数値抽出
    if s.startswith('='):
        try:
            # 安全な範囲で数式内の数値を評価
            s_eval = s.replace('=', '').replace('(', '').replace(')', '')
            # 単純な加算・減算表現をパース
            parts = re.findall(r'([+-]?\d+(?:\.\d+)?)', s_eval)
            if parts:
                return float(sum(float(p) for p in parts))
        except:
            pass
    s = s.translate(str.maketrans('０１２３４５６７８９，．ー￥￥', '0123456789,.-¥¥'))
    s = s.replace(',', '').replace('円', '').replace('￥', '').replace('\\', '').replace('▲', '-')
    s_num = re.sub(r'[^\d.\-]', '', s)
    try:
        return float(s_num) if s_num else 0.0
    except:
        return 0.0

def auto_categorize_local(description):
    desc = str(description).lower()
    category_keywords = [
        ('口座間振替', ['チャージ', '引き落とし', '振替', '入金移動', '資金移動', '口座移動']),
        ('資産運用・NISA', ['nisa', 'ニーサ', '投資信託', '投信', '株式', 'オルカン', 's&p', 'sp500', '積立', '積み立て', '証券', 'ファンド', '先進国債券', 'e投資', '買付', 'iDeCo', 'ideco']),
        ('住居費', ['家賃', '賃料', '住宅', '管理費', '共益費', '更新料', '敷金', '礼金', '不動産']),
        ('食費', ['スーパー', 'コンビニ', 'セブン', 'ローソン', 'ファミマ', 'ファミリーマート', 'イオン', '食費', '食品', '食材', 'カフェ', 'スタバ', 'ドトール', 'マクドナルド', 'モス', '飲食', '弁当', '惣菜', 'ラーメン', 'パフェ', 'ケーキ', 'パン', '寿司', '外食', '酒', 'おかし', 'お菓子', 'アイス']),
        ('光熱・通信費', ['電気', 'ガス', '水道', '電力', '通信', 'docomo', 'ドコモ', 'au', 'softbank', 'ソフトバンク', '楽天モバイル', 'nhk', 'ネット', 'wi-fi', 'wifi', 'インターネット', '携帯', 'スマホ', '電話']),
        ('交通費・車両費', ['電車', '鉄道', '地下鉄', '新幹線', 'バス', 'suica', 'pasmo', 'icoca', 'toica', 'manaca', 'kitaca', 'nimoca', 'sugoca', 'はやかけん', 'pitapa', 'jr', 'タクシー', 'タクシー', 'ガソリン', 'etc', '高速', 'バイク', '駐車場', '駐輪場', 'ロッカー', '定期券', '交通']),
        ('医療費', ['病院', '医院', 'クリニック', '歯科', '歯医者', '薬局', 'ドラッグストア', '薬', '医療', '診察', '検査']),
        ('教育費', ['学校', '大学', '塾', '予備校', '授業料', '教材', '参考書', '教育', 'スクール']),
        ('交際費', ['飲み会', '会食', '交際', '贈答', 'プレゼント', '祝儀', '香典', '飲み', '友人']),
        ('娯楽費', ['映画', 'ライブ', 'コンサート', 'ゲーム', '旅行', 'ホテル', 'レジャー', '遊園地', 'カラオケ', '趣味', 'スポーツ', '漫画', '動画配信', '音楽配信']),
        ('衣服・美容費', ['服', '衣類', 'ユニクロ', 'gu', '美容院', '理髪', '散髪', '化粧', 'コスメ', '美容', 'ネイル', 'クリーニング']),
        ('日用品・買い物', ['アマゾン', 'amazon', '楽天', 'ヤフー', 'メルカリ', '雑貨', '日用品', '生活用品', '本', '書籍', 'ヨドバシ', '家電', '家具', 'ホームセンター', '百均', '100均']),
        ('税金・社会保険', ['税', '住民税', '所得税', '年金', '国民健康保険', '社会保険', '保険料']),
        ('収入', ['給与', '給料', '賞与', 'ボーナス', '手当', '振込', '売上', '収入', '貰った', 'もらった', '返金', '還付', '初期']),
    ]
    for category, keywords in category_keywords:
        if any(keyword in desc for keyword in keywords):
            return category
    return 'その他'

def infer_payment_method(description, amount, current_balances=None, previous_balances=None, is_nisa=False):
    desc = str(description)
    if current_balances is not None and previous_balances is not None:
        changes = {key: current_balances[key] - previous_balances[key] for key in ['現金', '交通系IC', '銀行']}
        changed_accounts = [key for key, change in changes.items() if abs(change) > 0.01]
        if abs(amount) < 0.01 and changed_accounts:
            return '口座間振替'
        if len(changed_accounts) > 1:
            return '要確認'
        candidates = [key for key, change in changes.items() if abs(change - amount) < 0.01]
        if len(candidates) == 1:
            return candidates[0]
        if len(changed_accounts) == 1 and abs(changes[changed_accounts[0]] - amount) < 0.01:
            return changed_accounts[0]

    if is_nisa or re.search(r'NISA|積立|積み立て|投資信託|投信|ファンド|買付', desc, re.IGNORECASE):
        return '銀行'
    if re.search(r'paypay|ペイペイ|コード決済', desc, re.IGNORECASE):
        return remap_method('paypay')
    if re.search(r'現金', desc):
        return '現金'
    if re.search(r'交通系IC|PASMO|パスモ|Suica|スイカ', desc, re.IGNORECASE):
        return remap_method('交通系IC')
    if re.search(r'クレジット|カード|口座|銀行|振込', desc):
        return '銀行'
    return '未特定'

def categorize_with_gemini(descriptions):
    if not ai_enabled or not HAS_GEMINI or not descriptions or st.session_state.gemini_category_disabled:
        return {}
    descriptions = [str(item) for item in descriptions if str(item) not in st.session_state.category_cache]
    if not descriptions:
        return dict(st.session_state.category_cache)
    try:
        model = genai.GenerativeModel("gemini-3.6-flash")
        categories = '食費、日用品・買い物、光熱・通信費、交通費・車両費、住居費、医療費、交際費、娯楽費、教育費、衣服・美容費、税金・社会保険、資産運用・NISA、収入、口座間振替、その他'
        prompt = f"""
家計簿の摘要一覧を分類してください。各摘要に必ず1つカテゴリを割り当て、未分類や空欄は使わないでください。
カテゴリ候補: {categories}
「チャージ」「引き落とし」など値段0の口座移動は「口座間振替」にしてください。
NISA、積立、投資信託、証券、ファンドは「資産運用・NISA」にしてください。
JSONオブジェクトだけを返してください。キーは入力摘要、値はカテゴリです。

摘要一覧:
{json.dumps(list(descriptions), ensure_ascii=False)}
"""
        response = model.generate_content(prompt)
        text_res = re.sub(r'^```(?:json)?\s*|\s*```$', '', response.text.strip())
        result = json.loads(text_res)
        valid_categories = set(categories.split('、'))
        categorized = {
            str(key): str(value) if str(value) in valid_categories else 'その他'
            for key, value in result.items()
        }
        st.session_state.category_cache.update(categorized)
        return dict(st.session_state.category_cache)
    except Exception as error:
        if '429' in str(error) or 'quota' in str(error).lower():
            st.session_state.gemini_category_disabled = True
            if not st.session_state.gemini_category_notice_shown:
                st.warning("⚠️ Geminiの無料利用枠を超えたため、カテゴリ分類は一時的にローカル処理へ切り替えました。")
                st.session_state.gemini_category_notice_shown = True
        else:
            st.warning(f"⚠️ Geminiカテゴリ分類に失敗しました（ローカル分類を使用します）: {error}")
        return {}

# ---------------------------------------------------------
# 4. Gemini AIを活用した高度テキストパース機能（特殊計算フォーマット対応）
# ---------------------------------------------------------
def parse_text_with_gemini(raw_text):
    if not ai_enabled or not HAS_GEMINI:
        return None
    try:
        model = genai.GenerativeModel("gemini-3.6-flash")
        prompt = f"""
以下のテキストは、家計簿の自然文または証券会社テキストです。
このデータを解析し、各行のトランザクションデータを以下のJSON形式の配列（リスト）のみで出力してください。
Markdownのバッククォート（```json ... ```）などの装飾も一切含めず、純粋なJSON文字列だけを返してください。

抽出項目:
- 日付: "YYYY/MM/DD" 形式の文字列（年は現在の2026年などを補完すること）
- 事柄: "初期"、"アイス"などの取引内容や摘要
- 値段: その行のキャッシュフロー（収入なら正数、支出なら負数。例: アイスで100円使ったなら -100。初期設定などで各口座の残高が並んでいる場合は、その行全体の増減額または初期総額）
- 現金: この取引で現金から動いた金額。現金と書かれていない場合は必ず0
- 交通系IC: この取引で交通系ICから動いた金額。PASMO、Suica、ICOCAなどを含む。明示されていない場合は必ず0
- 銀行: この取引で銀行から動いた金額。銀行と書かれていない場合は必ず0
- 合計: 現金、PASMO、銀行の金額の合計
- NISA対象: true または false

入力テキスト:
{raw_text}
"""
        response = model.generate_content(prompt)
        text_res = response.text.strip()
        text_res = re.sub(r'^```json\s*', '', text_res)
        text_res = re.sub(r'^```\s*', '', text_res)
        text_res = re.sub(r'\s*```$', '', text_res)
        
        data_list = json.loads(text_res)
        rows = []
        for item in data_list:
            dt_val = normalize_date_str(item.get('日付', datetime.now().strftime('%Y/%m/%d')))
            desc_val = str(item.get('事柄', '明細'))
            amt_val = float(item.get('値段', 0.0))
            cash_val = float(item.get('現金', 0.0))
            pasmo_val = float(item.get('交通系IC', item.get('PASMO', 0.0)))
            bank_val = float(item.get('銀行', 0.0))
            tot_val = float(item.get('合計', cash_val + pasmo_val + bank_val))
            is_nisa = bool(item.get('NISA対象', False))

            rows.append({
                '日付': pd.to_datetime(dt_val, errors='coerce'),
                '事柄': desc_val,
                '値段': amt_val,
                '現金': cash_val,
                '交通系IC': pasmo_val,
                '銀行': bank_val,
                '合計': tot_val,
                'カテゴリ': auto_categorize_local(desc_val),
                '支払方法': infer_payment_method(desc_val, amt_val, is_nisa=is_nisa),
                'NISA対象': is_nisa
            })
        return rows
    except Exception as e:
        st.warning(f"⚠️ Gemini AIによるパースに失敗しました（ローカルフォールバックを使用します）: {e}")
        return None

# ---------------------------------------------------------
# 5. ローカルパーサー（特殊計算フォーマット対応）
# ---------------------------------------------------------
def parse_text_locally(text_content):
    new_rows = []
    lines = [l.strip() for l in text_content.splitlines() if l.strip()]

    def make_row(date_value, description, amount, method=None, is_nisa=False):
        amount = float(amount)
        cash_value = amount if method == '現金' else 0.0
        pasmo_value = amount if method in ['PASMO', '交通系IC'] else 0.0
        bank_value = amount if method == '銀行' else 0.0
        return {
            '日付': pd.to_datetime(normalize_date_str(date_value), errors='coerce'),
            '事柄': description.strip() or '明細',
            '値段': amount,
            '現金': cash_value,
            '交通系IC': pasmo_value,
            '銀行': bank_value,
            '合計': cash_value + pasmo_value + bank_value,
            'カテゴリ': auto_categorize_local(description),
            '支払方法': method or '未特定',
            'NISA対象': is_nisa
        }

    # 証券会社の縦長明細は、約定日から次の約定日までを1取引として読む。
    if any('受渡金額' in line for line in lines):
        current_date = None
        current_description = None
        waiting_for_amount = False
        for line in lines:
            date_match = re.search(r'(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日', line)
            if date_match:
                current_date = f'{date_match.group(1)}/{date_match.group(2)}/{date_match.group(3)}'
                current_description = None
                continue
            if current_date and current_description is None and line not in {'取引', '買付'} and not re.search(r'^(約定日|受渡金額)', line):
                current_description = line
            if current_date and '受渡金額' in line:
                waiting_for_amount = True
                amount_match = re.search(r'(-?[\d,]+)\s*円?', line)
            elif current_date and waiting_for_amount:
                amount_match = re.search(r'(-?[\d,]+)\s*円?', line)
            else:
                amount_match = None
            if current_date and waiting_for_amount and amount_match:
                amount = -abs(clean_num(amount_match.group(1)))
                new_rows.append(make_row(current_date, current_description or '投資信託買付', amount, '銀行', True))
                current_date = None
                current_description = None
                waiting_for_amount = False
        if new_rows:
            return new_rows

    for line in lines:
        # カンマやタブで区切られた行を想定 (例: 1/1, 初期, 400, 200, 100, 100, =200+100+100)
        parts = re.split(r'[,,\t|]+', line)
        parts = [p.strip() for p in parts if p.strip()]
        
        if len(parts) >= 3:
            dt_val = normalize_date_str(parts[0])
            desc_val = parts[1]
            amt_val = clean_num(parts[2])
            
            cash_val = clean_num(parts[3]) if len(parts) > 3 else 0.0
            pasmo_val = clean_num(parts[4]) if len(parts) > 4 else 0.0
            bank_val = clean_num(parts[5]) if len(parts) > 5 else 0.0
            tot_val = clean_num(parts[6]) if len(parts) > 6 else (cash_val + pasmo_val + bank_val)
            
            is_nisa = True if 'nisa' in desc_val.lower() or '投信' in desc_val else False

            new_rows.append({
                '日付': pd.to_datetime(dt_val, errors='coerce'),
                '事柄': desc_val,
                '値段': amt_val,
                '現金': cash_val,
                '交通系IC': pasmo_val,
                '銀行': bank_val,
                '合計': tot_val,
                'カテゴリ': auto_categorize_local(desc_val),
                '支払方法': infer_payment_method(desc_val, amt_val),
                'NISA対象': is_nisa
            })
        else:
            # 自然文: 「3/05 パフェを現金で550円使った」のような入力。
            date_m = re.search(r'(?:\d{4}\s*[年/-])?\d{1,2}\s*[月/.\-/]\s*\d{1,2}\s*日?', line)
            amt_m = re.search(r'(-?\s*[\d,]+)\s*円', line)
            if not amt_m:
                amt_m = re.search(r'(?<!\d)(-?\s*[\d,]{2,})(?!\d)', line)

            dt_val = normalize_date_str(date_m.group(0)) if date_m else datetime.now().strftime('%Y/%m/%d')
            raw_amount = clean_num(amt_m.group(1)) if amt_m else 0.0
            is_income = bool(re.search(r'入金|給与|収入|受取|もらった|貰った|売上', line))
            amt_val = abs(raw_amount) if is_income else -abs(raw_amount)
            method = None
            if re.search(r'現金', line):
                method = '現金'
            elif re.search(r'PASMO|パスモ|交通系IC|Suica|スイカ', line, re.IGNORECASE):
                method = '交通系IC'
            elif re.search(r'銀行|口座|振込|クレジット|カード', line):
                method = '銀行'
            desc_val = line
            if date_m:
                desc_val = desc_val.replace(date_m.group(0), '', 1)
            if amt_m:
                desc_val = desc_val.replace(amt_m.group(0), '', 1)
            desc_val = re.sub(r'^[\s、,：:]+|[\s、,：:]+$', '', desc_val)
            new_rows.append(make_row(dt_val, desc_val, amt_val, method, auto_categorize_local(desc_val) == '資産運用・NISA'))
    return new_rows

# ---------------------------------------------------------
# 6. ファイル読み込み処理
# ---------------------------------------------------------
def parse_file_robust(uploaded_file):
    file_name = uploaded_file.name.lower()
    if file_name.endswith(('.xlsx', '.xls')):
        try:
            df_pd = pd.read_excel(uploaded_file)
            return process_raw_dataframe(df_pd)
        except Exception as e:
            return None, f"Excel読み込みエラー: {e}"

    bytes_data = uploaded_file.getvalue()
    text = None
    for enc in ['utf-8-sig', 'cp932', 'shift_jis', 'utf-16', 'utf-8']:
        try:
            text = bytes_data.decode(enc)
            break
        except Exception:
            continue
            
    if not text:
        return None, "文字コード判定失敗"

    lines = [l.strip() for l in text.splitlines() if l.strip()]
    if not lines:
        return None, "空のファイルです"

    df_pd = None
    for skip in range(min(20, len(lines))):
        try:
            csv_str = "\n".join(lines[skip:])
            temp_df = pd.read_csv(io.StringIO(csv_str), sep=None, engine='python', dtype=str)
            if len(temp_df.columns) >= 3:
                df_pd = temp_df
                break
        except Exception:
            continue

    if df_pd is None or df_pd.empty:
        try:
            df_pd = pd.read_csv(io.StringIO(text), sep=',', engine='python', dtype=str, on_bad_lines='skip')
        except Exception as e:
            return None, f"CSVパース失敗: {e}"

    return process_raw_dataframe(df_pd)

def process_raw_dataframe(df_pd):
    try:
        cols = list(df_pd.columns)
        # カラム名マッピングの推論
        date_col, amt_col, desc_col, cash_col, ic_col, bank_col, tot_col = None, None, None, None, None, None, None
        for col in cols:
            c = str(col).strip().lower()
            if not date_col and any(k in c for k in ['日', 'date', '時期', '年月日']):
                date_col = col
            elif not amt_col and any(k in c for k in ['値段', '金額', 'キャッシュフロー', 'amount']):
                amt_col = col
            elif not cash_col and '現金' in c:
                cash_col = col
            elif not ic_col and ('pasmo' in c or 'suica' in c or '交通系ic' in c or c == 'ic'):
                ic_col = col
            elif not bank_col and '銀行' in c:
                bank_col = col
            elif not tot_col and '合計' in c:
                tot_col = col
            elif not desc_col and any(k in c for k in ['事柄', '内容', '摘要', '品名']):
                desc_col = col

        if date_col is None: date_col = cols[0]
        if desc_col is None: desc_col = cols[1] if len(cols) > 1 else cols[0]
        if amt_col is None: amt_col = cols[2] if len(cols) > 2 else cols[0]
        # 日本語ヘッダーが文字化けしていても、添付形式の7列を位置で復元する。
        if len(cols) >= 7:
            date_col = date_col or cols[0]
            desc_col = desc_col or cols[1]
            amt_col = amt_col or cols[2]
            cash_col = cash_col or cols[3]
            ic_col = ic_col or cols[4]
            bank_col = bank_col or cols[5]
            tot_col = tot_col or cols[6]

        res = pd.DataFrame()
        res['日付'] = df_pd[date_col].apply(normalize_date_str)
        res['事柄'] = df_pd[desc_col].astype(str) if desc_col else "明細"
        res['値段'] = df_pd[amt_col].apply(clean_num)
        raw_cash = df_pd[cash_col].apply(clean_num) if cash_col and cash_col in df_pd.columns else pd.Series([0.0] * len(df_pd), index=df_pd.index)
        raw_ic = df_pd[ic_col].apply(clean_num) if ic_col and ic_col in df_pd.columns else pd.Series([0.0] * len(df_pd), index=df_pd.index)
        raw_bank = df_pd[bank_col].apply(clean_num) if bank_col and bank_col in df_pd.columns else pd.Series([0.0] * len(df_pd), index=df_pd.index)

        account_columns = ['現金', '交通系IC', '銀行']
        res['現金'] = raw_cash.astype(float).to_numpy()
        res['交通系IC'] = raw_ic.astype(float).to_numpy()
        res['銀行'] = raw_bank.astype(float).to_numpy()

        # CSV 形式は「残高累積表」前提。値段は取引のキャッシュフロー、
        # 現金/交通系IC/銀行/合計は各行の残高そのものを信頼する。
        # 変動額は直前の残高との差分で計算する。
        res['合計'] = res['現金'] + res['交通系IC'] + res['銀行']
        for account in account_columns:
            res[f'{account}変動'] = res[account].diff().fillna(res[account])
        res['NISA対象'] = res['事柄'].apply(lambda x: True if any(k in str(x).lower() for k in ['nisa', '積立', '積み立て', '投資信託', '投信']) else False)

        previous = None
        payment_methods = []
        for _, row in res.iterrows():
            current = {key: row[key] for key in ['現金', '交通系IC', '銀行']}
            payment_methods.append(infer_payment_method(row['事柄'], row['値段'], current, previous, row['NISA対象']))
            previous = current
        res['支払方法'] = payment_methods
        res['カテゴリ'] = res['事柄'].apply(auto_categorize_local)
        if ai_enabled:
            gemini_categories = categorize_with_gemini(res['事柄'].drop_duplicates().tolist())
            res['カテゴリ'] = res['事柄'].map(gemini_categories).fillna(res['カテゴリ'])

        res = res.dropna(subset=['日付']).reset_index(drop=True)
        return res, None
    except Exception as e:
        return None, str(e)

parsed_dfs = []
if uploaded_files:
    for f in uploaded_files:
        df_p, err = parse_file_robust(f)
        if df_p is not None and not df_p.empty:
            parsed_dfs.append(df_p)
            st.sidebar.success(f"📄 {f.name}: {len(df_p)}件 読み込み完了")
        else:
            st.sidebar.error(f"❌ {f.name}: {err or '読み込み失敗'}")

all_list = []
if parsed_dfs:
    all_list.extend(parsed_dfs)
if not st.session_state.manual_data.empty:
    all_list.append(st.session_state.manual_data)

if all_list:
    df_raw = pd.concat(all_list, ignore_index=True)
    for column, default in {'交通系IC': 0.0, 'カテゴリ': 'その他', '支払方法': '未特定', 'NISA対象': False}.items():
        if column not in df_raw.columns:
            df_raw[column] = default
    for account in ['現金', '交通系IC', '銀行']:
        change_column = f'{account}変動'
        if change_column not in df_raw.columns:
            df_raw[change_column] = df_raw[account]
    df_raw['日付'] = pd.to_datetime(df_raw['日付'], errors='coerce')
    df_raw = df_raw.dropna(subset=['日付']).sort_values('日付').reset_index(drop=True)
else:
    df_raw = pd.DataFrame(columns=['日付', '事柄', '値段', '現金', '交通系IC', '銀行', '合計', '現金変動', '交通系IC変動', '銀行変動', 'カテゴリ', '支払方法', 'NISA対象'])

# ---------------------------------------------------------
# 7. メイン画面・タブ構成
# ---------------------------------------------------------
tab1, tab2, tab3, tab4 = st.tabs([
    "📊 収支ダッシュボード", 
    "✍️ 自然言語・一括入力", 
    "🎯 NISA・資産運用管理", 
    "📋 指定フォーマット一覧・出力"
])

# --- TAB 1: 収支ダッシュボード ---
with tab1:
    st.subheader("収支概要")
    
    total_val = df_raw['合計'].iloc[-1] if not df_raw.empty else 0.0
    cash_val = df_raw['現金'].iloc[-1] if not df_raw.empty else 0.0
    pasmo_val = df_raw['交通系IC'].iloc[-1] if not df_raw.empty else 0.0
    bank_val = df_raw['銀行'].iloc[-1] if not df_raw.empty else 0.0

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("総資産残高（合計）", f"¥{total_val:,.0f}")
    c2.metric("現金 残高", f"¥{cash_val:,.0f}")
    c3.metric("交通系IC 残高", f"¥{pasmo_val:,.0f}")
    c4.metric("銀行 残高", f"¥{bank_val:,.0f}")

    if not df_raw.empty:
        monthly_df = df_raw.assign(月=df_raw['日付'].dt.to_period('M').astype(str))
        monthly_cashflow = monthly_df.groupby('月', as_index=False).agg(
            キャッシュフロー=('値段', 'sum'),
            キャッシュイン=('値段', lambda values: values[values > 0].sum()),
            キャッシュアウト=('値段', lambda values: values[values < 0].sum())
        )
        st.subheader("月別キャッシュフロー")
        st.dataframe(monthly_cashflow.style.format({
            'キャッシュフロー': '¥{:,.0f}', 'キャッシュイン': '¥{:,.0f}', 'キャッシュアウト': '¥{:,.0f}'
        }), use_container_width=True, hide_index=True)

        category_monthly = monthly_df.pivot_table(index='月', columns='カテゴリ', values='値段', aggfunc='sum', fill_value=0).reset_index()
        st.subheader("カテゴリ別・月間合計")
        st.dataframe(category_monthly.style.format({column: '¥{:,.0f}' for column in category_monthly.columns if column != '月'}), use_container_width=True, hide_index=True)

    st.markdown("---")
    
    col_l, col_r = st.columns(2)
    with col_l:
        st.subheader("資産推移グラフ")
        if not df_raw.empty and HAS_PLOTLY:
            fig = px.line(df_raw, x='日付', y=['現金', '交通系IC', '銀行', '合計'], title="口座別・総資産残高の推移", markers=True)
            st.plotly_chart(fig, use_container_width=True)
        elif not df_raw.empty:
            st.line_chart(df_raw.set_index('日付')[['現金', '交通系IC', '銀行', '合計']])
        else:
            st.info("データが読み込まれるとグラフが表示されます。")
            
    with col_r:
        st.subheader("AI支出診断・アドバイス")
        if ai_enabled and not df_raw.empty:
            if st.button("🤖 Gemini AIで支出バランスを分析する"):
                with st.spinner("AI分析中..."):
                    try:
                        summary_txt = df_raw[['日付', '事柄', '値段', '合計']].head(50).to_string()
                        model = genai.GenerativeModel("gemini-3.6-flash")
                        prompt = f"以下の家計簿・資産データ（最大50件）を分析し、改善点や支出の傾向について3つのアドバイスを簡潔にまとめてください:\n{summary_txt}"
                        res = model.generate_content(prompt)
                        st.write(res.text)
                    except Exception as e:
                        st.error(f"AI分析中にエラーが発生しました: {e}")
        elif not ai_enabled:
            st.warning("⚠️ サイドバーでGemini APIキーを入力すると、AI支出診断機能が有効になります。")

# --- TAB 2: 自然言語・一括入力 ---
with tab2:
    st.subheader("✍️ 特殊計算フォーマット一括登録（AI自動解釈対応）")
    st.markdown("自然な文章、家計簿の複数行、証券会社の取引明細をそのまま貼り付けてください。")

    default_sample = """3月5日、パフェを現金で550円使った
2026年8月21日に、eMAXIS Slim 米国株式（S&P500）を4万円買い付けました。受渡金額 40,000円
2026年8月5日、eMAXIS Slim 米国株式（S&P500）の受渡金額は30,000円"""

    multi_input = st.text_area(
        "入力テキスト（複数行・コピペ自由）:", 
        height=200,
        value=default_sample
    )

    if st.button("🚀 テキストを一括解析して追加"):
        input_hash = hash(multi_input.strip())
        if input_hash == st.session_state.last_added_hash:
            st.warning("⚠️ このテキストは直前に追加済みです。")
        else:
            new_rows = None
            if ai_enabled:
                with st.spinner("🤖 Gemini AIが特殊フォーマットを高精度解析中..."):
                    new_rows = parse_text_with_gemini(multi_input)
            
            if not new_rows:
                new_rows = parse_text_locally(multi_input)

            valid_rows = [r for r in new_rows if not pd.isna(r['日付'])]
            if valid_rows:
                st.session_state.manual_data = pd.concat([st.session_state.manual_data, pd.DataFrame(valid_rows)], ignore_index=True)
                st.session_state.last_added_hash = input_hash
                st.success(f"✅ {len(valid_rows)} 件のデータを一括追加しました！")
                st.rerun()
            else:
                st.warning("⚠️ 有効なデータを抽出できませんでした。")

# --- TAB 3: NISA・資産運用管理 ---
with tab3:
    st.subheader("🎯 NISA 投資状況 & 枠計算ダッシュボード")
    nisa_df = df_raw[df_raw['NISA対象'] == True] if not df_raw.empty else pd.DataFrame()
    total_nisa = abs(nisa_df['値段'].sum()) if not nisa_df.empty else 0.0
    
    current_year = datetime.now().year
    this_year_nisa = abs(nisa_df[nisa_df['日付'].dt.year == current_year]['値段'].sum()) if not nisa_df.empty else 0.0

    col_n1, col_n2, col_n3 = st.columns(3)
    col_n1.metric("生涯投資合計", f"¥{total_nisa:,.0f}", f"残りの生涯枠: ¥{max(0.0, 18000000.0 - total_nisa):,.0f}")
    col_n2.metric(f"{current_year}年 NISA投資額", f"¥{this_year_nisa:,.0f}")
    col_n3.metric("年間投資可能残枠（最大360万）", f"¥{max(0.0, 3600000.0 - this_year_nisa):,.0f}")

    if not nisa_df.empty:
        st.subheader("ファンド別・複利シミュレーション")
        fund_df = nisa_df.assign(ファンド=nisa_df['事柄'].astype(str)).groupby('ファンド', as_index=False)['値段'].sum()
        fund_df['投資元本'] = fund_df['値段'].abs()
        fund_df = fund_df[['ファンド', '投資元本']]
        fund_df['年利(%)'] = 5.0
        fund_df['毎月積立'] = 0.0
        edited_funds = st.data_editor(
            fund_df,
            hide_index=True,
            use_container_width=True,
            column_config={
                '投資元本': st.column_config.NumberColumn(format='¥%,.0f', disabled=True),
                '年利(%)': st.column_config.NumberColumn(min_value=-100.0, max_value=100.0, step=0.1),
                '毎月積立': st.column_config.NumberColumn(format='¥%,.0f', min_value=0.0, step=1000.0)
            }
        )
        simulation_years = st.slider("将来価値の計算期間（年）", 1, 40, 10, key='nisa_simulation_years')
        monthly_rate = (1 + edited_funds['年利(%)'] / 100) ** (1 / 12) - 1
        months = simulation_years * 12
        edited_funds['将来価値'] = (
            edited_funds['投資元本'] * (1 + edited_funds['年利(%)'] / 100) ** simulation_years
            + edited_funds['毎月積立'] * (((1 + monthly_rate) ** months - 1) / monthly_rate.replace(0, np.nan)).fillna(months)
        )
        st.dataframe(edited_funds[['ファンド', '投資元本', '年利(%)', '毎月積立', '将来価値']].style.format({
            '投資元本': '¥{:,.0f}', '毎月積立': '¥{:,.0f}', '将来価値': '¥{:,.0f}'
        }), use_container_width=True)

    st.markdown("---")
    st.subheader("📅 NISA・投資関連 明細一覧")
    if not nisa_df.empty:
        st.dataframe(nisa_df[['日付', '事柄', '値段', '合計']].style.format({'値段': '¥{:,.0f}', '合計': '¥{:,.0f}'}), use_container_width=True)
    else:
        st.info("NISA・投資対象のデータはまだありません。")

# --- TAB 4: 指定フォーマット一覧・出力 ---
with tab4:
    st.subheader("📋 入力フォーマット一覧（全カラム表示）")
    st.caption("フォーマット：【日付、事柄、値段、現金残高、交通系IC残高、銀行残高、合計、各口座の変動、カテゴリ、支払方法】")

    if not df_raw.empty:
        display_df = df_raw.copy()
        display_df['日付'] = display_df['日付'].dt.strftime('%Y/%m/%d')
        st.dataframe(display_df.style.format({
            '値段': '¥{:,.0f}',
            '現金': '¥{:,.0f}',
            '交通系IC': '¥{:,.0f}',
            '銀行': '¥{:,.0f}',
            '合計': '¥{:,.0f}',
            '現金変動': '¥{:,.0f}',
            '交通系IC変動': '¥{:,.0f}',
            '銀行変動': '¥{:,.0f}'
        }), use_container_width=True, height=450)

        col_ex1, col_ex2 = st.columns(2)
        
        csv_buf = io.StringIO()
        display_df.to_csv(csv_buf, index=False, encoding='utf-8-sig')
        col_ex1.download_button(
            label="📥 CSV出力",
            data=csv_buf.getvalue(),
            file_name=f"kakeibo_custom_{datetime.now().strftime('%Y%m%d')}.csv",
            mime="text/csv"
        )

        excel_buf = io.BytesIO()
        with pd.ExcelWriter(excel_buf, engine='openpyxl') as writer:
            display_df.to_excel(writer, index=False, sheet_name='家計簿')
        col_ex2.download_button(
            label="📥 Excel出力",
            data=excel_buf.getvalue(),
            file_name=f"kakeibo_custom_{datetime.now().strftime('%Y%m%d')}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
    else:
        st.info("データがありません。")