from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

from pypdf import PdfReader


FLAG_MAP = {
    "IGNORECASE": re.IGNORECASE,
    "MULTILINE": re.MULTILINE,
    "DOTALL": re.DOTALL,
    "ASCII": re.ASCII,
}
DEFAULT_REGEX_FLAGS = re.IGNORECASE | re.MULTILINE | re.DOTALL


@dataclass(frozen=True)
class PageRange:
    start: int
    end: int

    @classmethod
    def from_dict(cls, raw: dict[str, int]) -> "PageRange":
        start = int(raw["start"])
        end = int(raw["end"])
        if start < 1:
            raise ValueError(f"Invalid page range start: {start}")
        if end < start:
            raise ValueError(f"Invalid page range {start}-{end}")
        return cls(start=start, end=end)


@dataclass(frozen=True)
class SectionRule:
    name: str
    output_md: str
    title: str | None = None
    page_range: PageRange | None = None
    start_regex: str | None = None
    end_regex: str | None = None
    cleanup_regexes: list[str] = field(default_factory=list)
    regex_flags: list[str] | None = None

    @classmethod
    def from_dict(cls, raw: dict[str, object]) -> "SectionRule":
        page_range = None
        raw_page_range = raw.get("page_range")
        if isinstance(raw_page_range, dict):
            page_range = PageRange.from_dict(raw_page_range)

        return cls(
            name=str(raw["name"]),
            title=_optional_str(raw.get("title")),
            output_md=str(raw["output_md"]),
            page_range=page_range,
            start_regex=_optional_str(raw.get("start_regex")),
            end_regex=_optional_str(raw.get("end_regex")),
            cleanup_regexes=[str(x) for x in raw.get("cleanup_regexes", [])],
            regex_flags=[str(x) for x in raw.get("regex_flags", [])] or None,
        )


@dataclass(frozen=True)
class SplitConfig:
    input_path: str | None
    output_dir: str
    global_cleanup_regexes: list[str]
    default_regex_flags: list[str] | None
    sections: list[SectionRule]

    @classmethod
    def from_dict(cls, raw: dict[str, object]) -> "SplitConfig":
        sections_raw = raw.get("sections")
        if not isinstance(sections_raw, list) or not sections_raw:
            raise ValueError("Config must contain a non-empty `sections` list.")

        sections = [SectionRule.from_dict(item) for item in sections_raw]
        return cls(
            input_path=_optional_str(raw.get("input_path")),
            output_dir=str(raw.get("output_dir", "docs")),
            global_cleanup_regexes=[str(x) for x in raw.get("global_cleanup_regexes", [])],
            default_regex_flags=[str(x) for x in raw.get("default_regex_flags", [])] or None,
            sections=sections,
        )


@dataclass(frozen=True)
class DocumentContent:
    full_text: str
    pages: list[str] | None = None


def _optional_str(value: object) -> str | None:
    if value is None:
        return None
    as_text = str(value).strip()
    return as_text if as_text else None


def parse_regex_flags(flag_names: Iterable[str] | None) -> re.RegexFlag:
    if not flag_names:
        return DEFAULT_REGEX_FLAGS

    flags = re.RegexFlag(0)
    for name in flag_names:
        normalized = name.upper().strip()
        if normalized not in FLAG_MAP:
            known = ", ".join(sorted(FLAG_MAP))
            raise ValueError(f"Unknown regex flag `{name}`. Known flags: {known}")
        flags |= FLAG_MAP[normalized]
    return flags


def read_text_file(path: Path) -> str:
    last_error: Exception | None = None
    for encoding in ("utf-8", "utf-8-sig", "cp1251"):
        try:
            return path.read_text(encoding=encoding)
        except UnicodeDecodeError as exc:
            last_error = exc

    raise ValueError(f"Unable to decode text file `{path}`: {last_error}") from last_error


def extract_pdf(path: Path) -> DocumentContent:
    reader = PdfReader(str(path))
    pages = [(page.extract_text() or "") for page in reader.pages]
    return DocumentContent(full_text="\n\n".join(pages), pages=pages)


def extract_docx(path: Path) -> DocumentContent:
    namespace = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}

    try:
        with ZipFile(path, "r") as zf:
            xml_data = zf.read("word/document.xml")
    except KeyError as exc:
        raise ValueError(f"`{path}` does not contain word/document.xml.") from exc
    except BadZipFile as exc:
        raise ValueError(
            f"`{path}` is not a valid .docx file. Old `.doc` is not supported."
        ) from exc

    root = ET.fromstring(xml_data)
    lines: list[str] = []

    for paragraph in root.findall(".//w:p", namespace):
        chunks = [node.text or "" for node in paragraph.findall(".//w:t", namespace)]
        line = "".join(chunks)
        lines.append(line)

    return DocumentContent(full_text="\n\n".join(lines), pages=None)


