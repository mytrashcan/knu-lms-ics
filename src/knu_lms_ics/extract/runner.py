import hashlib
import logging
from dataclasses import dataclass
from datetime import datetime, timezone

import pydantic

from ..htmltext import html_to_text
from ..llm.base import LLMClient, LLMError, Usage
from ..models import Announcement, CalEvent, Course
from .base import AnnouncementOutcome, Extractor

log = logging.getLogger(__name__)

MAX_TOKENS = 16000


class ExtractionFailure(Exception):
    pass


class ExtractionRunner:
    def __init__(
        self,
        client: LLMClient | None,
        model: str,
        effort: str | None,
        extractors: list[Extractor],
        cache: dict,
        write_cache: bool,
    ):
        self.client = client
        self.model = model
        self.effort = effort
        self.extractors = extractors
        self.cache = cache
        self.write_cache = write_cache
        self.usage = Usage()
        self.provider = getattr(client, "provider", "none") or "none"
        self.model_name = getattr(client, "model", "none") or "none"

    def run(
        self, announcements: list[Announcement], courses: dict[int, Course]
    ) -> tuple[list[CalEvent], list[AnnouncementOutcome], list[str]]:
        events: list[CalEvent] = []
        outcomes: list[AnnouncementOutcome] = []
        errors: list[str] = []
        for ex in self.extractors:
            if self.write_cache:
                bucket = self.cache.setdefault(ex.kind, {})
            else:
                bucket = {k: dict(v) for k, v in self.cache.get(ex.kind, {}).items()}
            seen: set[str] = set()
            kind_outcomes: list[AnnouncementOutcome] = []
            fingerprint = ex.fingerprint()
            for ann in announcements:
                course = courses.get(ann.course_id)
                if course is None:
                    continue
                seen.add(str(ann.id))
                kind_outcomes.append(self._process(ex, fingerprint, ann, course, bucket, errors))
            for key in [k for k in bucket if k not in seen]:
                del bucket[key]
            events += ex.finalize(kind_outcomes)
            outcomes += kind_outcomes
        return events, outcomes, errors

    @staticmethod
    def _cached_items(ex: Extractor, entry: dict | None) -> list[pydantic.BaseModel] | None:
        if not entry:
            return None
        try:
            return [ex.item_model.model_validate(raw) for raw in entry.get("items", [])]
        except pydantic.ValidationError:
            return None

    def _process(
        self, ex: Extractor, fingerprint: str, ann: Announcement, course: Course, bucket: dict, errors: list[str]
    ) -> AnnouncementOutcome:
        text = html_to_text(ann.message_html)
        source_text = f"{ann.title}\n{text}"
        digest = hashlib.sha256(source_text.encode("utf-8")).hexdigest()
        key = str(ann.id)
        entry = bucket.get(key)
        cached = self._cached_items(ex, entry)
        error = None
        fresh = cached is not None and (entry.get("model"), entry.get("prompt"), entry.get("hash")) == (self.model, fingerprint, digest)
        if fresh:
            source, items = "cache", cached
            entry["updated_at"] = ann.updated_at
        elif self.client is None:
            source, items = "disabled", cached or []
        else:
            try:
                items = ex.items(self._call(ex, ann, course, text))
            except ExtractionFailure as e:
                error = str(e)
                errors.append(f"{ex.kind} 추출 실패 (공지 {ann.id}): {error}")
                log.warning("%s 추출 실패 (공지 %s): %s", ex.kind, ann.id, error)
                source, items = "failed", cached or []
            else:
                source = "api"
                bucket[key] = {
                    "model": self.model,
                    "prompt": fingerprint,
                    "hash": digest,
                    "updated_at": ann.updated_at,
                    "processed_at": datetime.now(timezone.utc).isoformat(),
                    "items": [i.model_dump(mode="json") for i in items],
                }
        candidates = [ex.build(ann, course, i, item, source_text) for i, item in enumerate(items, 1)]
        return AnnouncementOutcome(ann, ex.kind, source, candidates, error)

    def _call(self, ex: Extractor, ann: Announcement, course: Course, text: str) -> pydantic.BaseModel:
        """백엔드 종류와 무관하게 같은 경로 — provider 차이는 LLMClient 구현 안에 있다."""
        try:
            completion = self.client.parse(
                system=ex.system_prompt(),
                user=ex.user_message(ann, course, text),
                schema=ex.output_model,
                max_tokens=MAX_TOKENS,
            )
        except LLMError as e:
            raise ExtractionFailure(str(e)) from e
        except pydantic.ValidationError as e:
            raise ExtractionFailure(f"응답 스키마 검증 실패 ({e.error_count()}건)") from e
        self.usage.add(
            calls=completion.usage.calls,
            input_tokens=completion.usage.input_tokens,
            output_tokens=completion.usage.output_tokens,
            cache_read_tokens=completion.usage.cache_read_tokens,
            cache_write_tokens=completion.usage.cache_write_tokens,
        )
        log.info("추출 호출 (공지 %s, %s/%s)", ann.id, self.provider, self.model_name)
        if completion.parsed is None:
            raise ExtractionFailure("구조화 출력이 비어 있음")
        return completion.parsed
