"""Verify source and history stay separate in editable diff projections."""

import unittest

from slate.editor_diff_model import compact_rows, project_diff


class EditorDiffModelTest(unittest.TestCase):
    """Exercise replacements, Unicode, line endings and protected historical rows."""

    def test_ignore_whitespace_compares_keys_without_normalizing_source_rows(self) -> None:
        """Ignore formatting anywhere in each line while retaining the exact current-file bytes."""

        for before, current in (("    value = 1;\n", "\tvalue=1;  \n"),
                                ('text = "a b";\n', 'text="ab";\n'),
                                ("value\r\n", "value\n"), ("value\n", "value")):
            with self.subTest(before=before, current=current):
                rows = project_diff(before, current, ignore_whitespace=True)
                self.assertTrue(all(row.kind == "equal" for row in rows))
                self.assertEqual("".join(row.text for row in rows), current)
                self.assertTrue(any(row.kind != "equal" for row in project_diff(before, current)))

    def test_ignore_whitespace_keeps_empty_line_additions_and_real_changes(self) -> None:
        """Ignore-whitespace differs from ignoring empty lines or joining/splitting lines."""

        for before, current in (("a\nb\n", "a\n \nb\n"), ("a b\n", "a\nb\n"),
                                ("value=12;\n", "  value = 14;\n")):
            with self.subTest(before=before, current=current):
                rows = project_diff(before, current, ignore_whitespace=True)
                self.assertTrue(any(row.kind != "equal" for row in rows))
                self.assertEqual("".join(row.text for row in rows if row.new_line is not None), current)


    def test_repetitive_markdown_keeps_one_checkbox_change_local(self) -> None:
        """Repeated Markdown lines must not turn one edit into a whole-file diff."""

        before = "# Checklist\n\n" + "## Task\n\n- [ ] Verify\n- [ ] Publish\n\n" * 60
        current = before.replace("- [ ] Verify", "- [x] Verify", 1)
        for ignore in (False, True):
            with self.subTest(ignore_whitespace=ignore):
                rows = project_diff(before, current, ignore_whitespace=ignore)
                self.assertEqual(sum(row.kind == "removed" for row in rows), 1)
                self.assertEqual(sum(row.kind == "added" for row in rows), 1)
                compact = compact_rows(rows)
                self.assertLess(len(compact), 15)
                self.assertTrue(any(row.kind == "omitted" for row in compact))
                self.assertEqual("".join(row.text for row in rows if row.new_line is not None), current)

    def test_repetitive_markdown_between_distant_edits_stays_unchanged(self) -> None:
        """Frequent lines remain anchors even without a shared prefix or suffix."""

        before = "# Checklist\n\n" + "## Task\n\n- [ ] Verify\n- [ ] Publish\n\n" * 60 + "End\n"
        current = before.replace("# Checklist\n", "# Release checklist\n").removesuffix("End\n") + "Completed\n"
        for ignore in (False, True):
            with self.subTest(ignore_whitespace=ignore):
                rows = project_diff(before, current, ignore_whitespace=ignore)
                self.assertEqual(sum(row.kind == "removed" for row in rows), 2)
                self.assertEqual(sum(row.kind == "added" for row in rows), 2)
                self.assertLess(len(compact_rows(rows)), 15)
                self.assertEqual("".join(row.text for row in rows if row.new_line is not None), current)
                self.assertEqual("".join(row.text for row in rows if row.old_line is not None), before)

    def test_unicode_crlf_and_missing_final_newline_survive(self) -> None:
        """Projection never normalizes the source's line endings or characters."""

        current = "è\r\nlast"
        rows = project_diff("old\r\nlast", current)
        self.assertEqual("".join(row.text for row in rows if row.new_line is not None), current)

    def test_new_and_deleted_files(self) -> None:
        """An empty baseline supports new files and an empty source keeps history readonly."""

        self.assertEqual(project_diff("", "new")[0].kind, "added")
        rows = project_diff("old", "")
        self.assertEqual(rows[0].kind, "removed")
