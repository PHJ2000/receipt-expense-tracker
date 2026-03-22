# receipt-expense-tracker

receipt-expense-tracker는 영수증 이미지를 업로드하면 OCR로 정보를 추출하고, SQLite에 저장한 뒤 Flask API와 Streamlit 대시보드로 지출을 확인할 수 있는 프로젝트입니다.

## 프로젝트 소개

사용자가 영수증 파일을 업로드하면 Azure Form Recognizer를 통해 상점명, 거래 날짜, 총액, 품목 정보를 추출합니다.  
추출한 데이터는 SQLite에 저장되며, 월별 지출 내역은 Streamlit 대시보드에서 확인할 수 있습니다.

## 주요 기능

- 영수증 파일 업로드
- Azure Form Recognizer 기반 OCR 처리
- OCR 결과를 SQLite에 저장
- 월별 지출 합계 조회
- 가맹점별 지출 집계
- matplotlib 기반 리포트 이미지 생성
- Streamlit 대시보드 제공

## 실제 API

### `POST /upload`

업로드된 영수증 파일을 OCR 처리하고 DB에 저장합니다.

요청:
- `multipart/form-data`
- 필드명: `file`

응답 예시:

```json
{
  "Merchant Name": "ABC Mart",
  "Transaction Date": "2024-03-01",
  "Total": 29.99,
  "Items": [
    {
      "name": "Item A",
      "price": 9.99
    }
  ]
}
```

### `GET /report?month=MM&year=YYYY`

지정한 월의 지출 데이터를 집계해 반환합니다.

응답 예시:

```json
{
  "total_expense": 320.5,
  "expense_by_merchant": {
    "ABC Mart": 120.5,
    "Coffee Shop": 200.0
  },
  "details": [],
  "report_image": "report_2024_03.png"
}
```

## 기술 스택

- Flask
- Streamlit
- SQLite
- Azure Form Recognizer
- matplotlib
- python-dotenv

## 실행 방법

### 1. 패키지 설치

```bash
pip install -r requirements.txt
```

### 2. 환경 변수 설정

프로젝트 루트에 `.env` 파일을 생성합니다.

```env
AZURE_FORM_RECOGNIZER_ENDPOINT=<your_endpoint>
AZURE_FORM_RECOGNIZER_KEY=<your_key>
```

### 3. Flask 서버 실행

```bash
python app.py
```

기본적으로 Flask 서버는 `http://localhost:5000`에서 실행됩니다.

### 4. Streamlit 대시보드 실행

```bash
streamlit run streamlit_app.py
```

## 프로젝트 구조

```text
app.py            # Flask API
streamlit_app.py  # Streamlit 대시보드
expenses.db       # SQLite DB
requirements.txt
```

## 참고

- API 엔드포인트는 `/upload`, `/report`를 사용합니다.
- 환경 변수 이름은 `AZURE_FORM_RECOGNIZER_KEY`를 사용합니다.
- 업로드 파일은 `./uploads` 경로에 저장되므로 실행 환경에 따라 해당 디렉터리 준비가 필요할 수 있습니다.
