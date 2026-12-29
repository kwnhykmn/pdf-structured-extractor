# pdf-structured-extractor

PDF 문서에서 텍스트와 표를 추출하고, 컨텍스트 최적화와 스키마 검증을 거쳐 구조화 JSON 요약을 생성하는 Python CLI 파이프라인입니다.

## 주요 기능
- **PDF 텍스트·표 추출 (`src/pdf_parser.py`)**: `pdfplumber` 기반 텍스트 및 표 정제, `max_pages` 상한선 적용
- **컨텍스트 최적화 및 누락 투명화 (`src/context_optimizer.py`)**:
  - 빈 칸·특수 아이콘뿐인 노이즈 표를 정규식으로 제거하고, 다열·수치 밀도 기준으로 핵심 표 우선순위 정렬
  - 긴 문서는 앞부분(60%)과 뒷부분(40%)을 함께 보존하는 Head/Tail 예산 배분 적용
  - 본문·표 생략이 발생하면 프롬프트에 명시하고, 최종 결과의 `confidence_note`에 `[시스템 안내]` 경고를 자동 주입해 조용한 데이터 유실(Silent Data Loss) 방지
- **스키마 강제 (`src/schemas.py`)**: Pydantic v2(`DocumentSummary`, `ParsedDocument`)로 입출력 JSON 형식 검증
- **장애 대응형 LLM 클라이언트 (`src/llm_client.py`)**:
  - `connect`/`read` 타임아웃 분리 (`httpx.Timeout`)
  - `429`/`5xx` 및 네트워크·타임아웃 일시 장애만 `tenacity`(Exponential Backoff + Jitter)로 재시도
  - `400`/`401`/`403` 인증·요청 오류는 재시도 없이 즉시 실패 처리
- **운영 로깅 & 테스트 (`src/pipeline.py`, `tests/test_pipeline.py`)**: `logging` 모듈 기반 상태 기록, 의존성 주입(`Summarizer` Protocol) 및 `httpx.MockTransport`로 외부 API 키 없이 재현 가능한 단위 테스트 8종 제공

## 막아둔 예외 케이스
1. 존재하지 않는 파일 또는 `.pdf` 외 확장자 입력 차단
2. 손상된 PDF(`PdfminerException` / `PDFSyntaxError`) 및 암호 잠금 PDF를 도메인 예외(`PDFParseError`)로 변환
3. 텍스트·표가 없는 빈 문서 또는 스캔 이미지 PDF 조기 차단(`EmptyPDFError`) — 불필요한 API 비용·환각 방지
4. LLM API 일시 장애(`429`/타임아웃) 자동 재시도 및 비재시도 오류(`401`) 즉시 실패 분리
5. LLM이 스키마를 위반하거나 깨진 JSON을 반환할 경우 `LLMResponseFormatError`로 차단
6. 긴 문서 절단 시 생략 범위가 감춰지지 않도록 로그 경고 + `confidence_note` 시스템 안내 강제 주입

## 실행 방법
```bash
# 1. 가상환경 생성 및 패키지 설치
python3 -m venv .venv
source .venv/bin/activate   # Windows: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 2. 단위 테스트 실행 (API 키 없이 실행 가능, 8/8 통과)
python -m pytest -v

# 3. PDF 추출만 확인 (--dry-run)
python -m src.pipeline samples/sample.pdf --dry-run

# 4. LLM 요약까지 실행 (.env에 LLM_API_KEY 설정 필요)
cp .env.example .env
python -m src.pipeline samples/sample.pdf --output result.json
```

## 실행 결과 예시 (E2E 검증)

### 1) 정상 텍스트 PDF (Gemini 2.5 Flash 연동)
- **입력:** *Attention Is All You Need* 논문 PDF (15페이지, 35,680자, 표 9개)
- **처리:** Head/Tail 16,000자(44.8%) + 정보 밀도 상위 표 5개 선별, 추출 ~3.1초 + LLM 구조화·검증 ~4.6초

```json
{
  "title": "Attention Is All You Need",
  "document_type": "연구 보고서",
  "key_points": [
    "복잡한 순환 신경망이나 합성곱 신경망을 배제하고 오직 어텐션 메커니즘에만 기반한 새로운 신경망 아키텍처 'Transformer'를 제안함.",
    "WMT 2014 영어-독일어 및 영어-프랑스어 번역 태스크에서 기존 최고 성능을 뛰어넘는 우수한 번역 품질과 향상된 병렬화 가능성을 입증함.",
    "인코더와 디코더 모두 멀티 헤드 어텐션(Multi-Head Attention)과 피드 포워드 네트워크가 적층된 구조를 가짐."
  ],
  "action_items": [
    "Transformer 모델의 학습 및 추론 코드 구현 검토",
    "멀티 헤드 어텐션 및 스케일드 닷-프로덕트 어텐션 메커니즘의 세부 파라미터 확인"
  ],
  "confidence_note": "원문 PDF의 중간 19,680자가 생략되었으나 제목, 초록, 모델 아키텍처 및 주요 실험 결과 등 핵심 내용은 온전하게 파악됨. | [시스템 안내] 본문 35,680자 중 앞/뒤 16,000자(44.8%)만 반영되고 중간 본문이 생략됨; 유효 표 9개 중 정보 밀도 상위 5개만 반영됨"
}
```

### 2) 예외 차단 검증 (텍스트 없는 이미지 PDF)
- **입력:** 10페이지 이미지 기반 PDF (페이지당 텍스트 객체 0개, 이미지 1장)
- **결과:** LLM API를 호출하지 않고 `EmptyPDFError`로 0.02초 만에 조기 차단

## 향후 개선 계획
- 대용량 문서의 중간 내용까지 누락 없이 처리하는 비동기 Map-Reduce 청크 분할 요약 파이프라인 확장
- `EmptyPDFError` 발생 시 OCR 전처리 또는 멀티모달 모델로 자동 분기하는 폴백 경로 추가
