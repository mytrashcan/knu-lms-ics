from dataclasses import dataclass
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")


@dataclass
class CalEvent:
    uid: str
    summary: str
    start: datetime | date
    end: datetime | date
    location: str | None = None
    description: str | None = None
    url: str | None = None

    @property
    def all_day(self) -> bool:
        return not isinstance(self.start, datetime)

    def sort_key(self) -> datetime:
        if isinstance(self.start, datetime):
            return self.start
        return datetime.combine(self.start, time.min, KST)


@dataclass(frozen=True)
class Course:
    id: int
    name: str
    display_name: str
    term_name: str | None

    @property
    def context_code(self) -> str:
        return f"course_{self.id}"


# Canvas submission_types → 사람이 읽는 라벨. README·브리핑·제출준비가 같은 표를 쓴다.
SUBMISSION_LABELS: dict[str, str] = {
    "online_upload": "파일 업로드",
    "online_text_entry": "본문 작성",
    "online_url": "URL 제출",
    "media_recording": "미디어 녹화",
    "student_annotation": "PDF 주석",
    "none": "제출 없음",
}


def submission_label(submission_types: tuple[str, ...]) -> str:
    if not submission_types:
        return "-"
    return ", ".join(SUBMISSION_LABELS.get(t, t) for t in submission_types)


@dataclass(frozen=True)
class Attachment:
    """과제·강의자료 첨부. url 은 만료되는 signed URL 이라 수집 직후 내려받아야 한다."""

    id: int
    filename: str
    url: str
    size: int | None = None
    content_type: str | None = None

    @property
    def suffix(self) -> str:
        name = self.filename.lower()
        return name[name.rfind("."):] if "." in name else ""


@dataclass(frozen=True)
class Assignment:
    """과제 하나. 플래너가 주는 마감과 달리 설명·첨부·제출 방식까지 담는다."""

    id: int
    course_id: int
    name: str
    html_url: str
    description_html: str = ""
    due_at: datetime | None = None
    unlock_at: datetime | None = None
    points_possible: float | None = None
    submission_types: tuple[str, ...] = ()
    allowed_extensions: tuple[str, ...] = ()
    has_submitted_submissions: bool = False
    attachments: tuple[Attachment, ...] = ()
    updated_at: str | None = None

    @property
    def submitted(self) -> bool:
        return self.has_submitted_submissions

    @property
    def is_online_upload(self) -> bool:
        return "online_upload" in self.submission_types


@dataclass(frozen=True)
class Announcement:
    id: int
    course_id: int
    title: str
    message_html: str
    posted_at: datetime
    updated_at: str | None
    html_url: str
