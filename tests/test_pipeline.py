import json

import httpx
import pytest

from src.llm_client import (
    LLMClientError,
    LLMResponseFormatError,
    OpenAICompatibleLLMClient,
)
from src.pdf_parser import EmptyPDFError, PDFParseError, extract_pdf
from src.pipeline import run_pipeline
from src.schemas import DocumentSummary, ParsedDocument


class _FakePage:
    def __init__(self, text: str, tables: list | None = None) -> None:
        self._text = text
        self._tables = tables or []

    def extract_text(self) -> str:
        return self._text

    def extract_tables(self) -> list:
        return self._tables


class _FakePDF:
    def __init__(self, pages: list[_FakePage]) -> None:
        self.pages = pages

    def __enter__(self) -> "_FakePDF":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        return None


class _FakeSummarizer:
    def summarize(self, doc: ParsedDocument) -> DocumentSummary:
        return DocumentSummary(
            title=f"요약: {doc.source_file}",
            document_type="안내문",
            key_points=["핵심 항목 1", "핵심 항목 2"],
            action_items=["확인 필요"],
        )


def test_pipeline_success_with_mock_pdf_and_llm(tmp_path, monkeypatch):
    """1. 정상 흐름: PDF 추출 → 표 정제 → LLM 요약(DocumentSummary) 반환"""
    dummy_pdf = tmp_path / "notice.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4 dummy")

    fake_pdf = _FakePDF(
        [
            _FakePage(
                text="시니어 건강 안내문입니다.",
                tables=[[["항목", "일정"], ["검진", "2026-12-30"]]],
            )
        ]
    )
    monkeypatch.setattr("src.pdf_parser.pdfplumber.open", lambda _: fake_pdf)

    result = run_pipeline(dummy_pdf, summarizer=_FakeSummarizer())

    assert isinstance(result, DocumentSummary)
    assert result.title == "요약: notice.pdf"
    assert len(result.key_points) == 2


def test_missing_file_raises_file_not_found(tmp_path):
    """2. 없는 파일 입력 시 FileNotFoundError 발생"""
    with pytest.raises(FileNotFoundError):
        extract_pdf(tmp_path / "does_not_exist.pdf")


def test_corrupted_pdf_raises_parse_error(tmp_path):
    """3. 깨진 PDF 파일 입력 시 PDFParseError로 도메인 예외 변환"""
    broken_pdf = tmp_path / "broken.pdf"
    broken_pdf.write_bytes(b"this is definitely not a valid pdf binary")

    with pytest.raises(PDFParseError):
        extract_pdf(broken_pdf)


def test_scanned_or_empty_pdf_raises_empty_error(tmp_path, monkeypatch):
    """4. 텍스트/표가 전혀 없는 스캔본 PDF는 EmptyPDFError로 조기 차단"""
    scanned_pdf = tmp_path / "scanned.pdf"
    scanned_pdf.write_bytes(b"%PDF-1.4 scanned")

    monkeypatch.setattr(
        "src.pdf_parser.pdfplumber.open",
        lambda _: _FakePDF([_FakePage(text="   ", tables=[])]),
    )

    with pytest.raises(EmptyPDFError):
        extract_pdf(scanned_pdf)


def test_llm_client_retries_on_429_then_succeeds():
    """5. 429 일시 장애 발생 시 재시도 후 정상 JSON 스키마 파싱 성공"""
    call_count = {"n": 0}
    valid_summary = {
        "title": "채용 안내",
        "document_type": "공고",
        "key_points": ["신입 지원 가능"],
        "action_items": ["12월 30일 마감"],
        "confidence_note": None,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        call_count["n"] += 1
        if call_count["n"] == 1:
            return httpx.Response(429, json={"error": "rate_limited"})
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(valid_summary, ensure_ascii=False)}}]},
        )

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    llm = OpenAICompatibleLLMClient(
        api_key="test-key",
        max_attempts=3,
        retry_wait_initial=0.0,
        http_client=http_client,
    )
    doc = ParsedDocument(source_file="sample.pdf", page_count=1, raw_text="테스트 본문")

    summary = llm.summarize(doc)

    assert call_count["n"] == 2
    assert summary.title == "채용 안내"


def test_llm_client_does_not_retry_on_401_and_rejects_broken_json():
    """6. 401 인증 오류는 재시도 없이 즉시 실패 + 스키마 위반 JSON은 차단"""
    call_count = {"n": 0}

    def unauthorized_handler(request: httpx.Request) -> httpx.Response:
        call_count["n"] += 1
        return httpx.Response(401, json={"error": "invalid_api_key"})

    doc = ParsedDocument(source_file="sample.pdf", page_count=1, raw_text="테스트 본문")

    client_401 = OpenAICompatibleLLMClient(
        api_key="bad-key",
        max_attempts=3,
        retry_wait_initial=0.0,
        http_client=httpx.Client(transport=httpx.MockTransport(unauthorized_handler)),
    )
    with pytest.raises(LLMClientError):
        client_401.summarize(doc)
    assert call_count["n"] == 1  # 401은 재시도하면 안 됨

    def broken_json_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"title": ""}'}}]},
        )

    client_bad_json = OpenAICompatibleLLMClient(
        api_key="test-key",
        max_attempts=2,
        retry_wait_initial=0.0,
        http_client=httpx.Client(transport=httpx.MockTransport(broken_json_handler)),
    )
    with pytest.raises(LLMResponseFormatError):
        client_bad_json.summarize(doc)
