"""Agent 1: PDF & Company Extraction Agent.

Extracts company names, optional role metadata, and career/application URLs
from both structured PDF tables and unstructured text/hyperlink PDFs, with
OCR fallback hook for scanned documents, URL validation, classification,
and deduplication.
"""

from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Iterable, Optional
from urllib.parse import urlparse, urlunparse

import pdfplumber
import pymupdf

from src.config import INPUT_DIR, OUTPUT_DIR, setup_logging
from src.models import CompanyRecord, ExtractionSummary, LinkCategory

logger = setup_logging(__name__)

URL_REGEX = re.compile(r"(?:https?://|www\.)[^\s<>\"'\)\]]+", re.IGNORECASE)

ATS_DOMAINS: dict[str, str] = {
    "ashbyhq.com": "Ashby",
    "greenhouse.io": "Greenhouse",
    "lever.co": "Lever",
    "myworkdayjobs.com": "Workday",
    "workday.com": "Workday",
    "smartrecruiters.com": "SmartRecruiters",
    "icims.com": "iCIMS",
    "taleo.net": "Taleo",
    "workable.com": "Workable",
    "zohorecruit.com": "Zoho Recruit",
    "bamboohr.com": "BambooHR",
    "rippling.com": "Rippling",
}

THIRD_PARTY_BOARD_DOMAINS: dict[str, str] = {
    "internshala.com": "Internshala",
    "linkedin.com": "LinkedIn",
    "naukri.com": "Naukri",
    "indeed.com": "Indeed",
    "wellfound.com": "Wellfound",
    "angel.co": "Wellfound",
    "foundit.in": "Foundit",
    "cutshort.io": "Cutshort",
    "instahyre.com": "Instahyre",
    "iimjobs.com": "iimjobs",
    "careersat.tech": "CareersAt.Tech",
    "glassdoor.com": "Glassdoor",
    "glassdoor.co.in": "Glassdoor",
    "unstop.com": "Unstop",
}

CAREER_PATH_HINTS = ("/career", "/careers", "/job", "/jobs", "/hiring", "/openings", "/intern")


def normalize_url(raw_url: str) -> str:
    """Normalize URL string by ensuring scheme, stripping fragments/trailing punctuation."""
    cleaned = raw_url.strip().rstrip(".,;)")
    if cleaned.lower().startswith("www."):
        cleaned = f"https://{cleaned}"
    parsed = urlparse(cleaned)
    scheme = parsed.scheme.lower()
    netloc = parsed.netloc.lower()
    path = parsed.path.rstrip("/") or "/"
    return urlunparse((scheme, netloc, path, parsed.params, parsed.query, ""))


def validate_url(raw_url: str) -> tuple[bool, Optional[str]]:
    """Validate URL syntax without making network calls."""
    if not raw_url or not raw_url.strip():
        return False, "Empty URL"
    candidate = raw_url.strip()
    if candidate.lower().startswith("www."):
        candidate = f"https://{candidate}"
    parsed = urlparse(candidate)
    if parsed.scheme.lower() not in {"http", "https"}:
        return False, f"Unsupported scheme: {parsed.scheme or 'none'}"
    if not parsed.netloc or "." not in parsed.netloc:
        return False, "Missing or invalid domain host"
    if any(ch.isspace() for ch in candidate):
        return False, "URL contains whitespace"
    return True, None


def classify_url(url: str) -> tuple[LinkCategory, Optional[str]]:
    """Classify URL as official career page, ATS portal, third-party board, or invalid."""
    is_valid, _ = validate_url(url)
    if not is_valid:
        return LinkCategory.INVALID, None

    parsed = urlparse(normalize_url(url))
    host = parsed.netloc.lower()
    path = parsed.path.lower()

    for domain, ats_name in ATS_DOMAINS.items():
        if host == domain or host.endswith(f".{domain}"):
            return LinkCategory.ATS_PORTAL, ats_name

    for domain, board_name in THIRD_PARTY_BOARD_DOMAINS.items():
        if host == domain or host.endswith(f".{domain}"):
            return LinkCategory.THIRD_PARTY_JOB_BOARD, board_name

    if host.startswith(("careers.", "jobs.", "hiring.")) or any(hint in path for hint in CAREER_PATH_HINTS):
        return LinkCategory.OFFICIAL_CAREER_PAGE, None

    return LinkCategory.COMPANY_WEBSITE, None


