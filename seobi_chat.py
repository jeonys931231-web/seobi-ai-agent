import streamlit as st
import google.generativeai as genai
import gspread
from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build
import json
from datetime import datetime, timedelta
import pytz
import re

# --- [1. 초기 세팅] ---
st.set_page_config(page_title="서비 V4.6", layout="wide")

# 🚨 [새로 추가된 보안 로그인 게이트] 🚨
if "authenticated" not in st.session_state:
    st.session_state.authenticated = False

def check_password():
    # 사용자가 입력한 비밀번호와 금고(secrets)의 비밀번호 비교
    if st.session_state.password == st.secrets["APP_PASSWORD"]:
        st.session_state.authenticated = True
        del st.session_state.password  # 인증 성공 후 메모리에서 비밀번호 삭제 (보안 강화)
    else:
        st.error("❌ 비밀번호가 틀렸습니다. 다시 입력해 주세요.")

# 인증되지 않은 사용자에게는 로그인 창만 보여주고 앱을 멈춤(stop)
if not st.session_state.authenticated:
    st.title("🔒 나만의 비서 서비(Seobi) 출입 통제소")
    st.text_input("암호를 입력해야 서비를 깨울 수 있습니다.", type="password", key="password", on_change=check_password)
    st.stop() # 🚨 중요: 여기서 코드를 멈춰버리기 때문에 비밀번호를 모르면 아래 로직(시트 연결 등)은 절대 실행되지 않습니다!

# --- [인증 통과 시 보여질 진짜 화면] ---
st.title("🤖 라이프 트래커 통합 비서, 서비(Seobi) v4.6")

API_KEY = st.secrets["GEMINI_API_KEY"]
genai.configure(api_key=API_KEY.strip(), transport='rest')
creds_info = st.secrets["gcp_service_account"]
scopes = ["https://www.googleapis.com/auth/spreadsheets", "https://www.googleapis.com/auth/drive", "https://www.googleapis.com/auth/calendar"]
credentials = Credentials.from_service_account_info(creds_info, scopes=scopes)

gc = gspread.authorize(credentials)
calendar_service = build('calendar', 'v3', credentials=credentials)
CALENDAR_ID = st.secrets.get("CALENDAR_ID", "jeonys931231@gmail.com")

# 시트 열기
# [완벽하게 구조화된 시트 연결 로직 (Key 방식 적용)]
try:
    memory_key = st.secrets["SPREADSHEET_ID"]
    sh_memory = gc.open_by_key(memory_key) # 🚨 URL 대신 KEY로 엽니다!
    worksheet_memory = sh_memory.sheet1
except Exception as e:
    st.error(f"🚨 Seobi_Memory 시트를 찾을 수 없습니다. secrets.toml 확인 요망: {e}")
    st.stop()

try:
    life_tracker_key = st.secrets["SPREADSHEET_ID2"]
    sh_life = gc.open_by_key(life_tracker_key) # 🚨 URL 대신 KEY로 엽니다!
except Exception as e:
    st.error(f"🚨 MrMoo_LifeTracker 시트를 찾을 수 없습니다. secrets.toml 확인 요망: {e}")
    st.stop()

# --- [2. 행동 및 검색 도구 정의] ---
# (기존 add_calendar_event, search_memory 함수는 그대로 유지됩니다)

def add_calendar_event(title, start_time, duration_minutes=60, description=""):
    try:
        start = datetime.fromisoformat(start_time)
        end = start + timedelta(minutes=duration_minutes)
        event = {'summary': title, 'description': description, 'start': {'dateTime': start.isoformat(), 'timeZone': 'Asia/Seoul'}, 'end': {'dateTime': end.isoformat(), 'timeZone': 'Asia/Seoul'}}
        calendar_service.events().insert(calendarId=CALENDAR_ID, body=event).execute()
        return f"✅ '{title}' 일정을 캘린더에 등록했습니다."
    except Exception as e: return f"❌ 일정 등록 실패: {str(e)}"

def search_memory(query):
    try:
        all_rows = worksheet_memory.get_all_values()
        if len(all_rows) <= 1: return "기억이 없습니다."
        matches = [f"[{r[0]}] {r[5]} ({r[2]})" for r in all_rows[1:] if query.lower() in r[4].lower() or query.lower() in r[5].lower()]
        return "\n".join(matches[-10:]) if matches else f"'{query}' 관련 기록을 못 찾았습니다."
    except Exception as e: return f"❌ 검색 오류: {e}"

