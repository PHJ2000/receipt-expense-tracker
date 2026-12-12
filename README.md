# 정산 노트

영수증을 한 장씩 확인하고 지출대장에서 빠진 증빙을 찾는 개인용 로컬 웹앱입니다. 한글·영문 OCR과 CSV 대조는 PC 안에서 처리합니다.

![샘플 영수증과 확정 금액을 보여 주는 내역 화면](docs/workspace.png)

## 실행

Linux, uv, curl, sha256sum이 필요합니다. 초기 설치 때 Python 패키지와 Tesseract 언어 파일을 받습니다.

```sh
./setup_review.sh
.venv/bin/python review_app.py
```

[정산 노트 열기](http://127.0.0.1:5087)에서 **가상 영수증으로 체험**을 누릅니다. 샘플문구점 8,000원으로 인식되면 원본을 확인하고 **검토 완료 · 확정**을 누릅니다. 예시 데이터도 현재 장부에 저장됩니다. 실자료와 섞지 않으려면 처음부터 별도 폴더를 지정하세요.

```sh
REVIEW_DATA="$HOME/receipt-demo" .venv/bin/python review_app.py
```

- JPG·PNG 한 장을 등록합니다. 전송 전체가 10MiB 이내이고 1,600만 화소 이하인 사진을 사용하세요. 가맹점, 거래일, 원 단위 금액, 선택 항목인 승인번호를 대조합니다. 보관 이미지는 최대 1800×2400의 JPEG 사본입니다. 원본은 별도로 보관하세요.
- 동일 파일은 기존 기록을 엽니다. 같은 날 같은 가맹점에서 금액이나 승인번호가 겹치면 기존 거래를 열어 별도 결제인지 확인해야 합니다. 이 검사는 모든 중복을 찾을 수 없습니다.
- 거래 월·가맹점·승인번호·상태로 조회합니다. 합계와 CSV는 검색 결과 전체 중 확정한 건만 포함합니다. 월 필터는 날짜가 없는 건을 제외합니다. CSV는 UTF-8 BOM이며 승인번호 열은 문자열로 가져오면 앞의 0을 보존할 수 있습니다.
- **내용 정정**으로 사유를 남기면 이전 값과 한국 시각이 이력에 남습니다. 다른 창이 먼저 정정한 내역은 덮어쓰지 않습니다. 정정된 증빙의 수동 연결은 풀리고 대장 조회 시 다시 대조합니다.

## 대장 대조

지출대장 대조에서 [예시 CSV](static/sample-ledger.csv)를 내려받습니다. UTF-8, 최대 5,000행으로 작성합니다. 가맹점·거래일(YYYY-MM-DD)·금액(원)은 필수이고 승인번호는 선택입니다. 예시에는 같은 거래가 두 번 들어 있어 샘플 영수증을 어느 행에 연결할지 고를 수 있습니다.

같은 날·같은 가맹점 안에서 양쪽 승인번호가 다르면 후보에서 제외합니다. 일대일로 일치하는 승인번호를 먼저 연결하고 다음으로 금액이 양쪽에서 유일한 거래를 찾습니다. 금액 차이, 후보가 여러 개인 거래, 증빙 누락을 검토한 뒤 결과 CSV를 받습니다. 한 대장 안에서 한 영수증은 한 행에만 연결됩니다. 수동 연결은 해제할 수 있습니다. 같은 파일을 다시 올리면 기존 대장을 엽니다.

## 보관과 복구

기본 폴더는 `.local-review`입니다. 계정 인증과 파일 암호화가 없는 단일 사용자 도구이므로 개인 PC에서만 실행합니다. DB에는 사진, OCR 텍스트, 대장, 정정 이력이 있습니다. 백업과 CSV 접근 권한을 제한하세요. 이 앱은 증빙 검토용이며 외부 기관에 제출하지 않습니다.

```sh
.venv/bin/python backup.py .local-review/review.sqlite3 backups/november.sqlite3
.venv/bin/python backup.py backups/november.sqlite3 recovery/review.sqlite3
# 기존 앱을 종료한 후 복구본으로 실행
REVIEW_DATA="$PWD/recovery" .venv/bin/python review_app.py
```

백업과 복구 모두 SQLite 일관성 검사를 거쳐 새 파일에만 기록합니다. 기존 파일을 교체하지 않습니다. 업그레이드 전에도 백업을 권합니다. 처음 열 때 기존 영수증에 정정 이력 테이블을 추가합니다.

```sh
.venv/bin/python -m unittest discover -v
```

## 선택 기능 · Azure + Streamlit

별도 대시보드는 사용자가 전송을 누른 사진 또는 PDF를 Azure에 전송합니다. 비용과 개인정보 처리 조건을 확인하고 이용하세요. 오프라인 장부와 데이터가 섞이지 않습니다.

```sh
uv venv --python 3.12 .venv-azure
uv pip install --python .venv-azure/bin/python -r requirements.txt
cp -n .env.example .env
# .env에 AZURE_FORM_RECOGNIZER_ENDPOINT 및 AZURE_FORM_RECOGNIZER_KEY 설정
.venv-azure/bin/python -m unittest azure_checks -v
.venv-azure/bin/python app.py
# 다른 터미널에서
.venv-azure/bin/streamlit run streamlit_app.py --server.address 127.0.0.1
```

API는 127.0.0.1:5000에서 POST /upload (file)와 GET /report?month=01&year=2026을 제공합니다. 한 장에 한 거래, 동일 통화 기준입니다. 기본 저장소는 `.local-azure/expenses.db`입니다. 기존 루트의 expenses.db는 자동으로 가져오지 않습니다. 이전 데이터를 이어 쓰려면 앱 종료 후 백업한 기존 파일을 비어 있는 새 폴더에 복사하고 AZURE_RECEIPT_DATA에 해당 폴더를 지정합니다. Azure 테스트는 모의 응답을 사용합니다.