def _reconstruct_cell_text(page: pdfplumber.page.Page, bbox: tuple[float, float, float, float]) -> str:
    """Reconstruct cell text while healing mid-word wraps in narrow PDF table columns."""
    words = page.crop(bbox).extract_words()
    if not words:
        return ""

    lines: list[list[dict]] = []
    current: list[dict] = []
    for word in words:
        if current and abs(word["top"] - current[-1]["top"]) > 3.0:
            lines.append(current)
            current = [word]
        else:
            current.append(word)
    if current:
        lines.append(current)

    parts: list[str] = []
    for idx, line in enumerate(lines):
        line_str = " ".join(w["text"] for w in line)
        parts.append(line_str)
        if idx < len(lines) - 1:
            last_w = line[-1]
            next_w = lines[idx + 1][0]
            rem_right = bbox[2] - last_w["x1"]
            last_txt = last_w["text"]
            next_txt = next_w["text"]
            is_dash_wrap = last_txt.endswith(("–", "-")) and len(last_txt) > 1
            is_midword_wrap = (
                rem_right < 9.5
                and len(last_txt) > 0
                and last_txt[-1].isalpha()
                and len(next_txt) > 0
                and next_txt[0].islower()
            )
            if not (is_dash_wrap or is_midword_wrap):
                parts.append(" ")

    return re.sub(r"\s+", " ", "".join(parts)).strip()


def _normalize_header(text: str) -> str:
    """Normalize table column headers across varied PDFs."""
    key = re.sub(r"[^a-z0-9]+", "_", text.strip().lower()).strip("_")
    aliases = {
        "company": "company",
        "company_name": "company",
        "organization": "company",
        "employer": "company",
        "job_role": "role",
        "role": "role",
        "job_title": "role",
        "position": "role",
        "location": "location",
        "experience": "experience",
        "job_type": "job_type",
        "work_mode": "work_mode",
        "posted": "posted",
        "stipend_per_month": "stipend",
        "stipend": "stipend",
        "salary": "stipend",
        "score": "score",
        "apply_link": "apply_link",
        "link": "apply_link",
        "url": "apply_link",
        "career_url": "apply_link",
        "careers_url": "apply_link",
        "website": "apply_link",
        "source": "source",
    }
    return aliases.get(key, key)


def _match_links_for_y_band(
    page_links: list[dict],
    y0: float,
    y1: float,
    consumed_link_indices: set[int],
) -> list[str]:
    """Return all URI links vertically overlapping a table row's [y0, y1] band."""
    uris: list[str] = []
    for idx, link in enumerate(page_links):
        uri = link.get("uri")
        rect = link.get("from")
        if not uri or rect is None:
            continue
        mid_y = (rect.y0 + rect.y1) / 2.0
        if (y0 - 2.0) <= mid_y <= (y1 + 2.0):
            uris.append(uri)
            consumed_link_indices.add(idx)
    return uris


def _extract_company_from_text_block(block_text: str) -> tuple[str, Optional[str], Optional[str]]:
    """Heuristically extract (company, role, location) from a prose/bullet line."""
    clean = re.sub(r"\s+", " ", block_text).strip("•*- \t")
    # Strip trailing link anchor phrases
    clean_no_anchor = re.sub(
        r"\b(Open the listing|See the listing.*|Apply here|Apply now|Apply)\b",
        "",
        clean,
        flags=re.IGNORECASE,
    ).strip(" .:-—|")

    # Pattern: "Company, Role, Location (...)"
    if "," in clean_no_anchor:
        parts = [p.strip() for p in clean_no_anchor.split(",") if p.strip()]
        company = parts[0]
        role = parts[1] if len(parts) > 1 else None
        location = parts[2].split("(")[0].strip() if len(parts) > 2 else None
        return company, role, location

    # Pattern: "Company - Role" or "Company | URL" or "Company: URL"
    for sep in (" — ", " - ", " | ", ": "):
        if sep in clean_no_anchor:
            left = clean_no_anchor.split(sep, 1)[0].strip()
            if left and not left.lower().startswith("http"):
                return left, None, None

    # Fallback: take leading capitalized words before URL
    before_url = URL_REGEX.split(clean_no_anchor)[0].strip(" .:-—|,")
    return (before_url or "Unknown Company"), None, None


