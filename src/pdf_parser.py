import logging
from pathlib import Path

import pdfplumber
from pdfminer.pdfdocument import PDFPasswordIncorrect
from pdfminer.pdfparser import PDFSyntaxError
from pdfplumber.utils.exceptions import PdfminerException

from src.schemas import ExtractedTable, ParsedDocument

logger = logging.getLogger(__name__)


class PDFParseError(Exception):
    """PDF 파일 자체를 읽거나 파싱할 수 없을 때 발생하는 도메인 예외"""


class EmptyPDFError(PDFParseError):
    """파일은 열렸지만 추출할 텍스트/표가 없을 때 (빈 문서 또는 스캔 이미지 PDF)"""


def _clean_cell(value: str | None) -> str:
    if value is None:
        return ""
    return " ".join(value.split())


def extract_pdf(file_path: str | Path, max_pages: int = 20) -> ParsedDocument:
    path = Path(file_path)

    if not path.exists() or not path.is_file():
        logger.error("PDF file not found: %s", path)
        raise FileNotFoundError(f"파일을 찾을 수 없습니다: {path}")

    if path.suffix.lower() != ".pdf":
        logger.error("Unsupported file extension: %s", path.suffix)
        raise PDFParseError(f"PDF 파일만 지원합니다: {path.name}")

    logger.info("Starting PDF extraction: file=%s, max_pages=%d", path.name, max_pages)

    texts: list[str] = []
    tables: list[ExtractedTable] = []

    try:
        with pdfplumber.open(path) as pdf:
            total_pages = len(pdf.pages)
            if total_pages == 0:
                raise EmptyPDFError(f"페이지가 없는 빈 PDF입니다: {path.name}")

            truncated = total_pages > max_pages
            if truncated:
                logger.warning(
                    "PDF exceeds max_pages limit (%d > %d). Truncating.",
                    total_pages,
                    max_pages,
                )

            for page_idx, page in enumerate(pdf.pages[:max_pages], start=1):
                page_text = (page.extract_text() or "").strip()
                if page_text:
                    texts.append(f"[Page {page_idx}]\n{page_text}")

                raw_tables = page.extract_tables() or []
                for raw_table in raw_tables:
                    cleaned_rows = [
                        [_clean_cell(cell) for cell in row]
                        for row in raw_table
                        if row and any(cell is not None and str(cell).strip() for cell in row)
                    ]
                    if not cleaned_rows:
                        continue

                    headers = cleaned_rows[0]
                    body_rows = cleaned_rows[1:]
                    tables.append(
                        ExtractedTable(page=page_idx, headers=headers, rows=body_rows)
                    )

    except EmptyPDFError:
        raise
    except PDFPasswordIncorrect as exc:
        logger.error("Password-protected PDF rejected: %s", path.name)
        raise PDFParseError(f"암호로 잠긴 PDF는 처리할 수 없습니다: {path.name}") from exc
    except PdfminerException as exc:
        cause = exc.args[0] if exc.args else None
        if isinstance(cause, PDFPasswordIncorrect) or isinstance(exc.__context__, PDFPasswordIncorrect):
            logger.error("Password-protected PDF rejected: %s", path.name)
            raise PDFParseError(f"암호로 잠긴 PDF는 처리할 수 없습니다: {path.name}") from exc
        logger.exception("Corrupted or unreadable PDF: %s", path.name)
        raise PDFParseError(f"손상되었거나 읽을 수 없는 PDF입니다: {path.name}") from exc
    except (PDFSyntaxError, OSError, ValueError) as exc:
        logger.exception("Corrupted or unreadable PDF: %s", path.name)
        raise PDFParseError(f"손상되었거나 읽을 수 없는 PDF입니다: {path.name}") from exc

    combined_text = "\n\n".join(texts).strip()
    if not combined_text and not tables:
        logger.warning("No extractable text/tables found (possible scanned PDF): %s", path.name)
        raise EmptyPDFError(
            f"추출된 텍스트가 없습니다. 스캔 이미지 PDF라면 OCR 전처리가 필요합니다: {path.name}"
        )

    logger.info(
        "PDF extraction completed: file=%s, pages=%d, chars=%d, tables=%d",
        path.name,
        total_pages,
        len(combined_text),
        len(tables),
    )
    return ParsedDocument(
        source_file=path.name,
        page_count=total_pages,
        truncated=truncated,
        raw_text=combined_text,
        tables=tables,
    )
