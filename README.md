# 정산 노트 1.2

한 달 치 영수증을 모아 결제 내역과 대조하고 프로젝트별 지출 보고서를 만드는 개인용 앱입니다. 한글·영문 문자 인식, 사진 처리, 장부 대조와 내보내기를 PC 안에서 수행합니다.

![확정한 영수증 다섯 건과 분류별 내역](docs/workspace.png)

## 첫 실행

**실행본이 있다면** 압축을 개인 폴더에 모두 풀고 Windows x64에서는 `ReceiptNotes.exe`를, Linux x86-64에서는 `./ReceiptNotes`를 실행하세요. 별도의 Python 설치나 모델 다운로드가 필요 없습니다. 서버 창에 표시된 127.0.0.1 주소를 브라우저에서 열고 사용을 마치면 서버 창에서 Ctrl+C를 누르세요. [실행본 안내](docs/desktop.md)

**소스에서 실행**하려면 Linux에 uv, curl, sha256sum이 필요합니다. 처음 한 번 패키지와 [언어 모델](https://github.com/tesseract-ocr/tessdata_fast/tree/87416418657359cb625c412a48b6e1d6d41c29bd)을 받고 체크섬을 검사합니다.

```sh
./setup_review.sh
.venv/bin/python desk.py
```

브라우저가 자동으로 열리지 않는 환경에서는 `.venv/bin/python desk.py --no-browser --port 5087`로 실행하고 [정산 노트](http://127.0.0.1:5087)를 여세요.

### 샘플로 한 번 정산하기

1. **가상 영수증으로 체험**을 누릅니다. 샘플도 장부에 저장됩니다. 연습용으로만 쓰려면 실행할 때 `--data "연습용 장부"`를 붙이세요.
2. 사진과 대조해 샘플문구점, 2026-11-28, 8,000원을 확인합니다. 사무용품으로 분류하고 프로젝트와 용도를 적은 뒤 **검토 완료 · 확정**을 누르세요.
3. **지출대장 대조**에 [예시 CSV](static/sample-ledger.csv)를 넣습니다. 같은 날 같은 금액이 두 번 있어 수동 확인이 필요합니다. 첫 행에 영수증을 연결하면 나머지 두 행에는 증빙이 없습니다. **전체 결과 CSV**로 확인하세요.
4. **지출 보고서**에서 분류·프로젝트·거래 월별 합계를 보고 엑셀을 받습니다. 승인번호와 용도, 사진은 각각 선택한 경우에만 엑셀이나 ZIP에 들어갑니다.

## 실제 자료로 작업하기

- **등록**에서 JPG·PNG·PDF를 최대 25개 선택합니다. 한 파일에 10MiB, 사진 1,600만 화소, 잠기지 않은 PDF 12쪽까지입니다. 쪽마다 한 거래를 담으세요. 한 파일 처리에 2분이 넘으면 나누거나 사진 해상도를 줄여 주세요. 실패·중지한 파일은 다시 시도할 수 있습니다.
- **검토**에서는 사진을 확대·회전하고 인식 후보와 실제 결제액을 비교합니다. 가맹점, 날짜, 양수 원화 금액은 필수입니다. 환불·부분 취소, 여러 통화, 카드 명세서 한 장에 여러 거래가 섞인 경우 직접 분리하고 확인하세요. OCR은 오독하거나 빈칸을 남길 수 있습니다. QR이나 바코드 해독은 지원하지 않습니다.
- **중복 확인**에서 동일 파일은 기존 기록을 엽니다. 같은 날 같은 가맹점에서 금액 또는 승인번호가 겹치면 별도 거래인지 확인하세요. 중복 감지에는 한계가 있습니다. 장부에 보관하는 이미지는 최대 1,800×2,400의 JPEG 사본이므로 원본은 따로 보관하세요.
- **내용 정정**에는 사유와 이전 값, 변경 시각이 남습니다. 다른 창에서 먼저 바꾼 내역은 보호됩니다. 정정이나 보관 후에는 수동 연결을 다시 확인하세요. 보관함의 거래는 합계와 대조에서 빠집니다. 복원하거나 삭제할 수 있으며 이미 만든 백업이나 내보낸 파일에는 삭제 전 기록이 남을 수 있습니다.
- **확정 내역 CSV**는 현재 검색 조건으로 확정한 전체 거래를 담습니다. 승인번호는 문자열로 불러와야 앞의 0이 보존됩니다. 보고서 조회는 50,000건, 인쇄는 500건, 사진 ZIP은 250장과 사진 합계 256MiB 이내입니다. ZIP의 `SHA256SUMS.txt`로 추출한 파일을 검사할 수 있습니다.

### 카드 내역과 대조

UTF-8 또는 CP949 CSV, 값만 있는 한 시트짜리 XLSX를 준비합니다. 헤더 제외 5,000행, 64열, 파일 10MiB, 엑셀 내부 압축 해제 후 32MiB까지입니다. 매크로, 수식, 오류 셀은 사용할 수 없습니다.

| 열 | 예시 | 메모 |
| --- | --- | --- |
| 가맹점 | 샘플문구점 | 첫 행에서 열 이름을 찾지 못하면 직접 지정 |
| 거래일 | 2026-11-28 | YYYYMMDD, YYYY.MM.DD, YYYY/MM/DD와 엑셀 날짜도 가능 |
| 금액(원) | 8000 | 0보다 큰 원 단위 정수 |
| 승인번호 | 000135 | 선택 사항. 원본에서 텍스트로 준비 |

같은 날·같은 가맹점 안에서 양쪽 승인번호가 다르면 후보에서 제외합니다. 양쪽에서 유일한 승인번호를 먼저 연결하고, 같은 승인번호에 여러 행이나 영수증이 겹치면 금액이 하나만 맞더라도 직접 확인해야 합니다. 이외의 거래는 금액이 양쪽에서 유일할 때 연결합니다. 승인번호가 일치해도 금액이 다르면 차이를 표시합니다. 한 대장 안에서 한 영수증은 한 행에만 연결할 수 있습니다. 연결을 직접 해제하거나 후보 번호로 찾을 수 있습니다.

### 영수증에서 대장 거래 찾기

대조 결과의 **미연결 영수증**에서 대장의 첫 거래일부터 마지막 거래일까지 결제한 확정 영수증을 볼 수 있습니다. 이 대장에 이미 연결된 영수증은 금액이 달라도 여기에서 제외합니다. 검토 대기, 보관함과 기간 밖 자료도 제외합니다. 다른 카드나 현금으로 지불한 거래도 보일 수 있으니 자동으로 대장에 추가하지 않습니다.

- **연결 후보 있음**을 누르고 사진과 거래 내역을 확인하세요. **후보 행 보기**는 이 영수증을 연결할 수 있는 행만 보여 줍니다. 거래별 화면에서 처음 15건만 보이던 경우에도 영수증 번호를 지정한 채로 연결할 수 있습니다.
- **다른 증빙 연결**은 조건을 만족하는 행마다 다른 영수증이 연결된 경우입니다. **승인번호 다름**은 같은 날 같은 가맹점 거래의 승인번호가 모두 맞지 않는 경우입니다. **동일 거래처 없음**은 그날 같은 가맹점이 없는 경우입니다. **같은 날짜 보기**로 다른 표기와 결제 수단을 확인하세요.
- **조회 결과 CSV**에는 현재 조건에 맞는 모든 쪽의 영수증 정보와 구분, 후보 행 수가 들어갑니다. 사진과 메모는 제외하고 승인번호는 포함합니다. 조회한 결과가 바뀌었다면 새로 고친 뒤 다시 저장하세요. 대장 결과 저장본에는 이 별도 미연결 목록이 들어가지 않습니다.

### 대조 결과 보관과 변경 확인

**전체 결과 저장**을 누르면 필터와 관계없이 대장 전체의 상태, 연결 근거, 영수증 번호와 금액, 남은 후보 수를 보관합니다. 화면을 열어 둔 사이 결과가 바뀌면 다시 확인한 뒤 저장하세요. 같은 결과를 다시 저장하면 기존 저장본을 엽니다.

대장 목록에서 기존 대장을 다시 열고 **저장한 결과 → 비교 → 달라진 행**을 선택하세요. 저장 당시의 전체 CSV를 다시 받을 수 있습니다. 연결 전의 후보 명단이나 사진은 저장하지 않으므로 후보 수가 같은 경우 후보 교체 자체는 표시하지 않습니다. 영수증을 지워도 저장본에 남은 번호와 금액은 유지됩니다. 필요 없으면 해당 화면에서 저장본만 따로 삭제하세요. 암호화 백업에도 저장본이 포함됩니다.

## 백업과 복구

로그인 기능이 없는 1인용 앱입니다. 개인 PC에서 신뢰할 수 있는 문서만 열고 외부에 포트를 공개하지 마세요. 자동 업로드와 세무 신고는 하지 않습니다. 작업 폴더의 SQLite 장부, 임시 파일과 내보낸 자료는 평문입니다. 기본 폴더는 Windows 실행본에서 `%LOCALAPPDATA%\ReceiptNotes`, Linux 실행본에서 `$XDG_DATA_HOME/ReceiptNotes` 또는 `~/.local/share/ReceiptNotes`, 소스에서 `.local-review`입니다. `--data`나 `REVIEW_DATA`로 지정할 수도 있습니다.

**백업과 복원**에서 12~256자 암호로 `.rsn`을 만드세요. scrypt로 키를 유도하고 AES-256-GCM으로 장부 전체를 암호화합니다. 암호와 백업 파일은 서로 다른 곳에 보관하세요. 잊은 암호는 복구할 수 없습니다. 본인이 만든 백업만 여세요.

Windows에서는 백업 파일을 실행 파일 위에 놓으세요. Linux 실행본에서는 아래 `.venv/bin/python desk.py`를 `./ReceiptNotes`로 바꾸면 됩니다. 암호 입력 후 검사가 끝나면 **새 폴더**에 복원합니다. 기존 폴더를 선택해 덮어쓸 수 없습니다.

```sh
.venv/bin/python desk.py "장부.rsn" --restore-only --data "$HOME/복구한 장부"
.venv/bin/python desk.py --data "$HOME/복구한 장부"
```

이전 버전에서 업그레이드할 때는 먼저 종료하고 `.venv/bin/python backup.py .local-review/review.sqlite3 backups/before.sqlite3`로 평문 사본을 만드세요. 다음 실행에서 기존 장부에 이력과 분류 정보 등 새 테이블을 추가합니다. 평문 사본 복원에는 `.venv/bin/python backup.py backups/before.sqlite3 recovery/review.sqlite3`과 `.venv/bin/python desk.py --data recovery`를 이용하세요.

## 테스트와 데스크톱 빌드

`receipt_fields.py`는 입력과 조회 조건을 검사합니다. `matching.py`는 장부 행과 확정 영수증만 받아 수동 연결, 승인번호, 금액 순으로 대조합니다. 두 파일의 규칙은 웹 서버나 OCR 없이 `python -m unittest test_receipt_rules`로 검사할 수 있습니다. 영수증을 고치거나 보관할 때는 `review_app.py`에서 시작한 한 트랜잭션 안에서 `workspace.py`가 이력과 대장 연결을 함께 갱신합니다.

```sh
.venv/bin/python -m unittest discover -v
```

소스는 tesserocr를 사용합니다. 실행본은 별도 프로세스에서 회색조 픽셀만 받는 [Tesseract 5.5.4](https://github.com/tesseract-ocr/tesseract/releases/tag/5.5.4)와 [Leptonica 1.87.0](https://github.com/DanBloomberg/leptonica/releases/tag/1.87.0) 조합을 사용합니다. 아래 Linux 명령은 새 빌드 폴더와 CPython 3.12, CMake, Ninja, GCC 및 G++를 전제로 합니다. 먼저 `./setup_review.sh`를 실행하세요.

```sh
work="$(mktemp -d)"
bash scripts/build_ocr.sh linux "$work"
uv pip install --python .venv/bin/python PyInstaller==6.22.3
.venv/bin/python scripts/desktop.py "$work" "$work/out"
(cd "$work/out/ReceiptNotes" && sha256sum -c SHA256SUMS.txt)
```

Windows용 OCR 도우미는 Linux에서 MinGW-w64 POSIX를 설치해 `bash scripts/build_ocr.sh windows "$work"`로 만듭니다. 소스와 `.local-review/tessdata`, 빌드 폴더의 `sources`와 `windows`를 Windows 환경으로 옮기고 그곳의 x64 Python 3.12 가상 환경에 `requirements-review.lock`과 같은 런타임 버전 및 PyInstaller 6.22.3을 설치해 `python scripts/desktop.py 빌드폴더 새출력폴더`를 실행합니다. 실행본 빌드 환경에서는 tesserocr가 없어도 됩니다. 빌드 폴더의 `windows/notices` 또는 `linux/notices`에 인터프리터 및 컴파일러별 추가 고지문을 `.txt`로 넣을 수 있습니다. 출력 폴더에서 `ReceiptNotes`만 포장하고 배포 대상 OS에서 OCR과 복구를 다시 확인하세요. 라이브러리와 런타임, 글꼴별 재배포 조건 및 코드 서명은 출시 전에 별도로 점검하세요.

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
