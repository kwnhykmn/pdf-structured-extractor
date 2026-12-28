import argparse
import json
import logging
from pathlib import Path
from typing import Protocol

from dotenv import load_dotenv

from src.llm_client import OpenAICompatibleLLMClient
from src.pdf_parser import extract_pdf
from src.schemas import DocumentSummary, ParsedDocument

logger = logging.getLogger(__name__)


class Summarizer(Protocol):
    """테스트 시 가짜(Mock) LLM을 끼워 넣을 수 있게 만든 인터페이스"""
    def summarize(self, doc: ParsedDocument) -> DocumentSummary: ...


def run_pipeline(
    file_path: str | Path,
    summarizer: Summarizer | None = None,
    max_pages: int = 20,
) -> DocumentSummary:
    parsed_doc = extract_pdf(file_path, max_pages=max_pages)
    client = summarizer if summarizer is not None else OpenAICompatibleLLMClient()
    return client.summarize(parsed_doc)


def configure_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    # 아까 터미널에 잔뜩 떴던 pdfminer 폰트 경고 소음 억제
    logging.getLogger("pdfminer").setLevel(logging.ERROR)


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description="PDF 문서에서 텍스트/표를 추출하고 구조화된 JSON 요약을 생성합니다.")
    parser.add_argument("pdf_path", help="처리할 PDF 파일 경로")
    parser.add_argument("--max-pages", type=int, default=20, help="최대 처리 페이지 수 (기본값: 20)")
    parser.add_argument("--output", type=str, default=None, help="결과 JSON을 저장할 파일 경로")
    parser.add_argument("--dry-run", action="store_true", help="LLM API 호출 없이 PDF 추출 결과만 확인")
    parser.add_argument("--log-level", default="INFO", help="로그 레벨 (DEBUG, INFO, WARNING, ERROR)")
    args = parser.parse_args()

    configure_logging(args.log_level)

    if args.dry_run:
        parsed = extract_pdf(args.pdf_path, max_pages=args.max_pages)
        result_json = parsed.model_dump_json(indent=2)
    else:
        summary = run_pipeline(args.pdf_path, max_pages=args.max_pages)
        result_json = summary.model_dump_json(indent=2)

    if args.output:
        Path(args.output).write_text(result_json, encoding="utf-8")
        logger.info("Saved JSON output to %s", args.output)
    else:
        print(result_json)


if __name__ == "__main__":
    main()
