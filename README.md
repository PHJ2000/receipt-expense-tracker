# receipt-expense-tracker

## 신청 준비용 영수증 검토

Linux에서 `uv`와 `curl`을 준비한 뒤 아래 명령으로 실행합니다.

```sh
./setup_review.sh
.venv/bin/python review_app.py
```

브라우저에서 http://127.0.0.1:5087 을 열고 **가상 영수증으로 체험**을 선택하면 예시 이미지도 실제 OCR을 거칩니다. JPG/PNG를 직접 올릴 수도 있습니다. 한국어·영어 문자인식은 로컬 Tesseract에서 실행됩니다. 원본 대조 화면에서 가맹점, 거래일, 금액과 선택 항목인 승인번호를 수정하고 확정하면 CSV로 내보낼 수 있습니다. 미인식 항목은 직접 입력하며 동일 파일은 기존 기록으로 연결합니다. 다른 사진으로 찍은 동일 거래는 사람이 확인해야 합니다.

이 화면의 확정은 사용자 검토 완료를 뜻합니다. 세무기관 전송·발급은 별도 절차입니다. 데이터와 대조용 이미지는 `.local-review/review.sqlite3`에 보관하며 기존 지출 대시보드와 별도로 실행합니다. 검증은 `.venv/bin/python -m unittest test_review`로 실행합니다.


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

### 지출대장 대조

검토 화면에서 영수증을 확정한 뒤 **지출대장 대조**에서 UTF-8 CSV를 올립니다. 필수 열은 가맹점, 거래일(YYYY-MM-DD), 금액(원)이며 승인번호는 선택입니다. 예시 대장에는 가상 영수증과 같은 거래 두 줄이 있습니다. 영수증 한 장을 확정한 뒤 예시 대장을 올리면 두 후보를 확인하고 한 행에만 연결할 수 있습니다.

같은 날·같은 가맹점 안에서 승인번호가 일대일로 일치하는 거래를 먼저 연결하고 금액을 비교합니다. 그다음 금액이 양쪽에서 유일한 거래를 연결합니다. 양쪽에 승인번호가 있는데 서로 다르면 후보에서 제외합니다. 금액만 다른 후보나 여러 행에 걸친 후보는 원본을 검토한 뒤 수동으로 연결합니다. 한 대장 안에서 한 영수증은 한 행에만 배정됩니다. 수동 연결 해제와 같은 파일 재업로드를 지원하며 결과 CSV에는 대장 금액, 연결한 영수증 금액, 차액이 포함됩니다. 다른 대장은 별도 대조 단위입니다.

검증: `.venv/bin/python -m unittest test_review test_ledger`.
