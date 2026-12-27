import unittest

from gene_research.verify import QuoteNotFound, normalize, verify_quote

# Synthetic source text; no real study findings.
TEXT = (
    "Participants used an “eye‑gaze” device.\n"
    "Scores improved over 8–12 weeks in the rehabili-\n  tation arm and the MECP2-\nnull mice."
)


class VerifyTests(unittest.TestCase):
    def test_exact_match_reports_original_offsets(self):
        match = verify_quote("device.", TEXT)
        self.assertEqual(match.verification, "exact")
        self.assertEqual(TEXT[match.start : match.end], "device.")

    def test_typographic_quotes_dashes_and_whitespace_are_normalized(self):
        match = verify_quote('used an "eye-gaze"   device. Scores improved over 8-12 weeks', TEXT)
        self.assertEqual(match.verification, "normalized")
        self.assertEqual(
            TEXT[match.start : match.end],
            "used an “eye‑gaze” device.\nScores improved over 8–12 weeks",
        )

    def test_hyphenation_at_line_breaks_is_rejoined_or_kept(self):
        joined = verify_quote("in the rehabilitation arm", TEXT)
        self.assertEqual(TEXT[joined.start : joined.end], "in the rehabili-\n  tation arm")
        kept = verify_quote("the MECP2-null mice.", TEXT)
        self.assertEqual(TEXT[kept.start : kept.end], "the MECP2-\nnull mice.")

    def test_ligatures_combining_marks_and_soft_hyphens(self):
        text = "The étude ﬁndings were con­firmed."
        match = verify_quote("The étude findings were confirmed.", text)
        self.assertEqual(match.verification, "normalized")
        self.assertEqual((match.start, match.end), (0, len(text)))

    def test_missing_or_paraphrased_quotes_are_rejected(self):
        for quote in ("", "   ", "Scores improved over 12 weeks", "eye gaze device"):
            with self.subTest(quote=quote), self.assertRaises(QuoteNotFound):
                verify_quote(quote, TEXT)

    def test_case_is_not_folded(self):
        with self.assertRaises(QuoteNotFound):
            verify_quote("PARTICIPANTS used", TEXT)

    def test_normalize_maps_each_character_back(self):
        text, starts, ends = normalize("a —  b")
        self.assertEqual(text, "a - b")
        self.assertEqual(len(starts), len(text))
        self.assertEqual((starts[-1], ends[-1]), (5, 6))


if __name__ == "__main__":
    unittest.main()