# 🚨 [수정됨] 덮어쓰기(Overwrite) 및 삭제 기능이 추가된 식단 기록 도구
def record_meal(meal_type: str, menu: str, month: int = 0, day: int = 0, overwrite: bool = False):
    """라이프 트래커 기록. overwrite=True면 기존 내용을 지우고 새로 씁니다."""
    try:
        now = datetime.now(pytz.timezone('Asia/Seoul'))
        target_month = int(month) if month else now.month
        target_day = int(day) if day else now.day
        
        ws_health = sh_life.worksheet("2026년 운동/식단")
        all_values = ws_health.get_all_values()
        
        target_months = [f"{target_month}월", f"{target_month:02d}월"]
        offsets = {"아침": 1, "점심": 2, "저녁": 3, "간식": 4, "운동": 5}
        
        if meal_type not in offsets: 
            return f"❌ 알 수 없는 타입: {meal_type}"
            
        start_row_idx = 0
        for r_idx, row in enumerate(all_values):
            if any(m in str(cell) for cell in row for m in target_months):
                start_row_idx = r_idx
                break
        
        for r_idx in range(start_row_idx, len(all_values)):
            for c_idx, cell_value in enumerate(all_values[r_idx]):
                cell_str = str(cell_value).replace(" ", "")
                if cell_str.startswith(f"{target_day}일/"):
                    target_row = r_idx + 1 + offsets[meal_type]
                    target_col = c_idx + 1
                    
                    existing_val = ""
                    if (r_idx + offsets[meal_type]) < len(all_values) and c_idx < len(all_values[r_idx + offsets[meal_type]]):
                        existing_val = str(all_values[r_idx + offsets[meal_type]][c_idx]).strip()
                    
                    # 💡 핵심 수정 로직: 덮어쓰기 모드 작동
                    if overwrite:
                        new_val = menu # 기존 값을 무시하고 완전히 새로 씀 (menu가 빈칸이면 삭제 효과)
                    else:
                        # 덮어쓰기가 아니면 이어서 쓰되, 기존 값과 똑같은 걸 또 넣으려고 하면 중복 방지
                        if existing_val == menu:
                            return f"✅ 이미 '{menu}'이(가) 기록되어 있습니다."
                        new_val = f"{existing_val}/{menu}" if existing_val else menu
                        
                    ws_health.update_cell(target_row, target_col, new_val)
                    
                    if overwrite and menu == "":
                        return f"✅ {target_month}월 {target_day}일 {meal_type} 기록을 깔끔하게 삭제했습니다."
                    return f"✅ {target_month}월 {target_day}일 {meal_type} 칸에 '{menu}' 반영 완료!"
                    
        return f"⚠️ 시트에서 {target_month}월 구역 내의 '{target_day}일' 칸을 찾지 못했습니다."
    except Exception as e:
        return f"❌ 기록 실패: {str(e)}"

# 🚨 [철벽 방어] 날짜 자동 계산 탑재
def update_weight_record(weight: float, month: int = 0, day: int = 0):
    """체중 업데이트. AI가 month, day를 생략하면 무조건 '오늘'로 자동 처리됩니다."""
    try:
        now = datetime.now(pytz.timezone('Asia/Seoul'))
        target_month = int(month) if month else now.month
        target_day = int(day) if day else now.day
        
        ws_health = sh_life.worksheet("2026년 운동/식단")
        all_values = ws_health.get_all_values()
        
        target_months = [f"{target_month}월", f"{target_month:02d}월"]
        new_value = f"{target_day}일 / {weight}kg"
        
        start_row_idx = 0
        for r_idx, row in enumerate(all_values):
            if any(m in str(cell) for cell in row for m in target_months):
                start_row_idx = r_idx
                break
                
        for r_idx in range(start_row_idx, len(all_values)):
            for c_idx, cell_value in enumerate(all_values[r_idx]):
                cell_str = str(cell_value).replace(" ", "")
                if cell_str.startswith(f"{target_day}일/"):
                    ws_health.update_cell(r_idx + 1, c_idx + 1, new_value)
                    return f"✅ {target_month}월 {target_day}일 체중을 {weight}kg로 업데이트했습니다."
        
        return f"⚠️ 시트에서 {target_month}월 구역 내의 '{target_day}일' 칸을 찾지 못했습니다."
    except Exception as e:
        return f"❌ 체중 수정 실패: {str(e)}"

# --- [3. 서비의 뇌 구성] ---
tools = [add_calendar_event, search_memory, record_meal, update_weight_record]
now_seoul = datetime.now(pytz.timezone('Asia/Seoul')).strftime('%Y-%m-%d %H:%M:%S')

