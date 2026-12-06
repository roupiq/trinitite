from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from pypdf import PdfReader

if TYPE_CHECKING:
    from docling.document_converter import DocumentConverter


DEFAULT_MIN_CHARS = 200


def _readable_title(value: str) -> str:
    title = " ".join(value.split())
    return "" if re.fullmatch(r"[0-9a-f]{16}", title, re.IGNORECASE) else title


def build_converter(enable_ocr: bool) -> DocumentConverter:
    try:
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions
        from docling.document_converter import DocumentConverter, PdfFormatOption
    except ImportError as error:
        raise RuntimeError(
            "Docling is not installed. Install it with "
            "`python -m pip install -e '.[pdf-conversion]'`."
        ) from error

    pipeline_options = PdfPipelineOptions()
    pipeline_options.do_ocr = enable_ocr
    pipeline_options.do_table_structure = True
    pipeline_options.generate_page_images = False
    pipeline_options.generate_picture_images = True

    return DocumentConverter(
        format_options={
            InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline_options)
        }
    )


def _referenced_image_mode():
    try:
        from docling_core.types.doc import ImageRefMode
    except ImportError as error:
        raise RuntimeError(
            "Docling image export is unavailable. Install "
            "`python -m pip install -e '.[pdf-conversion]'`."
        ) from error
    return ImageRefMode.REFERENCED


def clean_markdown(text: str) -> str:
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip() + "\n"


def _read_metadata(pdf_path: Path) -> dict[str, object]:
    metadata_path = pdf_path.with_suffix(".json")
    if not metadata_path.is_file():
        return {}
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    if not isinstance(metadata, dict):
        raise ValueError(f"Invalid source metadata: {metadata_path}")
    return metadata


def _document_title(pdf_path: Path, metadata: dict[str, object], markdown: str) -> str:
    title = metadata.get("title")
    if isinstance(title, str) and title.strip():
        readable_title = _readable_title(title)
        if readable_title:
            return readable_title

    for line in markdown.splitlines():
        heading = re.match(r"^#{1,2}\s+(.+?)\s*#*\s*$", line)
        if heading:
            readable_title = _readable_title(heading.group(1))
            if readable_title:
                return readable_title

    pdf_title = PdfReader(pdf_path).metadata
    if pdf_title and pdf_title.title and pdf_title.title.strip():
        readable_title = _readable_title(pdf_title.title)
        if readable_title:
            return readable_title

    stem = pdf_path.stem
    if re.fullmatch(r"[0-9a-f]{16}", stem, re.IGNORECASE):
        return "Dokument PDF"
    return re.sub(r"[-_]+", " ", stem).strip() or "Dokument PDF"


def _figure_index(document: object) -> list[str]:
    index: list[str] = []
    for number, picture in enumerate(getattr(document, "pictures", []), 1):
        pages = sorted({provenance.page_no for provenance in picture.prov})
        captions = []
        for caption in picture.captions:
            text = caption.resolve(document).text.strip()
            if text:
                captions.append(text)
        page_label = ", ".join(f"s. {page}" for page in pages) or "strona nieznana"
        caption_label = "; ".join(captions) or "bez podpisu"
        index.append(f"- Ilustracja {number} ({page_label}): {caption_label}")
    return index


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            delete=False,
        ) as handle:
            temporary_path = handle.name
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, path)
    finally:
        if temporary_path is not None and os.path.exists(temporary_path):
            os.unlink(temporary_path)


def _publish_conversion(
    staging_dir: Path,
    markdown_path: Path,
    metadata_path: Path,
) -> None:
    asset_path = markdown_path.with_suffix("")
    asset_path = asset_path.with_name(f"{asset_path.name}_artifacts")
    staged_paths = (
        (staging_dir / markdown_path.name, markdown_path),
        (staging_dir / metadata_path.name, metadata_path),
        (staging_dir / asset_path.name, asset_path),
    )
    backups: list[tuple[Path, Path]] = []
    published: list[Path] = []
    try:
        for _, destination in staged_paths:
            if destination.exists():
                backup = staging_dir / f".previous-{destination.name}"
                os.replace(destination, backup)
                backups.append((backup, destination))
        for source, destination in staged_paths:
            os.replace(source, destination)
            published.append(destination)
    except BaseException:
        for destination in reversed(published):
            if destination.is_dir() and not destination.is_symlink():
                shutil.rmtree(destination)
            else:
                destination.unlink(missing_ok=True)
        for backup, destination in reversed(backups):
            if backup.exists():
                os.replace(backup, destination)
        raise


