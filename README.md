# pdf-structured-extractor

PDF 파일에서 텍스트와 표를 추출한 뒤, LLM API로 정해진 JSON 형식에 맞춰 요약 결과를 뽑아주는 Python CLI 도구입니다.

## 만든 이유
관심 있는 직무 채용 공고에서 자주 보이는 기술들(PDF 텍스트·표 추출, LLM API 연동, 예외 처리, 테스트 코드)을 직접 써보고 익히기 위해 만든 프로젝트입니다.

## 구조 및 기능
- `src/pdf_parser.py`: `pdfplumber`로 텍스트와 표를 추출합니다. 없는 파일, PDF가 아닌 파일, 열리지 않거나 손상된 파일(`PdfminerException` 등), 텍스트가 없는 이미지 PDF를 API 호출 전에 걸러냅니다.
- `src/context_optimizer.py`: 빈 칸이나 특수문자만 들어 있는 표를 제외하고, 내용과 숫자가 많은 표 위주로 우선순위를 매깁니다. 긴 문서는 앞부분(60%)과 뒷부분(40%)을 함께 넣어 뒷내용이 통째로 잘리지 않게 하고, 생략이 발생하면 결과의 `confidence_note`에 표시합니다.
- `src/llm_client.py`: `httpx`로 connect/read 타임아웃을 나눠 설정하고, `tenacity`로 429·5xx·네트워크 오류만 재시도합니다. 401 같은 인증 오류는 바로 실패 처리합니다.
- `src/schemas.py`: `Pydantic`으로 LLM 출력 JSON이 필수 필드와 타입을 지키는지 검증합니다.
- `src/pipeline.py` / `tests/test_pipeline.py`: CLI 실행 진입점(`--dry-run`, `--output` 지원)과 가짜 HTTP 응답(`httpx.MockTransport`)을 써서 API 키 없이 돌아가는 `pytest` 테스트 8개를 작성했습니다.

## 실행 방법
```bash
python3 -m venv .venv
source .venv/bin/activate   # Windows: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 단위 테스트 실행 (API 키 없이 실행 가능)
python -m pytest -v

# PDF 추출 결과만 확인 (samples/sample.pdf는 저장소에 미포함 — 직접 준비한 PDF 경로 지정)
python -m src.pipeline samples/sample.pdf --dry-run

# LLM 요약까지 실행 (.env 파일에 LLM_API_KEY 설정 필요)
cp .env.example .env
python -m src.pipeline samples/sample.pdf --output result.json
```

## 실행 확인 내용
- **정상 PDF (Gemini 2.5 Flash 연동):** *Attention Is All You Need* 논문(15쪽, 35,680자, 표 9개) 입력 시 본문 16,000자·표 5개로 정리해 JSON 출력 및 `confidence_note` 생략 안내 동작 확인
- **이미지 PDF 예외 확인:** 페이지당 텍스트 객체가 0개인 10쪽짜리 이미지 PDF 입력 시 API를 호출하지 않고 `EmptyPDFError`로 종료 확인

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
