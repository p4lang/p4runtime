#!/usr/bin/env python3

# SPDX-FileCopyrightText: 2026 The P4 Language Consortium & Devansh Singh
#
# SPDX-License-Identifier: Apache-2.0

"""Tests for asciidoclint.py. Run with: python3 tools/test_asciidoclint.py"""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout

import asciidoclint


DOC_TITLE = "= Example Spec : A Test Document\n"


def run_lint(body, keywords=None):
    asciidoclint.lint_state = asciidoclint.LintState()
    asciidoclint.lint_conf = asciidoclint.LintConf()
    if keywords:
        conf = {"keywords": [{"category": "test", "keywords": keywords}]}
        asciidoclint.lint_conf.build_from(io.StringIO(json.dumps(conf)))

    with tempfile.NamedTemporaryFile(
            mode="w", suffix=".adoc", delete=False) as f:
        f.write(DOC_TITLE)
        f.write(body)
        path = f.name

    try:
        out = io.StringIO()
        with redirect_stdout(out):
            asciidoclint.process_one(path)
        return out.getvalue(), asciidoclint.lint_state.errors_cnt
    finally:
        os.unlink(path)


class ContextAfterTitleTest(unittest.TestCase):

    def test_long_line_after_title_is_flagged(self):
        body = "x" * 100 + "\n"
        _, errors = run_lint(body)
        self.assertEqual(errors, 1)

    def test_long_line_before_title_is_ignored(self):
        asciidoclint.lint_state = asciidoclint.LintState()
        asciidoclint.lint_conf = asciidoclint.LintConf()
        with tempfile.NamedTemporaryFile(
                mode="w", suffix=".adoc", delete=False) as f:
            f.write(":some-long-attribute-value: " + ("y" * 100) + "\n")
            f.write(DOC_TITLE)
            path = f.name
        try:
            with redirect_stdout(io.StringIO()):
                asciidoclint.process_one(path)
            self.assertEqual(asciidoclint.lint_state.errors_cnt, 0)
        finally:
            os.unlink(path)

    def test_unbackticked_keyword_is_flagged(self):
        body = "The server must return NOT_FOUND in this case\n"
        _, errors = run_lint(body, keywords=["NOT_FOUND"])
        self.assertEqual(errors, 1)

    def test_backticked_keyword_is_not_flagged(self):
        body = "The server must return `NOT_FOUND` in this case\n"
        _, errors = run_lint(body, keywords=["NOT_FOUND"])
        self.assertEqual(errors, 0)


class ContextSkipHeadingsTest(unittest.TestCase):

    def test_long_heading_is_skipped(self):
        body = ("=== " + ("A very long section heading " * 5)).rstrip() + "\n"
        _, errors = run_lint(body)
        self.assertEqual(errors, 0)

    def test_long_line_after_heading_is_still_flagged(self):
        body = "=== A Short Heading\n" + ("z" * 100) + "\n"
        _, errors = run_lint(body)
        self.assertEqual(errors, 1)

    def test_hash_prefixed_line_is_not_treated_as_heading(self):
        body = "#" + ("a" * 100) + "\n"
        _, errors = run_lint(body)
        self.assertEqual(errors, 1)


class ContextSkipBlocksListingTest(unittest.TestCase):

    def test_long_line_inside_listing_block_is_skipped(self):
        body = "----\n" + ("x" * 100) + "\n----\n"
        _, errors = run_lint(body)
        self.assertEqual(errors, 0)

    def test_unbackticked_keyword_inside_listing_block_is_skipped(self):
        body = "----\nmessage WriteRequest {\n}\n----\n"
        _, errors = run_lint(body, keywords=["WriteRequest"])
        self.assertEqual(errors, 0)

    def test_long_line_after_listing_block_is_still_flagged(self):
        body = "----\ncode inside\n----\n" + ("y" * 100) + "\n"
        _, errors = run_lint(body)
        self.assertEqual(errors, 1)

    def test_long_table_row_is_skipped(self):
        body = "|===\n| " + ("a" * 100) + "\n|===\n"
        _, errors = run_lint(body)
        self.assertEqual(errors, 0)

    def test_long_block_attribute_line_is_skipped(self):
        body = "[.center,cols=\"2\"," + ("a" * 80) + "]\n"
        _, errors = run_lint(body)
        self.assertEqual(errors, 0)


class TrailingWhitespaceTest(unittest.TestCase):

    def test_trailing_whitespace_is_flagged(self):
        _, errors = run_lint("hello \n")
        self.assertEqual(errors, 1)

    def test_trailing_whitespace_on_last_line_without_newline_is_flagged(self):
        _, errors = run_lint("hello ")
        self.assertEqual(errors, 1)

    def test_last_line_without_newline_and_without_trailing_whitespace_is_not_flagged(self):
        _, errors = run_lint("hello")
        self.assertEqual(errors, 0)

    def test_blank_line_is_not_flagged(self):
        _, errors = run_lint("\n")
        self.assertEqual(errors, 0)