def load_document(path: Path) -> DocumentContent:
    ext = path.suffix.lower()
    if ext == ".pdf":
        return extract_pdf(path)
    if ext == ".docx":
        return extract_docx(path)
    if ext in {".md", ".txt"}:
        text = read_text_file(path)
        return DocumentContent(full_text=text, pages=None)
    if ext == ".doc":
        raise ValueError("`.doc` is not supported. Convert to `.docx` first.")

    raise ValueError(f"Unsupported input extension `{ext}`.")


def select_base_text(document: DocumentContent, page_range: PageRange | None) -> str:
    if page_range is None:
        return document.full_text

    if document.pages is None:
        raise ValueError("`page_range` can only be used for PDF input files.")

    if page_range.end > len(document.pages):
        raise ValueError(
            f"Page range {page_range.start}-{page_range.end} exceeds PDF length "
            f"({len(document.pages)} pages)."
        )

    start_idx = page_range.start - 1
    end_idx = page_range.end
    return "\n\n".join(document.pages[start_idx:end_idx])


def apply_boundaries(
    text: str,
    start_regex: str | None,
    end_regex: str | None,
    regex_flags: re.RegexFlag,
    section_name: str,
) -> str:
    start_idx = 0
    if start_regex:
        start_match = re.search(start_regex, text, regex_flags)
        if not start_match:
            raise ValueError(f"[{section_name}] start_regex did not match.")
        start_idx = start_match.start()

    end_idx = len(text)
    if end_regex:
        end_match = re.search(end_regex, text[start_idx:], regex_flags)
        if not end_match:
            raise ValueError(f"[{section_name}] end_regex did not match.")
        end_idx = start_idx + end_match.start()

    return text[start_idx:end_idx]


def apply_cleanup(
    text: str,
    cleanup_regexes: Iterable[str],
    regex_flags: re.RegexFlag,
) -> str:
    cleaned = text
    for pattern in cleanup_regexes:
        cleaned = re.sub(pattern, "", cleaned, flags=regex_flags)
    return cleaned


def normalize_markdown_text(text: str) -> str:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    normalized = "\n".join(line.rstrip() for line in normalized.split("\n"))
    normalized = re.sub(r"\n{3,}", "\n\n", normalized)
    return normalized.strip()


def render_markdown(title: str, body: str) -> str:
    return f"# {title}\n\n{body}\n"


def split_document(source_path: Path, config: SplitConfig) -> list[Path]:
    document = load_document(source_path)

    output_dir = Path(config.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    written_files: list[Path] = []
    for section in config.sections:
        section_flags = parse_regex_flags(section.regex_flags or config.default_regex_flags)
        base_text = select_base_text(document, section.page_range)
        bounded = apply_boundaries(
            text=base_text,
            start_regex=section.start_regex,
            end_regex=section.end_regex,
            regex_flags=section_flags,
            section_name=section.name,
        )
        cleaned = apply_cleanup(bounded, config.global_cleanup_regexes, section_flags)
        cleaned = apply_cleanup(cleaned, section.cleanup_regexes, section_flags)
        body = normalize_markdown_text(cleaned)

        title = section.title or section.name
        markdown_text = render_markdown(title=title, body=body)

        out_path = output_dir / section.output_md
        out_path.write_text(markdown_text, encoding="utf-8")
        written_files.append(out_path)

    return written_files


def load_config(path: Path) -> SplitConfig:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Top-level config must be a JSON object.")
    return SplitConfig.from_dict(raw)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Split a document into markdown sections using page ranges and/or regex patterns.",
    )
    parser.add_argument(
        "--config",
        required=True,
        help="Path to JSON configuration file.",
    )
    parser.add_argument(
        "--input",
        default=None,
        help="Optional input document path. Overrides `input_path` from config.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    config_path = Path(args.config)
    config = load_config(config_path)

    source_from_arg = _optional_str(args.input)
    source_from_config = _optional_str(config.input_path)
    source_path_raw = source_from_arg or source_from_config

    if not source_path_raw:
        parser.error("Input path is required (via --input or config.input_path).")

    source_path = Path(source_path_raw)
    if not source_path.exists():
        parser.error(f"Input file does not exist: {source_path}")

    written_files = split_document(source_path=source_path, config=config)
    for item in written_files:
        print(item.as_posix())
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
