import json
import logging
import os

import httpx
from pydantic import ValidationError
from tenacity import Retrying, retry_if_exception_type, stop_after_attempt, wait_exponential_jitter

from src.context_optimizer import PreparedContext, optimize_context
from src.schemas import DocumentSummary, ParsedDocument

logger = logging.getLogger(__name__)

RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


class LLMClientError(Exception):
    """재시도해도 해결되지 않는 LLM 호출 오류 (예: 400, 401, 403, 설정 누락)"""


class LLMTransientError(LLMClientError):
    """일시적 장애 (네트워크 오류, 타임아웃, 429/5xx) — 재시도 대상"""


class LLMResponseFormatError(LLMClientError):
    """LLM 응답이 JSON이 아니거나 Pydantic 스키마를 위반했을 때"""


def build_prompt(
    doc: ParsedDocument,
    ctx: PreparedContext | None = None,
    max_chars: int = 16000,
    max_tables: int = 5,
) -> str:
    prepared = ctx if ctx is not None else optimize_context(doc, max_chars=max_chars, max_tables=max_tables)

    table_lines: list[str] = []
    for idx, table in enumerate(prepared.tables, start=1):
        header_str = " | ".join(table.headers)
        preview_rows = [" | ".join(row) for row in table.rows[:8]]
        table_lines.append(
            f"[표 {idx} - Page {table.page}]\n헤더: {header_str}\n" + "\n".join(preview_rows)
        )

    schema_hint = json.dumps(DocumentSummary.model_json_schema(), ensure_ascii=False)
    notice_block = (
        f"\n[입력 제약 안내]\n{prepared.truncation_notice}\n"
        if prepared.truncation_notice
        else ""
    )

    return (
        "아래 PDF 문서 내용을 분석해 반드시 지정된 JSON 스키마에 맞는 단일 JSON 객체만 출력하세요.\n"
        f"JSON 스키마:\n{schema_hint}\n\n"
        f"파일명: {doc.source_file} (총 {doc.page_count}쪽){notice_block}\n"
        f"[본문 텍스트]\n{prepared.text}\n\n"
        f"[우선순위 선별 표]\n{chr(10).join(table_lines) if table_lines else '없음'}"
    )


class OpenAICompatibleLLMClient:
    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        connect_timeout: float = 5.0,
        read_timeout: float = 30.0,
        max_attempts: int = 3,
        retry_wait_initial: float = 1.0,
        max_chars: int = 16000,
        max_tables: int = 5,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.api_key = api_key if api_key is not None else os.getenv("LLM_API_KEY", "")
        self.base_url = (base_url or os.getenv("LLM_BASE_URL", "https://api.openai.com/v1")).rstrip("/")
        self.model = model or os.getenv("LLM_MODEL", "gpt-4o-mini")
        self.max_attempts = max_attempts
        self.retry_wait_initial = retry_wait_initial
        self.max_chars = max_chars
        self.max_tables = max_tables
        self._timeout = httpx.Timeout(connect=connect_timeout, read=read_timeout, write=10.0, pool=5.0)
        self._http_client = http_client

        if not self.api_key:
            raise LLMClientError("LLM_API_KEY가 설정되지 않았습니다. .env 파일을 확인하세요.")

    def _post_chat_completion(self, payload: dict) -> dict:
        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        try:
            if self._http_client is not None:
                response = self._http_client.post(url, headers=headers, json=payload, timeout=self._timeout)
            else:
                with httpx.Client(timeout=self._timeout) as client:
                    response = client.post(url, headers=headers, json=payload)
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            logger.warning("Transient network/timeout error calling LLM API: %s", exc)
            raise LLMTransientError(f"LLM API 네트워크/타임아웃 오류: {exc}") from exc

        if response.status_code in RETRYABLE_STATUS_CODES:
            logger.warning("Retryable LLM API status: %d", response.status_code)
            raise LLMTransientError(f"일시적 LLM API 오류 (HTTP {response.status_code})")

        if response.status_code >= 400:
            logger.error("Non-retryable LLM API status: %d", response.status_code)
            raise LLMClientError(f"LLM API 요청 실패 (HTTP {response.status_code})")

        try:
            return response.json()
        except ValueError as exc:
            raise LLMResponseFormatError("LLM API 응답 본문이 유효한 JSON이 아닙니다.") from exc

    def summarize(self, doc: ParsedDocument) -> DocumentSummary:
        ctx = optimize_context(doc, max_chars=self.max_chars, max_tables=self.max_tables)
        if ctx.truncation_notice:
            logger.warning("Context optimized with truncation: %s", ctx.truncation_notice)

        payload = {
            "model": self.model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": "당신은 문서를 정확히 구조화하는 어시스턴트입니다. 반드시 JSON으로만 답하세요."},
                {"role": "user", "content": build_prompt(doc, ctx=ctx)},
            ],
        }

        retrying = Retrying(
            stop=stop_after_attempt(self.max_attempts),
            wait=wait_exponential_jitter(multiplier=self.retry_wait_initial, max=8.0),
            retry=retry_if_exception_type(LLMTransientError),
            reraise=True,
        )

        logger.info(
            "Calling LLM API: model=%s, file=%s, chars=%d/%d, tables=%d/%d",
            self.model,
            doc.source_file,
            ctx.included_chars,
            ctx.original_chars,
            len(ctx.tables),
            ctx.total_tables,
        )
        data = retrying(self._post_chat_completion, payload)

        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMResponseFormatError("LLM 응답 구조에서 choices[0].message.content를 찾을 수 없습니다.") from exc

        try:
            summary = DocumentSummary.model_validate_json(content)
        except ValidationError as exc:
            logger.error("LLM JSON failed schema validation: %s", exc)
            raise LLMResponseFormatError(f"LLM 출력이 DocumentSummary 스키마와 맞지 않습니다: {exc}") from exc

        # LLM이 confidence_note를 null로 내려줘도, 실제 생략이 발생했다면 시스템 경고를 강제 주입
        if ctx.truncation_notice:
            system_note = f"[시스템 안내] {ctx.truncation_notice}"
            if summary.confidence_note:
                if ctx.truncation_notice not in summary.confidence_note:
                    merged_note = f"{summary.confidence_note} | {system_note}"
                else:
                    merged_note = summary.confidence_note
            else:
                merged_note = system_note
            summary = summary.model_copy(update={"confidence_note": merged_note})

        logger.info("LLM summarization succeeded: title=%s, points=%d", summary.title, len(summary.key_points))
        return summary
