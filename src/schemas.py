from pydantic import BaseModel, Field

# 문서 내 추출된 표 구조
class ExtractedTable(BaseModel):
    page: int = Field(..., ge=1, description="표가 위치한 페이지 번호 (1부터 시작)") # 번호이기 때문에 int형으로 선언
    headers: list[str] = Field(default_factory=list, description="표 헤더") # 표 헤더 리스트
    rows: list[list[str]] = Field(default_factory=list, description="표 데이터 행") #표 데이터이기 때문에 이중 리스트 구조를 사용

# 파싱된 문서의 구조
class ParsedDocument(BaseModel):
    source_file: str # 원본 문서 파일 경로
    page_count: int = Field(..., ge=1) # 문서의 총 페이지 수
    truncated: bool = Field(default=False, description="최대 페이지 제한으로 잘렸는지 여부") #기본적으로 잘리지 않았다고 가정하고 False로 설정
    raw_text: str # 문서 전체 텍스트
    tables: list[ExtractedTable] = Field(default_factory=list) # 문서 내 추출된 표들의 리스트


class DocumentSummary(BaseModel):
    """다음 단계에서 LLM이 반드시 이 구조로만 응답하게 강제할 출력 스키마"""
    title: str = Field(..., min_length=1, description="문서 제목") # 문서 제목은 필수, 최소 길이는 1자 이상. 
    document_type: str = Field(..., min_length=1, description="문서 유형 (예: 안내문, 공고, 보고서)") # 문서 유형은 필수, 최소 길이는 1자 이상. 
    key_points: list[str] = Field(..., min_length=1, max_length=5, description="핵심 내용 1~5개") # 핵심 내용은 필수이며 최대 5개까지 허용
    action_items: list[str] = Field(default_factory=list, description="확인이 필요한 조치 사항")
    confidence_note: str | None = Field(default=None, description="내용이 불분명하거나 누락된 부분 메모")
