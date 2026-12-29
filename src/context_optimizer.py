from dataclasses import dataclass
import re

from src.schemas import ExtractedTable, ParsedDocument

# 공백, 기호, 웹 PDF 특수 아이콘(PUA 영역: ,  등)을 제외한 실제 의미 문자
MEANINGFUL_CHAR_RE = re.compile(r"[0-9A-Za-z가-힣]")
DIGIT_RE = re.compile(r"\d")


@dataclass(frozen=True)
class PreparedContext:
    text: str
    tables: list[ExtractedTable]
    text_truncated: bool
    original_chars: int
    included_chars: int
    total_tables: int
    useful_tables: int
    omitted_tables: int
    truncation_notice: str | None


def _meaningful_len(text: str) -> int:
    return len(MEANINGFUL_CHAR_RE.findall(text))


def _is_meaningful_table(table: ExtractedTable) -> bool:
    """빈 칸·특수 아이콘(,  등)뿐인 레이아웃 가짜 표를 걸러낸다."""
    all_rows = [table.headers, *table.rows]
    meaningful_cells = [
        cell for row in all_rows for cell in row if _meaningful_len(cell) > 0
    ]
    if len(meaningful_cells) < 2:
        return False

    total_chars = sum(_meaningful_len(cell) for cell in meaningful_cells)
    return total_chars >= 6


def _score_table(table: ExtractedTable) -> float:
    """구조화된 데이터 표(다열·숫자 포함·밀도 높음)에 높은 우선순위 점수를 부여한다."""
    all_rows = [row for row in [table.headers, *table.rows] if row]
    non_empty_cells = [
        cell for row in all_rows for cell in row if _meaningful_len(cell) > 0
    ]
    max_effective_cols = max(
        (sum(1 for cell in row if _meaningful_len(cell) > 0) for row in all_rows),
        default=0,
    )
    digit_cells = sum(1 for cell in non_empty_cells if DIGIT_RE.search(cell))
    max_cell_len = max((len(cell) for cell in non_empty_cells), default=0)

    score = 0.0
    score += min(len(non_empty_cells), 40) * 2.0        # 유효 셀 개수
    score += min(len(table.rows), 15) * 3.0             # 데이터 행 개수
    score += digit_cells * 2.5                          # 숫자/일정/성능 지표 포함 가산점
    if max_effective_cols >= 2:
        score += 40.0                                   # 실제 다열(2열 이상) 구조 표 우대
    if max_effective_cols <= 1 and max_cell_len > 200:
        score -= 35.0                                   # 본문을 감싼 1열 레이아웃 박스 감점
    return score


def optimize_context(
    doc: ParsedDocument,
    max_chars: int = 16000,
    max_tables: int = 5,
) -> PreparedContext:
    """전체 추출 결과에서 노이즈를 빼고 Head(60%)+Tail(40%) 본문과 상위 표를 선별한다."""
    raw_text = doc.raw_text.strip()
    original_chars = len(raw_text)

    if original_chars <= max_chars:
        optimized_text = raw_text
        included_chars = original_chars
        text_truncated = False
    else:
        head_budget = int(max_chars * 0.6)
        tail_budget = max_chars - head_budget
        head = raw_text[:head_budget].rstrip()
        tail = raw_text[-tail_budget:].lstrip() if tail_budget > 0 else ""
        omitted_chars = max(0, original_chars - len(head) - len(tail))
        optimized_text = f"{head}\n\n[... 중간 {omitted_chars:,}자 생략 ...]\n\n{tail}"
        included_chars = len(head) + len(tail)
        text_truncated = True

    useful_tables = [t for t in doc.tables if _is_meaningful_table(t)]
    ranked_tables = sorted(
        useful_tables,
        key=lambda t: (-_score_table(t), t.page),
    )
    selected_tables = ranked_tables[:max_tables]
    omitted_tables = max(0, len(useful_tables) - len(selected_tables))

    notices: list[str] = []
    if doc.truncated:
        notices.append(f"전체 {doc.page_count}쪽 중 최대 페이지 제한으로 뒷부분 페이지가 생략됨")
    if text_truncated:
        coverage = (included_chars / original_chars) * 100
        notices.append(
            f"본문 {original_chars:,}자 중 앞/뒤 {included_chars:,}자({coverage:.1f}%)만 반영되고 중간 본문이 생략됨"
        )
    if omitted_tables > 0:
        notices.append(
            f"유효 표 {len(useful_tables)}개 중 정보 밀도 상위 {len(selected_tables)}개만 반영됨"
        )

    truncation_notice = "; ".join(notices) if notices else None

    return PreparedContext(
        text=optimized_text,
        tables=selected_tables,
        text_truncated=text_truncated,
        original_chars=original_chars,
        included_chars=included_chars,
        total_tables=len(doc.tables),
        useful_tables=len(useful_tables),
        omitted_tables=omitted_tables,
        truncation_notice=truncation_notice,
    )