def process_pdfs(
    input_dir: Path,
    output_dir: Path,
    enable_ocr: bool = False,
    delete_originals: bool = False,
    min_chars: int = DEFAULT_MIN_CHARS,
    force: bool = False,
) -> int:
    if not input_dir.is_dir():
        raise FileNotFoundError(f"Input directory does not exist: {input_dir}")
    if min_chars < 1:
        raise ValueError("min_chars must be a positive integer.")

    pdf_files = sorted(
        (
            path
            for path in input_dir.rglob("*")
            if path.is_file() and path.suffix.lower() == ".pdf"
        ),
        key=lambda path: path.as_posix().casefold(),
    )
    if not pdf_files:
        print(f"Nie znaleziono plików PDF w: {input_dir}")
        return 0

    converter: DocumentConverter | None = None
    total_pdf_bytes = 0
    total_md_bytes = 0
    failed_files: list[str] = []
    skipped_empty: list[str] = []

    for index, pdf_path in enumerate(pdf_files, 1):
        relative_path = pdf_path.relative_to(input_dir)
        markdown_path = (output_dir / relative_path).with_suffix(".md")
        metadata_path = markdown_path.with_suffix(".json")
        pdf_size = pdf_path.stat().st_size

        if (
            not force
            and markdown_path.is_file()
            and metadata_path.is_file()
        ):
            print(f"[{index}/{len(pdf_files)}] Pominięto (już istnieje): {relative_path}")
            total_pdf_bytes += pdf_size
            total_md_bytes += markdown_path.stat().st_size
            continue

        print(
            f"[{index}/{len(pdf_files)}] Przetwarzam: {relative_path} "
            f"({pdf_size / 1024 / 1024:.2f} MB)..."
        )
        if converter is None:
            converter = build_converter(enable_ocr=enable_ocr)
        image_mode = _referenced_image_mode()
        try:
            source_metadata = _read_metadata(pdf_path)
            result = converter.convert(pdf_path)
            markdown_path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(
                dir=markdown_path.parent,
                prefix=".pdf-convert-",
            ) as temporary_directory:
                staging_dir = Path(temporary_directory)
                staged_markdown = staging_dir / markdown_path.name
                result.document.save_as_markdown(
                    staged_markdown,
                    image_mode=image_mode,
                    page_break_placeholder="<!-- page break -->",
                )
                staged_asset_dir = staging_dir / f"{markdown_path.stem}_artifacts"
                staged_asset_dir.mkdir(exist_ok=True)
                markdown = clean_markdown(
                    staged_markdown.read_text(encoding="utf-8")
                )
                if len(markdown.strip()) < min_chars:
                    message = (
                        f"Wynik ma tylko {len(markdown.strip())} znaków; "
                        "prawdopodobnie potrzebne jest OCR."
                    )
                    print(f"  [UWAGA] {message} Oryginał zachowany.")
                    skipped_empty.append(str(relative_path))
                    failed_files.append(str(relative_path))
                    continue

                figure_index = _figure_index(result.document)
                if figure_index:
                    markdown = (
                        markdown.rstrip()
                        + "\n\n## Indeks ilustracji\n\n"
                        + "\n".join(figure_index)
                        + "\n"
                    )
                title = _document_title(pdf_path, source_metadata, markdown)
                source_metadata["filename"] = markdown_path.name
                source_metadata["title"] = title
                source_metadata["converted_from"] = relative_path.as_posix()

                _atomic_write(staged_markdown, markdown)
                _atomic_write(
                    staging_dir / metadata_path.name,
                    json.dumps(
                        source_metadata,
                        ensure_ascii=False,
                        indent=2,
                    )
                    + "\n",
                )
                _publish_conversion(
                    staging_dir,
                    markdown_path,
                    metadata_path,
                )
            markdown_size = markdown_path.stat().st_size
            total_pdf_bytes += pdf_size
            total_md_bytes += markdown_size
            reduction = (1 - markdown_size / pdf_size) * 100 if pdf_size else 0
            print(
                f"  -> Zapisano: {markdown_path.name} "
                f"({markdown_size / 1024:.1f} KB | zmiana rozmiaru: {reduction:.1f}%)"
            )

            if delete_originals:
                pdf_path.unlink()
                print(f"  -> Usunięto oryginał: {pdf_path.name}")
        except Exception as error:
            failed_files.append(str(relative_path))
            print(f"  [BŁĄD] {relative_path}: {type(error).__name__}: {error}")

    print("\n" + "=" * 60)
    print(f"Łącznie PDF: {total_pdf_bytes / 1024 / 1024:.2f} MB")
    print(f"Łącznie MD:  {total_md_bytes / 1024 / 1024:.2f} MB")
    if total_pdf_bytes > 0:
        saved = (1 - total_md_bytes / total_pdf_bytes) * 100
        print(f"Zmiana rozmiaru łącznie: {saved:.1f}%")
    if skipped_empty:
        print(f"Pliki wymagające OCR ({len(skipped_empty)}):")
        for path in skipped_empty:
            print(f"  - {path}")
    if failed_files:
        print(f"Niepowodzenia ({len(failed_files)}):")
        for path in failed_files:
            print(f"  - {path}")
    return len(failed_files)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Konwertuje PDF-y do Markdowna i zachowuje metadane źródeł dla RAG."
    )
    parser.add_argument("input_dir", type=Path, help="Folder źródłowy z plikami PDF")
    parser.add_argument("output_dir", type=Path, help="Folder docelowy na pliki .md")
    parser.add_argument(
        "--ocr",
        action="store_true",
        help="Włącz OCR dla zeskanowanych PDF-ów (wolniejsze)",
    )
    parser.add_argument(
        "--min-chars",
        type=int,
        default=DEFAULT_MIN_CHARS,
        help=f"Minimalna długość wyniku (domyślnie: {DEFAULT_MIN_CHARS})",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Nadpisz istniejące pliki Markdown i metadane",
    )
    parser.add_argument(
        "--delete-originals",
        action="store_true",
        help="Usuń PDF po udanej konwersji i zapisie metadanych",
    )
    args = parser.parse_args(argv)
    try:
        failures = process_pdfs(
            input_dir=args.input_dir,
            output_dir=args.output_dir,
            enable_ocr=args.ocr,
            delete_originals=args.delete_originals,
            min_chars=args.min_chars,
            force=args.force,
        )
    except (FileNotFoundError, ValueError, RuntimeError) as error:
        parser.error(str(error))
    return int(failures > 0)


if __name__ == "__main__":
    sys.exit(main())