class BlockDelimiterTest(unittest.TestCase):

    def test_unclosed_listing_block_is_flagged(self):
        with self.assertRaises(asciidoclint.AsciidocFmtError):
            run_lint("----\nunclosed\n")

    def test_unclosed_table_is_flagged(self):
        with self.assertRaises(asciidoclint.AsciidocFmtError):
            run_lint("|===\n| cell\n")

    def test_unclosed_named_block_is_flagged(self):
        with self.assertRaises(asciidoclint.AsciidocFmtError):
            run_lint("~~~~ Begin Note\ncontent\n")

    def test_closed_named_block_is_accepted(self):
        body = "~~~~ Begin Note\ncontent\n~~~~ End Note\n"
        _, errors = run_lint(body)
        self.assertEqual(errors, 0)


class XrefTest(unittest.TestCase):

    def test_known_angle_bracket_target_is_accepted(self):
        body = "[#my-anchor]\nSome text.\n\nSee <<my-anchor>>.\n"
        _, errors = run_lint(body)
        self.assertEqual(errors, 0)

    def test_unknown_angle_bracket_target_is_flagged(self):
        _, errors = run_lint("See <<no-such-anchor>>.\n")
        self.assertEqual(errors, 1)

    def test_hash_prefixed_target_is_accepted(self):
        body = "[#my-anchor]\nSome text.\n\nSee <<#my-anchor>>.\n"
        _, errors = run_lint(body)
        self.assertEqual(errors, 0)

    def test_unknown_xref_macro_target_is_flagged(self):
        _, errors = run_lint("See xref:no-such-anchor[here].\n")
        self.assertEqual(errors, 1)

    def test_forward_reference_is_accepted(self):
        body = "See <<later-anchor>>.\n\n[#later-anchor]\nSome text.\n"
        _, errors = run_lint(body)
        self.assertEqual(errors, 0)

    def test_inter_document_xref_is_ignored(self):
        _, errors = run_lint("See xref:other.adoc#some-anchor[there].\n")
        self.assertEqual(errors, 0)

    def test_duplicate_anchor_is_flagged(self):
        body = "[#dup-anchor]\nOne.\n\n[#dup-anchor]\nTwo.\n"
        _, errors = run_lint(body)
        self.assertEqual(errors, 1)

    def test_inline_anchor_with_reftext_is_accepted(self):
        body = "[[my-anchor,Some reftext]]\nText.\n\nSee <<my-anchor>>.\n"
        _, errors = run_lint(body)
        self.assertEqual(errors, 0)

    def test_anchor_macro_is_accepted(self):
        body = "anchor:my-anchor[]Text.\n\nSee <<my-anchor>>.\n"
        _, errors = run_lint(body)
        self.assertEqual(errors, 0)

    def test_anchor_inside_listing_block_is_not_registered(self):
        body = "----\n[#hidden-anchor]\n----\n\nSee <<hidden-anchor>>.\n"
        _, errors = run_lint(body)
        self.assertEqual(errors, 1)

    def test_reference_inside_listing_block_is_ignored(self):
        body = "----\nSee <<nothing>>.\n----\n"
        _, errors = run_lint(body)
        self.assertEqual(errors, 0)

    def test_reference_in_table_is_checked(self):
        body = "|===\n| See <<nothing>>\n|===\n"
        _, errors = run_lint(body)
        self.assertEqual(errors, 1)


class InlineCodeSpanTest(unittest.TestCase):

    def test_balanced_backticks_are_accepted(self):
        _, errors = run_lint("Some `code` here.\n")
        self.assertEqual(errors, 0)

    def test_unbalanced_backticks_are_flagged(self):
        _, errors = run_lint("Some `code here.\n")
        self.assertEqual(errors, 1)

    def test_code_span_split_across_lines_is_flagged(self):
        body = "Some `repeated StructuredAnnotation\nstructured_annotations` here.\n"
        _, errors = run_lint(body)
        self.assertEqual(errors, 2)

    def test_escaped_backtick_is_not_counted(self):
        _, errors = run_lint("A literal \\` character.\n")
        self.assertEqual(errors, 0)

    def test_code_span_with_trailing_space_is_flagged(self):
        _, errors = run_lint("The `Read `response message.\n")
        self.assertEqual(errors, 1)

    def test_code_span_with_leading_space_is_flagged(self):
        _, errors = run_lint("The ` experimental` field.\n")
        self.assertEqual(errors, 1)

    def test_backticks_inside_listing_block_are_ignored(self):
        body = "----\n```\n----\n"
        _, errors = run_lint(body)
        self.assertEqual(errors, 0)


class TabTest(unittest.TestCase):

    def test_tab_in_prose_is_flagged(self):
        _, errors = run_lint("hello\tworld\n")
        self.assertEqual(errors, 1)

    def test_tab_in_listing_block_is_ignored(self):
        body = "----\n\tindented code\n----\n"
        _, errors = run_lint(body)
        self.assertEqual(errors, 0)


class ShortLineTest(unittest.TestCase):

    def test_short_line_is_not_flagged(self):
        _, errors = run_lint("This is a short, unremarkable line.\n")
        self.assertEqual(errors, 0)


if __name__ == "__main__":
    unittest.main()
