"""첨부 파일 → 텍스트. 실패해도 예외를 올리지 않고 빈 문자열을 돌려준다.

지원: PDF(pypdf), DOCX/XLSX/PPTX(zip+xml), TXT/MD/CSV/JSON, HWPX(zip+xml).
HWP(구 바이너리)는 지원하지 않는다 — 변환은 사용자가 한다.
"""

from __future__ import annotations

import json
import logging
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree

log = logging.getLogger(__name__)

MAX_TEXT_CHARS = 200_000
PLAIN_SUFFIXES = {".txt", ".md", ".csv", ".json", ".log", ".py", ".java", ".c", ".h", ".cpp", ".rs", ".go", ".js", ".ts", ".sql", ".yaml", ".yml"}
XML_TEXT_SUFFIXES = {".docx", ".pptx", ".xlsx", ".hwpx"}
PDF_SUFFIXES = {".pdf"}
TAG = re.compile(r"<[^>]+>")


def _pdf(path: Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:
        log.info("pypdf 미설치: PDF 텍스트 추출 건너뜀 (%s)", path.name)
        return ""
    try:
        reader = PdfReader(str(path))
        pages = [page.extract_text() or "" for page in reader.pages]
    except Exception as e:  # pypdf 는 손상 파일에 다양한 예외를 던진다
        log.warning("PDF 읽기 실패 %s: %s", path.name, type(e).__name__)
        return ""
    return "\n\n".join(p.strip() for p in pages if p.strip())


def _zip_xml(path: Path) -> str:
    """docx/pptx/xlsx/hwpx 는 zip+xml. 텍스트 노드만 모아 순서대로 붙인다."""
    chunks: list[str] = []
    try:
        with zipfile.ZipFile(path) as zf:
            names = [n for n in zf.namelist() if n.endswith(".xml")]
            # 문서 본문이 앞에 오도록 정렬 (docx: word/document.xml, pptx: ppt/slides/)
            names.sort(key=lambda n: (0 if "document" in n or "slide" in n else 1, n))
            for name in names:
                if name.endswith(("styles.xml", "settings.xml", "theme", "fontTable.xml", "numbering.xml")):
                    continue
                raw = zf.read(name)
                try:
                    root = ElementTree.fromstring(raw)
                except ElementTree.ParseError:
                    continue
                texts = [el.text.strip() for el in root.iter() if el.text and el.text.strip()]
                if texts:
                    joined = " ".join(texts)
                    if len(joined) > 5:
                        chunks.append(joined)
    except (zipfile.BadZipFile, OSError) as e:
        log.warning("압축 파일 읽기 실패 %s: %s", path.name, type(e).__name__)
        return ""
    return "\n\n".join(chunks)


def _plain(path: Path) -> str:
    for encoding in ("utf-8", "cp949"):
        try:
            return path.read_text(encoding=encoding)
        except UnicodeDecodeError:
            continue
        except OSError as e:
            log.warning("텍스트 읽기 실패 %s: %s", path.name, type(e).__name__)
            return ""
    return ""


def _json_pretty(text: str) -> str:
    try:
        return json.dumps(json.loads(text), ensure_ascii=False, indent=2)
    except ValueError:
        return text


def extract_text(path: Path) -> str:
    """파일 하나에서 텍스트. 지원하지 않는 형식이면 빈 문자열."""
    if not path.is_file():
        return ""
    suffix = path.suffix.lower()
    if suffix in PDF_SUFFIXES:
        text = _pdf(path)
    elif suffix in XML_TEXT_SUFFIXES:
        text = _zip_xml(path)
    elif suffix in PLAIN_SUFFIXES:
        text = _plain(path)
        if suffix == ".json":
            text = _json_pretty(text)
    elif suffix in (".html", ".htm"):
        text = TAG.sub(" ", _plain(path))
    else:
        return ""
    text = text.strip()
    return text[:MAX_TEXT_CHARS]
