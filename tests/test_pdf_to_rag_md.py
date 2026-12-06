import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from trinitite.knowledge import LocalKnowledgeBase
from trinitite.pdf_to_rag_md import clean_markdown, process_pdfs


class FakeDocument:
    def __init__(self, markdown: str) -> None:
        self.markdown = markdown
        self.pictures = [
            SimpleNamespace(
                prov=[SimpleNamespace(page_no=4)],
                captions=[
                    SimpleNamespace(
                        resolve=lambda _document: SimpleNamespace(
                            text="Schemat przygotowania"
                        )
                    )
                ],
            )
        ]

    def save_as_markdown(
        self,
        filename: Path,
        *,
        image_mode,
        page_break_placeholder: str,
    ) -> None:
        assets = filename.with_suffix("")
        assets = assets.with_name(f"{assets.name}_artifacts")
        assets.mkdir()
        (assets / "image_000000_fake.png").write_bytes(b"image")
        filename.write_text(
            self.markdown
            + f"\n\n![Schemat]({assets.name}/image_000000_fake.png)"
            + f"\n\n{page_break_placeholder}",
            encoding="utf-8",
        )


class FakeConverter:
    def __init__(self, markdown: str) -> None:
        self.markdown = markdown
        self.calls = 0

    def convert(self, path: Path):
        self.calls += 1
        return SimpleNamespace(document=FakeDocument(self.markdown))


