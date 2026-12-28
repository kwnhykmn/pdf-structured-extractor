# pdf-structured-extractor

PDF 문서에서 텍스트와 표를 추출하고, LLM API를 통해 스키마가 검증된 구조화 JSON 요약을 생성하는 Python CLI 파이프라인입니다.

## 주요 기능
- **PDF 텍스트·표 추출 (`src/pdf_parser.py`)**: `pdfplumber` 기반 텍스트 및 표 정제, `max_pages` 상한선 적용
- **스키마 강제 (`src/schemas.py`)**: Pydantic v2(`DocumentSummary`, `ParsedDocument`)로 입출력 JSON 형식 검증
- **장애 대응형 LLM 클라이언트 (`src/llm_client.py`)**:
  - `connect`/`read` 타임아웃 분리 (`httpx.Timeout`)
  - `429`/`5xx` 및 네트워크·타임아웃 일시 장애만 `tenacity`(Exponential Backoff + Jitter)로 재시도
  - `400`/`401`/`403` 인증·요청 오류는 재시도 없이 즉시 실패 처리
- **운영 로깅 & 테스트 (`src/pipeline.py`, `tests/test_pipeline.py`)**: `logging` 모듈 기반 상태 기록, 의존성 주입(`Summarizer` Protocol)으로 외부 API 키 없이 재현 가능한 단위 테스트 6종 제공

## 막아둔 예외 케이스
1. 존재하지 않는 파일 또는 `.pdf` 외 확장자 입력 차단
2. 손상된 PDF(`PdfminerException` / `PDFSyntaxError`) 및 암호 잠금 PDF를 도메인 예외(`PDFParseError`)로 변환
3. 텍스트·표가 없는 빈 문서 또는 스캔 이미지 PDF 조기 차단(`EmptyPDFError`) — 불필요한 LLM 호출 방지
4. LLM API 일시 장애(`429`/타임아웃) 자동 재시도 및 비재시도 오류(`401`) 즉시 실패 분리
5. LLM이 스키마를 위반하거나 깨진 JSON을 반환할 경우 `LLMResponseFormatError`로 차단

## 실행 방법
```bash
# 1. 가상환경 생성 및 패키지 설치
python3 -m venv .venv
source .venv/bin/activate   # Windows: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 2. 단위 테스트 실행 (API 키 없이 실행 가능)
python -m pytest -v

# 3. PDF 추출만 확인 (--dry-run)
python -m src.pipeline samples/sample.pdf --dry-run

# 4. LLM 요약까지 실행 (.env에 LLM_API_KEY 설정 필요)
cp .env.example .env
python -m src.pipeline samples/sample.pdf --output result.json
