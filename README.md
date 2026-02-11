# ismart-doc-splitter

Configurable document splitter that exports selected sections to Markdown.

## Supported input types

- `.pdf` (page-aware extraction)
- `.docx` (paragraph extraction from `word/document.xml`)
- `.md`
- `.txt`

`.doc` (binary Word) is not supported directly. Convert it to `.docx` first.

## Run

```bash
python main.py --config docs/2025_soo_frp_russkij-yazyk_10_11-2.split.json
```

Optional override for source file:

```bash
python main.py --config docs/2025_soo_frp_russkij-yazyk_10_11-2.split.json --input docs/another.pdf
```

## Config format

```json
{
  "input_path": "docs/source.pdf",
  "output_dir": "docs",
  "default_regex_flags": ["IGNORECASE", "MULTILINE", "DOTALL"],
  "global_cleanup_regexes": ["^header regex$"],
  "sections": [
    {
      "name": "section_id",
      "title": "Markdown H1 title",
      "output_md": "section.md",
      "page_range": { "start": 1, "end": 5 },
      "start_regex": "section start marker",
      "end_regex": "next section marker"
    }
  ]
}
```

Notes:

- `page_range` is optional and only valid for PDF input.
- `start_regex` and `end_regex` are optional.
- You can combine both page range and regex markers in one section.
- Extraction is inclusive for `page_range` and trims text between `start_regex` (included) and `end_regex` (excluded).