class PdfToRagMarkdownTests(unittest.TestCase):
    def test_clean_markdown_preserves_images_and_collapses_blank_lines(self):
        result = clean_markdown(
            "# Title\n\n\n![diagram](guide_artifacts/image.png)\n\n<!-- image -->"
        )

        self.assertEqual(
            result,
            "# Title\n\n![diagram](guide_artifacts/image.png)\n\n<!-- image -->\n",
        )

    def test_converts_uppercase_pdf_and_preserves_source_metadata(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            input_dir = root / "pdfs"
            output_dir = root / "markdown"
            pdf = input_dir / "nested" / "d92b4a6f1c8e7390.PDF"
            pdf.parent.mkdir(parents=True)
            pdf.write_bytes(b"fake pdf")
            pdf.with_suffix(".json").write_text(
                json.dumps(
                    {
                        "url": "https://www.gov.pl/attachment/guide-id",
                        "title": "Poradnik bezpieczeństwa",
                        "filename": pdf.name,
                    }
                ),
                encoding="utf-8",
            )
            converter = FakeConverter(
                "# Converted title\n\nTreść źródła. <!-- image -->"
            )

            with (
                patch(
                    "trinitite.pdf_to_rag_md.build_converter",
                    return_value=converter,
                ),
                patch(
                    "trinitite.pdf_to_rag_md._referenced_image_mode",
                    return_value="referenced",
                ),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                failures = process_pdfs(input_dir, output_dir, min_chars=1)

            markdown = output_dir / "nested" / "d92b4a6f1c8e7390.md"
            markdown_text = markdown.read_text(encoding="utf-8")
            image_asset = (
                output_dir
                / "nested"
                / "d92b4a6f1c8e7390_artifacts"
                / "image_000000_fake.png"
            )
            image_asset_exists = image_asset.is_file()
            metadata = json.loads(markdown.with_suffix(".json").read_text())
            original_exists = pdf.is_file()
            _, section, title = LocalKnowledgeBase._read_document(markdown)
            source_url = LocalKnowledgeBase.source_url(markdown)

        self.assertEqual(failures, 0)
        self.assertEqual(converter.calls, 1)
        self.assertIn("Treść źródła.", markdown_text)
        self.assertIn("![Schemat](d92b4a6f1c8e7390_artifacts/image_000000_fake.png)", markdown_text)
        self.assertIn("<!-- image -->", markdown_text)
        self.assertIn("s. 4", markdown_text)
        self.assertIn("Schemat przygotowania", markdown_text)
        self.assertTrue(image_asset_exists)
        self.assertEqual(metadata["url"], "https://www.gov.pl/attachment/guide-id")
        self.assertEqual(metadata["title"], "Poradnik bezpieczeństwa")
        self.assertEqual(metadata["filename"], markdown.name)
        self.assertEqual(metadata["converted_from"], "nested/d92b4a6f1c8e7390.PDF")
        self.assertEqual(section, "Poradnik bezpieczeństwa")
        self.assertEqual(title, "Poradnik bezpieczeństwa")
        self.assertEqual(source_url, "https://www.gov.pl/attachment/guide-id")
        self.assertTrue(original_exists)

    def test_short_conversion_keeps_original_even_when_delete_requested(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            input_dir = root / "pdfs"
            input_dir.mkdir()
            pdf = input_dir / "scan.pdf"
            pdf.write_bytes(b"fake pdf")

            with (
                patch(
                    "trinitite.pdf_to_rag_md.build_converter",
                    return_value=FakeConverter("short"),
                ),
                patch(
                    "trinitite.pdf_to_rag_md._referenced_image_mode",
                    return_value="referenced",
                ),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                failures = process_pdfs(
                    input_dir,
                    root / "markdown",
                    delete_originals=True,
                )
            original_exists = pdf.is_file()
            markdown_exists = (root / "markdown" / "scan.md").exists()

        self.assertEqual(failures, 1)
        self.assertTrue(original_exists)
        self.assertFalse(markdown_exists)

    def test_deletes_original_only_after_markdown_and_metadata_are_written(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            input_dir = root / "pdfs"
            input_dir.mkdir()
            pdf = input_dir / "guide.pdf"
            pdf.write_bytes(b"fake pdf")

            with (
                patch(
                    "trinitite.pdf_to_rag_md.build_converter",
                    return_value=FakeConverter("# Guide\nConverted text."),
                ),
                patch(
                    "trinitite.pdf_to_rag_md._referenced_image_mode",
                    return_value="referenced",
                ),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                failures = process_pdfs(
                    input_dir,
                    root / "markdown",
                    delete_originals=True,
                    min_chars=1,
                )
            markdown = root / "markdown" / "guide.md"
            output_metadata = markdown.with_suffix(".json")
            original_exists = pdf.exists()
            outputs_exist = markdown.is_file() and output_metadata.is_file()

        self.assertEqual(failures, 0)
        self.assertFalse(original_exists)
        self.assertTrue(outputs_exist)

    def test_existing_conversion_skips_docling_unless_forced(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            input_dir = root / "pdfs"
            output_dir = root / "markdown"
            input_dir.mkdir()
            pdf = input_dir / "guide.pdf"
            pdf.write_bytes(b"fake pdf")
            markdown = output_dir / "guide.md"
            metadata = output_dir / "guide.json"
            markdown.parent.mkdir()
            markdown.write_text("Old conversion", encoding="utf-8")
            metadata.write_text('{"title":"Guide"}', encoding="utf-8")

            with (
                patch("trinitite.pdf_to_rag_md.build_converter") as build_converter,
                patch(
                    "trinitite.pdf_to_rag_md._referenced_image_mode",
                    return_value="referenced",
                ),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                failures = process_pdfs(input_dir, output_dir)
            build_converter.assert_not_called()

            converter = FakeConverter("# New conversion\nEnough text.")
            with (
                patch(
                    "trinitite.pdf_to_rag_md.build_converter",
                    return_value=converter,
                ),
                patch(
                    "trinitite.pdf_to_rag_md._referenced_image_mode",
                    return_value="referenced",
                ),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                failures = process_pdfs(
                    input_dir,
                    output_dir,
                    min_chars=1,
                    force=True,
                )
            markdown_text = markdown.read_text(encoding="utf-8")

        self.assertEqual(failures, 0)
        self.assertEqual(converter.calls, 1)
        self.assertIn("New conversion", markdown_text)


if __name__ == "__main__":
    unittest.main()
