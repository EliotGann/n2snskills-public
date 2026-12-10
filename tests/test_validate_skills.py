"""Unit tests for the frontmatter checks in scripts/validate_skills.py.

Run with: python3 -m unittest discover -s tests
"""

import importlib.util
import pathlib
import unittest

_SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "validate_skills.py"
_spec = importlib.util.spec_from_file_location("validate_skills", _SCRIPT)
vs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vs)


class FlowDepth(unittest.TestCase):
    def test_returns_depth_and_open_quote(self):
        self.assertEqual(vs.flow_depth('{a: "x [ y'), (1, '"'))
        self.assertEqual(vs.flow_depth("{a: [1, 2]}"), (0, ""))

    def test_state_carries_over_to_the_next_line(self):
        depth, quote = vs.flow_depth('{note: "line one')
        self.assertEqual(
            vs.flow_depth('  a literal [ bracket"}', depth, quote), (0, "")
        )

    def test_apostrophe_in_a_plain_word_is_not_a_quote(self):
        self.assertEqual(vs.flow_depth("{a: don't}"), (0, ""))

    def test_escaped_single_quote(self):
        self.assertEqual(vs.flow_depth("{a: 'it''s ] fine'}"), (0, ""))

    def test_hash_inside_quotes_is_not_a_comment(self):
        self.assertEqual(vs.flow_depth('{a: "x # y", b: [1]}'), (0, ""))


class MultilineQuotedFlow(unittest.TestCase):
    def check_same_as_single_line(self, quote):
        multi = [
            f"metadata: {{note: {quote}line one",
            f"  a literal [ bracket{quote}}}",
        ]
        single = [f"metadata: {{note: {quote}line one a literal [ bracket{quote}}}"]
        self.assertEqual(vs.yaml_problems(single), [])
        self.assertEqual(vs.yaml_problems(multi), vs.yaml_problems(single))

    def test_double_quoted_value_with_a_bracket_on_the_second_line(self):
        self.check_same_as_single_line('"')

    def test_single_quoted_value_with_a_bracket_on_the_second_line(self):
        self.check_same_as_single_line("'")

    def test_quote_still_open_at_the_end_is_reported(self):
        problems = vs.yaml_problems(['metadata: {note: "line one', "  more text"])
        self.assertEqual(len(problems), 1)
        self.assertIn("unclosed quoted string", problems[0])

    def test_unclosed_bracket_is_still_reported(self):
        problems = vs.yaml_problems(["metadata: [a, b", "  c"])
        self.assertEqual(len(problems), 1)
        self.assertIn("unclosed '['", problems[0])


class QuotedListItems(unittest.TestCase):
    def test_colon_space_inside_a_quoted_item_is_not_a_key_separator(self):
        for quote in ('"', "'"):
            with self.subTest(quote=quote):
                lines = ["tags:", f"  - {quote}note: [{quote}"]
                self.assertEqual(vs.yaml_problems(lines), [])

    def test_column_0_quoted_item(self):
        self.assertEqual(vs.yaml_problems(["tags:", '- "note: ["', "name: x"]), [])

    def test_escaped_quote_in_an_item(self):
        self.assertEqual(vs.yaml_problems(["tags:", '  - "a \\" [ b"']), [])
        self.assertEqual(vs.yaml_problems(["tags:", "  - 'it''s [ fine'"]), [])

    def test_quoted_key_is_still_recognised(self):
        for quote in ('"', "'"):
            with self.subTest(quote=quote):
                key = f"{quote}a: b{quote}"
                self.assertEqual(vs.yaml_problems([f"  {key}: [1,", "  2]"]), [])
                problems = vs.yaml_problems([f"  {key}: [1,", "  2"])
                self.assertEqual(len(problems), 1)
                self.assertIn("unclosed '['", problems[0])

    def test_value_of(self):
        self.assertEqual(vs.value_of('  - "note: ["'), '"note: ["')
        self.assertEqual(vs.value_of('  "a: b": [1,'), "[1,")
        self.assertEqual(vs.value_of("  key: value"), "value")
        self.assertEqual(vs.value_of("  - key: [a"), "[a")


class QuotedScalarsOverSeveralLines(unittest.TestCase):
    def check_same_as_single_line(self, quote):
        multi = [f"metadata: {quote}Usage:", f"  [optional argument{quote}"]
        single = [f"metadata: {quote}Usage: [optional argument{quote}"]
        self.assertEqual(vs.yaml_problems(single), [])
        self.assertEqual(vs.yaml_problems(multi), vs.yaml_problems(single))

    def test_double_quoted_scalar_with_a_bracket_on_the_next_line(self):
        self.check_same_as_single_line('"')

    def test_single_quoted_scalar_with_a_bracket_on_the_next_line(self):
        self.check_same_as_single_line("'")

    def test_text_after_the_closing_quote_is_not_a_collection(self):
        lines = ['metadata: "line one', '  two" [', "name: x"]
        self.assertEqual(vs.yaml_problems(lines), [])

    def test_scalar_left_open_is_reported(self):
        problems = vs.yaml_problems(['description: "never closed', "  more text"])
        self.assertEqual(len(problems), 1)
        self.assertIn("unclosed quoted string", problems[0])
        self.assertNotIn("flow collection", problems[0])

    def test_next_key_after_a_closed_scalar_is_checked_again(self):
        lines = ['description: "a', '  b"', "description: a: b"]
        self.assertEqual(len(vs.yaml_problems(lines)), 1)


class EarlierBehaviour(unittest.TestCase):
    def test_multiline_flow_closing_at_column_0(self):
        self.assertEqual(
            vs.yaml_problems(["tags: [", "  a,", "  b", "]", "name: x"]), []
        )

    def test_block_scalar_body_is_skipped(self):
        lines = ["description: >", "  a [ bracket and: a colon", "name: x"]
        self.assertEqual(vs.yaml_problems(lines), [])

    def test_unquoted_value_with_colon_space_is_reported(self):
        problems = vs.yaml_problems(["description: a: b"])
        self.assertEqual(len(problems), 1)
        self.assertIn("must not contain ': '", problems[0])

    def test_plain_continuation_with_colon_space_is_reported(self):
        problems = vs.yaml_problems(["description: first", "  second: third"])
        self.assertEqual(len(problems), 1)
        self.assertIn("continues an unquoted value", problems[0])

    def test_unindented_continuation_is_reported(self):
        problems = vs.yaml_problems(["description: first", "second"])
        self.assertEqual(len(problems), 1)


if __name__ == "__main__":
    unittest.main()