def _try_ocr_page(page: pymupdf.Page) -> tuple[str, Optional[str]]:
    """Attempt OCR on a scanned PDF page using pytesseract if available."""
    try:
        import pytesseract
        from PIL import Image
    except ImportError:
        return "", "OCR skipped: pytesseract not installed"

    try:
        pix = page.get_pixmap(dpi=200)
        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        text = pytesseract.image_to_string(img)
        return text, None
    except Exception as exc:  # pragma: no cover - depends on external tesseract binary
        return "", f"OCR failed: {exc}"


class PDFCompanyExtractor:
    """Agent 1: Extracts, classifies, validates, and deduplicates companies/links from PDFs."""

    def extract_from_pdf(self, pdf_path: Path) -> tuple[list[CompanyRecord], ExtractionSummary]:
        """Parse a PDF file and return deduplicated CompanyRecords and an ExtractionSummary."""
        if not pdf_path.exists():
            raise FileNotFoundError(f"PDF not found: {pdf_path}")

        raw_records: list[CompanyRecord] = []
        warnings: list[str] = []
        ocr_pages_attempted = 0

        doc = pymupdf.open(str(pdf_path))
        total_pages = len(doc)

        with pdfplumber.open(str(pdf_path)) as plumber_pdf:
            for page_idx in range(total_pages):
                page_num = page_idx + 1
                fitz_page = doc[page_idx]
                plumber_page = plumber_pdf.pages[page_idx]

                page_links = fitz_page.get_links()
                consumed_link_indices: set[int] = set()

                # 1. Extract from tables
                raw_records.extend(
                    self._extract_table_records(
                        plumber_page=plumber_page,
                        page_links=page_links,
                        consumed_link_indices=consumed_link_indices,
                        page_num=page_num,
                        source_pdf=pdf_path.name,
                    )
                )

                # 2. Extract remaining embedded hyperlinks from prose/bullet blocks
                raw_records.extend(
                    self._extract_unconsumed_hyperlinks(
                        fitz_page=fitz_page,
                        page_links=page_links,
                        consumed_link_indices=consumed_link_indices,
                        page_num=page_num,
                        source_pdf=pdf_path.name,
                    )
                )

                # 3. Extract plain-text URLs not already covered by annotations
                page_text = fitz_page.get_text("text") or ""
                if not page_text.strip() and not page_links:
                    ocr_pages_attempted += 1
                    ocr_text, ocr_warn = _try_ocr_page(fitz_page)
                    if ocr_warn:
                        warnings.append(f"Page {page_num}: {ocr_warn}")
                    page_text = ocr_text
                    method = "ocr"
                else:
                    method = "pdf_inline_url"

                raw_records.extend(
                    self._extract_plain_text_urls(
                        page_text=page_text,
                        existing_urls={r.normalized_url for r in raw_records if page_num in r.source_pages},
                        page_num=page_num,
                        source_pdf=pdf_path.name,
                        method=method,
                    )
                )

        doc.close()
        deduped = self._deduplicate_records(raw_records)

        summary = ExtractionSummary(
            source_pdf=pdf_path.name,
            total_pages=total_pages,
            total_raw_records=len(raw_records),
            deduplicated_records=len(deduped),
            valid_urls=sum(1 for r in deduped if r.is_valid_url),
            invalid_urls=sum(1 for r in deduped if not r.is_valid_url),
            official_career_pages=sum(
                1 for r in deduped if r.link_category == LinkCategory.OFFICIAL_CAREER_PAGE
            ),
            ats_portals=sum(1 for r in deduped if r.link_category == LinkCategory.ATS_PORTAL),
            third_party_boards=sum(
                1 for r in deduped if r.link_category == LinkCategory.THIRD_PARTY_JOB_BOARD
            ),
            ocr_pages_attempted=ocr_pages_attempted,
            warnings=warnings,
            output_csv=str(OUTPUT_DIR / "extracted_companies.csv"),
            report_csv=str(OUTPUT_DIR / "company_extraction_report.csv"),
        )
        return deduped, summary

    def _extract_table_records(
        self,
        plumber_page: pdfplumber.page.Page,
        page_links: list[dict],
        consumed_link_indices: set[int],
        page_num: int,
        source_pdf: str,
    ) -> list[CompanyRecord]:
        records: list[CompanyRecord] = []
        for table in plumber_page.find_tables():
            header_map: dict[int, str] = {}
            for row in table.rows:
                cell_texts = [
                    _reconstruct_cell_text(plumber_page, cell) if cell is not None else ""
                    for cell in row.cells
                ]
                non_empty = [t for t in cell_texts if t]
                if not non_empty:
                    continue

                # Detect header row
                normalized_cells = [_normalize_header(t) for t in cell_texts]
                if "company" in normalized_cells and (
                    "role" in normalized_cells or "apply_link" in normalized_cells
                ):
                    header_map = {idx: name for idx, name in enumerate(normalized_cells) if name}
                    continue

                if not header_map:
                    # Handle headerless 2-column (Company | URL) table
                    if len(cell_texts) >= 2 and URL_REGEX.search(cell_texts[1]):
                        header_map = {0: "company", 1: "apply_link"}
                    else:
                        continue

                row_data: dict[str, str] = {}
                for idx, val in enumerate(cell_texts):
                    col_name = header_map.get(idx)
                    if col_name and val:
                        row_data[col_name] = val

                company = row_data.get("company", "").strip()
                if not company:
                    continue

                row_boxes = [c for c in row.cells if c is not None]
                row_y0 = min(c[1] for c in row_boxes)
                row_y1 = max(c[3] for c in row_boxes)
                row_uris = _match_links_for_y_band(page_links, row_y0, row_y1, consumed_link_indices)

                # Also check if apply_link cell contains a literal URL
                cell_url = row_data.get("apply_link", "")
                inline_match = URL_REGEX.search(cell_url)
                if not row_uris and inline_match:
                    row_uris = [inline_match.group(0)]

                if not row_uris:
                    continue

                score_val: Optional[float] = None
                if "score" in row_data:
                    try:
                        score_val = float(row_data["score"])
                    except ValueError:
                        score_val = None

                for raw_uri in row_uris:
                    records.append(
                        self._build_record(
                            company_name=company,
                            raw_url=raw_uri,
                            source_pdf=source_pdf,
                            page_num=page_num,
                            extraction_method="pdf_table_hyperlink",
                            role_title=row_data.get("role"),
                            location=row_data.get("location"),
                            experience_stated=row_data.get("experience"),
                            job_type=row_data.get("job_type"),
                            work_mode=row_data.get("work_mode"),
                            posted_date_raw=row_data.get("posted"),
                            stipend_or_salary=row_data.get("stipend"),
                            pdf_score=score_val,
                            source_name=row_data.get("source"),
                        )
                    )
        return records

    def _group_blocks_into_paragraphs(self, blocks: list[tuple]) -> list[tuple[float, float, float, float, str]]:
        """Merge consecutive PyMuPDF text blocks that belong to the same paragraph/bullet."""
        text_blocks = sorted(
            [b for b in blocks if len(b) >= 5 and isinstance(b[4], str) and b[4].strip()],
            key=lambda b: (round(b[1], 1), round(b[0], 1)),
        )
        paragraphs: list[list] = []
        for b in text_blocks:
            bx0, by0, bx1, by1, btext = b[0], b[1], b[2], b[3], b[4]
            if not paragraphs:
                paragraphs.append([bx0, by0, bx1, by1, [btext.strip()]])
                continue
            prev = paragraphs[-1]
            same_indent = abs(bx0 - prev[0]) <= 6.0
            vertical_gap = by0 - prev[3]
            if same_indent and -2.0 <= vertical_gap <= 4.5:
                prev[1] = min(prev[1], by0)
                prev[2] = max(prev[2], bx1)
                prev[3] = max(prev[3], by1)
                prev[4].append(btext.strip())
            else:
                paragraphs.append([bx0, by0, bx1, by1, [btext.strip()]])

        return [(p[0], p[1], p[2], p[3], " ".join(p[4])) for p in paragraphs]

    def _extract_unconsumed_hyperlinks(
        self,
        fitz_page: pymupdf.Page,
        page_links: list[dict],
        consumed_link_indices: set[int],
        page_num: int,
        source_pdf: str,
    ) -> list[CompanyRecord]:
        records: list[CompanyRecord] = []
        paragraphs = self._group_blocks_into_paragraphs(fitz_page.get_text("blocks"))
        seen_urls_on_page: set[str] = set()

        for idx, link in enumerate(page_links):
            if idx in consumed_link_indices:
                continue
            raw_uri = link.get("uri")
            rect = link.get("from")
            if not raw_uri or rect is None:
                continue

            norm_uri = normalize_url(raw_uri)
            if norm_uri in seen_urls_on_page:
                continue
            seen_urls_on_page.add(norm_uri)

            # Find enclosing paragraph for context
            context_text = ""
            mid_y = (rect.y0 + rect.y1) / 2.0
            for bx0, by0, bx1, by1, ptext in paragraphs:
                if (bx0 - 6.0 <= rect.x0 <= bx1 + 6.0) and (by0 - 5.0 <= mid_y <= by1 + 5.0):
                    context_text = ptext
                    break

            company, role, location = _extract_company_from_text_block(context_text)
            records.append(
                self._build_record(
                    company_name=company,
                    raw_url=raw_uri,
                    source_pdf=source_pdf,
                    page_num=page_num,
                    extraction_method="pdf_text_hyperlink",
                    role_title=role,
                    location=location,
                    notes=re.sub(r"\s+", " ", context_text).strip()[:280] if context_text else None,
                )
            )
        return records

    def _extract_plain_text_urls(
        self,
        page_text: str,
        existing_urls: set[str],
        page_num: int,
        source_pdf: str,
        method: str,
    ) -> list[CompanyRecord]:
        records: list[CompanyRecord] = []
        for line in page_text.splitlines():
            for match in URL_REGEX.finditer(line):
                raw_url = match.group(0)
                norm = normalize_url(raw_url)
                if norm in existing_urls:
                    continue
                existing_urls.add(norm)
                company, role, location = _extract_company_from_text_block(line)
                records.append(
                    self._build_record(
                        company_name=company,
                        raw_url=raw_url,
                        source_pdf=source_pdf,
                        page_num=page_num,
                        extraction_method=method,
                        role_title=role,
                        location=location,
                    )
                )
        return records

    def _build_record(
        self,
        company_name: str,
        raw_url: str,
        source_pdf: str,
        page_num: int,
        extraction_method: str,
        role_title: Optional[str] = None,
        location: Optional[str] = None,
        experience_stated: Optional[str] = None,
        job_type: Optional[str] = None,
        work_mode: Optional[str] = None,
        posted_date_raw: Optional[str] = None,
        stipend_or_salary: Optional[str] = None,
        pdf_score: Optional[float] = None,
        source_name: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> CompanyRecord:
        is_valid, err = validate_url(raw_url)
        norm_url = normalize_url(raw_url) if is_valid else raw_url.strip()
        category, platform = classify_url(raw_url)
        return CompanyRecord(
            company_name=company_name.strip(),
            url=raw_url.strip(),
            normalized_url=norm_url,
            link_category=category,
            ats_platform=platform,
            role_title=role_title.strip() if role_title else None,
            location=location.strip() if location else None,
            experience_stated=experience_stated.strip() if experience_stated else None,
            job_type=job_type.strip() if job_type else None,
            work_mode=work_mode.strip() if work_mode else None,
            posted_date_raw=posted_date_raw.strip() if posted_date_raw else None,
            stipend_or_salary=stipend_or_salary.strip() if stipend_or_salary else None,
            pdf_score=pdf_score,
            source_name=source_name.strip() if source_name else platform,
            source_pdf=source_pdf,
            source_pages=[page_num],
            extraction_method=extraction_method,
            is_valid_url=is_valid,
            validation_error=err,
            notes=notes,
        )

    def _deduplicate_records(self, records: Iterable[CompanyRecord]) -> list[CompanyRecord]:
        """Deduplicate by (company_name_lower, normalized_url) while merging source pages."""
        merged: dict[tuple[str, str], CompanyRecord] = {}
        for rec in records:
            key = (rec.company_name.lower(), rec.normalized_url.lower())
            if key not in merged:
                merged[key] = rec
            else:
                existing = merged[key]
                for p in rec.source_pages:
                    if p not in existing.source_pages:
                        existing.source_pages.append(p)
                existing.source_pages.sort()
                # Prefer richer metadata if missing on existing record
                for field in (
                    "role_title",
                    "location",
                    "experience_stated",
                    "job_type",
                    "work_mode",
                    "posted_date_raw",
                    "stipend_or_salary",
                    "pdf_score",
                    "source_name",
                    "notes",
                ):
                    if getattr(existing, field) is None and getattr(rec, field) is not None:
                        setattr(existing, field, getattr(rec, field))
        return list(merged.values())

    def export_csv(
        self,
        records: list[CompanyRecord],
        output_csv: Optional[Path] = None,
        report_csv: Optional[Path] = None,
    ) -> tuple[Path, Path]:
        """Write extracted_companies.csv and company_extraction_report.csv."""
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        main_path = output_csv or (OUTPUT_DIR / "extracted_companies.csv")
        rep_path = report_csv or (OUTPUT_DIR / "company_extraction_report.csv")

        fieldnames = [
            "company_name",
            "role_title",
            "location",
            "experience_stated",
            "job_type",
            "work_mode",
            "posted_date_raw",
            "stipend_or_salary",
            "pdf_score",
            "url",
            "normalized_url",
            "link_category",
            "ats_platform",
            "source_name",
            "source_pdf",
            "source_pages",
            "extraction_method",
            "is_valid_url",
            "validation_error",
            "notes",
            "extracted_at",
        ]

        with main_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
            for r in records:
                row = r.model_dump()
                row["link_category"] = r.link_category.value
                row["source_pages"] = ", ".join(str(p) for p in r.source_pages)
                writer.writerow(row)

        report_fields = [
            "company_name",
            "role_title",
            "normalized_url",
            "link_category",
            "ats_platform",
            "is_valid_url",
            "validation_error",
            "source_pages",
            "extraction_method",
        ]
        with rep_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=report_fields)
            writer.writeheader()
            for r in records:
                writer.writerow(
                    {
                        "company_name": r.company_name,
                        "role_title": r.role_title or "",
                        "normalized_url": r.normalized_url,
                        "link_category": r.link_category.value,
                        "ats_platform": r.ats_platform or "",
                        "is_valid_url": r.is_valid_url,
                        "validation_error": r.validation_error or "",
                        "source_pages": ", ".join(str(p) for p in r.source_pages),
                        "extraction_method": r.extraction_method,
                    }
                )

        logger.info("Exported %d deduplicated company records to %s", len(records), main_path)
        return main_path, rep_path


def find_input_pdfs(input_dir: Optional[Path] = None) -> list[Path]:
    """Find all PDFs in Input/ excluding CV PDFs."""
    directory = input_dir or INPUT_DIR
    if not directory.exists():
        return []
    return sorted(
        p for p in directory.glob("*.pdf")
        if "cv" not in p.stem.lower() and "resume" not in p.stem.lower()
    )
