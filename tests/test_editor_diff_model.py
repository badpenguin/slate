"""Verify source and history stay separate in editable diff projections."""

import unittest

from slate.editor_diff_model import project_diff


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
