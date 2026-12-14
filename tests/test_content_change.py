import unittest

from src.hdfr.collection.algorithm.content_change import compare_content


class ContentChangeTests(unittest.TestCase):
    def test_identical_payload_is_no_meaningful_change(self):
        result = compare_content(b"<html><body><p>Hello</p></body></html>",
                                 b"<html><body><p>Hello</p></body></html>")
        self.assertEqual(result["classification"], "No Meaningful Change")
        self.assertTrue(result["byte_identical"])

    def test_css_or_layout_change_with_same_visible_text_is_formatting_only(self):
        before = b'<html><body><p class="old">Hello world</p></body></html>'
        after = b'<html><body><p class="new" style="color:red">Hello world</p></body></html>'
        result = compare_content(before, after)
        self.assertEqual(result["classification"], "Formatting-Only Change")

    def test_inserted_text_is_content_addition(self):
        before = b"<html><body><p>Project started</p></body></html>"
        after = b"<html><body><p>Project started in 2024</p></body></html>"
        result = compare_content(before, after)
        self.assertEqual(result["classification"], "Content Addition")
        self.assertTrue(result["added_spans"])

    def test_removed_text_is_content_deletion(self):
        before = b"<html><body><p>Project started in 2024</p></body></html>"
        after = b"<html><body><p>Project started</p></body></html>"
        result = compare_content(before, after)
        self.assertEqual(result["classification"], "Content Deletion")
        self.assertTrue(result["deleted_spans"])


if __name__ == "__main__":
    unittest.main()