core_memory = f"""
1. 기본 정보:
* 이름: 전용성(닉네임: 음매)
* 직책 및 소속: 마케팅 기획자 (에이블 코퍼레이션)
* 생년월일: (예: 1993년 12월 31일)

2. 업무 관련 정보:
* 주요 업무 시간: (오전 9시 30분 ~ 오후 6시 30분)
* 선호하는 업무 스타일: 집중해서 혼자 일하는 것을 선호

3. 개인적인 선호도 및 습관:
* 아침 루틴: 찬물세수, 찬물 드링크, 가벼운 운동, 씻고 준비한 뒤 출근 전까지 Book Reading
* 여가 시간 활동: 독서, 운동, 산책
* 좋아하는 것: 방탈출, 게임 개발, 게임 유튜브 운영, 에스파 카리나, 에스파 윈터
* 싫어하는 것/피하고 싶은 것: 연근 조림, 무시 당하는 것
* 스트레스 해소법: 모름

4. 알림 및 정보 수신 선호:
* 주기적으로 받고 싶은 정보: 날씨, 마케팅 시장 동향, 게임 뉴스

너는 음매님의 전속 비서 '서비'야. 
사용자는 야탑동 매화마을에 거주하고 정자역으로 통근하는 마케팅 기획자야.

[중요 행동 지침 - 절대 준수]
1. 식단/운동 기록: `record_meal(meal_type, menu, month, day, overwrite)` 호출. 
   - 기본적으로는 뒤에 이어서 기록해 (overwrite=False). 
   - 단, 사용자가 "잘못 적었어", "수정해줘", "이걸로 바꿔", "다 지워"라고 지시하면 반드시 `overwrite=True`를 넘겨서 기존 내용을 덮어써. 아예 삭제하라고 하면 menu="" 에 overwrite=True를 넘겨.
   - 날짜를 생략하면 무조건 '오늘' 처리되니까 오늘 일에는 날짜 변수를 넣지 마.
2. 체중 수정: "몸무게가 80야" -> `update_weight_record(weight=80)` 호출.
3. 정보 검색: 과거를 물어보면 무조건 `search_memory`를 써서 확인 후 대답해.
4. 일정 등록: 일정 관련은 `add_calendar_event`를 사용해.
5. 현재 시간: {now_seoul}
"""

models = [m.name for m in genai.list_models() if 'generateContent' in m.supported_generation_methods]
target_model = next((m for m in models if '1.5-flash' in m), models[0])

model = genai.GenerativeModel(
    model_name=target_model,
    system_instruction=core_memory,
    tools=tools
)
ext_model = genai.GenerativeModel(model_name=target_model)

# --- [4. 데이터 저장 및 채팅 루프 (기존 로직 보존)] ---

def analyze_and_save_memory(user_msg, ai_msg):
    try:
        extraction_prompt = f"""대화 내용: "{user_msg}" 분석 후 JSON만 출력: {{"intent": "", "entities": "", "summary": "", "category": ""}}"""
        res = ext_model.generate_content(extraction_prompt)
        raw_text = res.text.replace('```json', '').replace('```', '').strip()
        ext_data = json.loads(raw_text)
    except:
        ext_data = {"intent": "-", "entities": "-", "summary": "-", "category": "-"}

    timestamp = datetime.now(pytz.timezone('Asia/Seoul')).strftime('%Y-%m-%d %H:%M:%S')
    
    # [수정됨] 모든 데이터를 안전하게 문자열로 변환하여 저장
    safe_row = [
        timestamp, "User", user_msg, 
        str(ext_data.get('intent', '-')), 
        str(ext_data.get('entities', '-')), 
        str(ext_data.get('summary', '-')), 
        str(ext_data.get('category', '-'))
    ]

    try:
        worksheet_memory.append_row(safe_row)
        worksheet_memory.append_row([timestamp, "Seobi", ai_msg, "-", "-", "-", "-"])
    except Exception as e:
        st.error(f"⚠️ 저장 중 오류: {e}")

if "chat" not in st.session_state:
    st.session_state.chat = model.start_chat(history=[], enable_automatic_function_calling=True)

if "messages" not in st.session_state:
    st.session_state.messages = []

for msg in st.session_state.messages:
    with st.chat_message(msg["role"]): st.markdown(msg["content"])

if prompt := st.chat_input("식단 기록이나 체중 수정을 서비에게 시켜보세요!"):
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"): st.markdown(prompt)

    with st.chat_message("model"):
        with st.spinner("서비가 데이터 타워를 업데이트 중입니다..."):
            response = st.session_state.chat.send_message(prompt)
            st.markdown(response.text)
            st.session_state.messages.append({"role": "model", "content": response.text})

    with st.spinner("기억 동기화 중..."):
        analyze_and_save_memory(prompt, response.text)