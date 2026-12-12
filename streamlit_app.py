from datetime import date

import requests
import streamlit as st

BASE = "http://127.0.0.1:5000"
st.set_page_config(page_title="정산 노트 · Azure", page_icon="🧾")
st.title("영수증 대시보드")
st.caption(
    "이 화면은 인식할 파일을 Azure로 보냅니다. 로컬 OCR이 필요하면 정산 노트를 사용하세요."
)


def call(method, url, **kwargs):
    try:
        response = requests.request(method, BASE + url, timeout=(3, 110), **kwargs)
        result = response.json()
        if response.ok:
            return result
        st.error(result.get("error", "요청에 실패했습니다."))
    except (requests.RequestException, ValueError):
        st.error("로컬 API에 연결하지 못했습니다. app.py 실행 상태를 확인하세요.")
    return None


with st.form("azure"):
    upload = st.file_uploader("영수증 한 장", type=["jpg", "jpeg", "png", "pdf"])
    send = st.form_submit_button("Azure로 보내고 저장")
    if send and upload:
        result = call(
            "POST",
            "/upload",
            files={"file": ("receipt", upload.getvalue(), upload.type)},
        )
        if result:
            st.success("영수증 한 건을 저장했습니다.")
            st.json(result)
    elif send:
        st.info("파일을 선택해 주세요.")

st.subheader("월별 보고서")
today = date.today()
a, b = st.columns(2)
year = a.number_input("연도", min_value=1900, max_value=9999, value=today.year)
month = b.selectbox("월", range(1, 13), index=today.month - 1)
if st.button("보고서 조회"):
    data = call("GET", "/report", params={"month": f"{month:02d}", "year": str(year)})
    if data and data["details"]:
        st.metric("합계 · 동일 통화 기준", f"{data['total_expense']:,.2f}")
        st.bar_chart(data["expense_by_merchant"])
        st.dataframe(data["details"])
    elif data:
        st.info("이 달에 저장한 거래가 없습니다.")
