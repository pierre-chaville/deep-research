import json
import unittest

import httpx

from rett.extraction import ExtractedStudy, ExtractionError, extract, ground
from rett.models import SourceRecord
from rett.passages import abstract_passages, full_text_passages, trial_passages

# These are synthetic records and findings for the adult communication benchmark.
STUDY = SourceRecord(
    title="Synthetic eye-gaze communication study",
    source="PubMed",
    pmid="00000000",
    url="https://example.org/studies/example",
    abstract=(
        "Adults and children participated. Communication score increased by 2 points "
        "in the combined cohort. Adult subgroup results were not reported."
    ),
)
LOCATOR = "Abstract"


def excerpt(quote, locator=LOCATOR):
    return {"quote": quote, "locator": locator}


def draft(result=None):
    return {
        "study_type": None,
        "phase": None,
        "population": None,
        "intervention": None,
        "regimen": None,
        "mechanism": None,
        "limitations": None,
        "adult_relevance": excerpt("Adult subgroup results were not reported."),
        "findings": [
            {
                "endpoint": excerpt("Communication score"),
                "result": result or excerpt(STUDY.abstract.split(". ")[1] + "."),
                "effect_size": None,
                "significance": None,
                "uncertainty": None,
            }
        ],
    }


class ExtractionTests(unittest.TestCase):
    def run_extraction(self, parsed, finish_reason="stop"):
        def respond(request):
            payload = json.loads(request.content)
            self.assertEqual(request.headers["Authorization"], "Bearer synthetic-key")
            self.assertTrue(payload["provider"]["require_parameters"])
            self.assertEqual(payload["response_format"]["type"], "json_schema")
            return httpx.Response(
                200,
                json={
                    "model": "synthetic/model",
                    "choices": [
                        {
                            "finish_reason": finish_reason,
                            "message": {"content": json.dumps(parsed)},
                        }
                    ],
                },
            )

        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            return extract(
                client, "synthetic-key", "synthetic/model", STUDY, abstract_passages(STUDY)
            )

    def test_mixed_age_results_keep_the_combined_cohort(self):
        run = self.run_extraction(draft())
        self.assertIn("combined cohort", run.study.findings[0].result)
        self.assertIsNone(run.study.findings[0].significance)
        self.assertEqual(run.study.adult_relevance, "Adult subgroup results were not reported.")
        self.assertEqual(run.field_evidence["adult_relevance"].identifier, "PMID:00000000")
        self.assertEqual(run.model, "synthetic/model")

    def test_unmatched_quote_and_unknown_locator_are_rejected(self):
        for result in (
            excerpt("Communication improved by 8 points in adults."),
            excerpt("Communication score", "Table 99"),
        ):
            with self.subTest(result=result), self.assertRaises(ExtractionError):
                self.run_extraction(draft(result))

    def test_incomplete_or_invalid_model_output_is_rejected(self):
        with self.assertRaises(ExtractionError):
            self.run_extraction(draft(), finish_reason="length")
        with self.assertRaises(ExtractionError):
            self.run_extraction(draft() | {"unexpected_field": "example"})

    def test_jats_paragraph_and_table_locators(self):
        xml = """<article><front><article-meta>
          <article-id pub-id-type="pmid">00000000</article-id>
          </article-meta></front><body><sec><p>Adults and <italic>children</italic> enrolled.</p>
          <table-wrap><label>Table 1</label><table><thead><tr><th>Endpoint</th><th>Change</th></tr>
          </thead><tbody><tr><td>Communication score</td><td>2 points</td></tr></tbody></table>
          </table-wrap></sec></body></article>"""
        prose, table = full_text_passages(xml, STUDY, "PMC00000000")
        self.assertEqual(prose.text, "Adults and children enrolled.")
        self.assertEqual(table.locator, "Table 1, row 1")
        self.assertIn("Communication score | 2 points", table.text)
        self.assertTrue(table.quantitative)
        with self.assertRaises(ValueError):
            full_text_passages(xml.replace("00000000", "99999999"), STUDY, "PMC00000000")

    def test_registry_preserves_planned_outcome_and_result_paths(self):
        study = SourceRecord(
            title="Synthetic trial",
            source="ClinicalTrials.gov",
            trial_id="NCT00000000",
            url="https://example.org/studies/trial",
        )
        passages = trial_passages(
            {
                "protocolSection": {
                    "identificationModule": {"nctId": study.trial_id},
                    "outcomesModule": {"primaryOutcomes": [{"measure": "Communication score"}]},
                    "contactsLocationsModule": {"centralContacts": [{"name": "Example contact"}]},
                },
                "resultsSection": {
                    "outcomeMeasuresModule": {"outcomeMeasures": [{"title": "Score"}]}
                },
            },
            study,
        )
        self.assertEqual(len(passages), 2)
        self.assertEqual(
            passages[0].locator, "protocolSection/outcomesModule/primaryOutcomes/0/measure"
        )
        self.assertFalse(passages[0].quantitative)
        self.assertTrue(passages[1].quantitative)
        planned = excerpt(passages[0].text, passages[0].locator)
        data = draft(planned)
        data["adult_relevance"] = None
        data["findings"][0]["endpoint"] = planned
        with self.assertRaisesRegex(ExtractionError, "posted results section"):
            ground(study, passages, ExtractedStudy.model_validate(data), "synthetic/model")
