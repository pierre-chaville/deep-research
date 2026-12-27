import json
import unittest

import httpx

from gene_research.extraction import (
    MAX_REPAIRS,
    DraftExtraction,
    ExtractionError,
    extract,
    ground,
    publication_status,
)
from gene_research.http import HttpGateway
from gene_research.llm import LLMError, OpenRouter, Usage, usage_from
from gene_research.models import SourceRecord
from gene_research.passages import abstract_passages, full_text_passages, trial_passages

# These are synthetic records and findings for the adult communication benchmark.
STUDY = SourceRecord(
    title="Synthetic eye-gaze communication study",
    source="PubMed",
    pmid="00000000",
    url="https://example.org/studies/example",
    abstract=(
        "Adults and children participated. Communication score increased by 2 points "
        "in the combined cohort. Adult subgroup results were not reported. "
        "Participants used an “eye-gaze” device twice weekly."
    ),
)
LOCATOR = "Abstract"


def excerpt(quote, locator=LOCATOR):
    return {"quote": quote, "locator": locator}


def draft(result=None, **changes):
    return {
        "study_design": {"value": "observational", "excerpt": excerpt("Adults and children")},
        "evidence_basis": None,
        "age_group": {"value": "mixed", "excerpt": excerpt("Adults and children participated.")},
        "population": None,
        "interventions": [
            {
                "name": excerpt('"eye-gaze" device'),
                "regimen": excerpt("twice weekly"),
                "modality": "assistive_device",
            }
        ],
        "mechanisms": [],
        "limitations": None,
        "adult_relevance": excerpt("Adult subgroup results were not reported."),
        "findings": [
            {
                "endpoint": excerpt("Communication score"),
                "endpoint_domain": "communication",
                "result": result or excerpt(STUDY.abstract.split(". ")[1] + "."),
                "effect_size": None,
                "significance": None,
                "uncertainty": None,
            }
        ],
    } | changes


def completion(content, finish_reason="stop", usage=None):
    return {
        "model": "synthetic/model-2026",
        "choices": [{"finish_reason": finish_reason, "message": {"content": content}}],
        "usage": usage or {"prompt_tokens": 100, "completion_tokens": 20, "cost": 0.001},
    }


class ExtractionTests(unittest.TestCase):
    def run_extraction(self, *outputs, study=STUDY, passages=None):
        """Serve one synthetic completion per model call, in order."""
        self.requests = []
        replies = iter(outputs)

        def respond(request):
            payload = json.loads(request.content)
            self.requests.append(payload)
            self.assertEqual(request.headers["Authorization"], "Bearer synthetic-key")
            self.assertTrue(payload["provider"]["require_parameters"])
            self.assertTrue(payload["response_format"]["json_schema"]["strict"])
            reply = next(replies)
            body = reply if isinstance(reply, dict) and "choices" in reply else None
            return httpx.Response(200, json=body or completion(json.dumps(reply)))

        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            llm = OpenRouter(HttpGateway(client, sleep=lambda _: None), "synthetic-key")
            return extract(llm, "synthetic/model", study, passages or abstract_passages(study))

    def test_mixed_age_results_keep_the_combined_cohort(self):
        outcome = self.run_extraction(draft())
        self.assertEqual(outcome.status, "accepted")
        self.assertEqual((outcome.attempts, outcome.model), (1, "synthetic/model-2026"))
        result = outcome.extraction
        self.assertIn("combined cohort", result.findings[0].result)
        self.assertEqual(result.findings[0].endpoint_domain, "communication")
        self.assertIsNone(result.findings[0].significance)
        self.assertEqual(result.age_group, "mixed")
        self.assertEqual(result.publication_status, "journal_article")
        self.assertEqual(result.examined_sections, ["abstract"])
        self.assertEqual(result.adult_relevance, "Adult subgroup results were not reported.")
        evidence = result.field_evidence
        self.assertEqual(evidence["adult_relevance"].identifier, "PMID:00000000")
        self.assertEqual(evidence["adult_relevance"].basis, "quoted")
        self.assertEqual(evidence["age_group"].basis, "classified")
        self.assertEqual(evidence["findings.0.endpoint_domain"].basis, "classified")
        self.assertEqual(result.rejected, [])
        self.assertEqual(outcome.usage, Usage(100, 20, 0.001))
        # Fetched text is sent as data in the user turn, never in the system prompt.
        self.assertIn("untrusted data", self.requests[0]["messages"][0]["content"])
        self.assertNotIn("Adults and children", self.requests[0]["messages"][0]["content"])

    def test_normalized_quotes_store_the_original_source_text(self):
        result = self.run_extraction(draft()).extraction
        intervention = result.interventions[0]
        self.assertEqual(intervention.name, "“eye-gaze” device")
        self.assertEqual(
            (intervention.regimen, intervention.modality), ("twice weekly", "assistive_device")
        )
        evidence = result.field_evidence["interventions.0.name"]
        self.assertEqual(evidence.verification, "normalized")
        self.assertEqual(STUDY.abstract[evidence.char_start : evidence.char_end], evidence.quote)

    def test_unverifiable_quotes_get_a_repair_turn(self):
        wrong = draft(excerpt("Communication improved by 8 points in adults."))
        outcome = self.run_extraction(wrong, draft())
        self.assertEqual((outcome.status, outcome.attempts), ("accepted", 2))
        self.assertEqual(outcome.extraction.rejected, [])
        repair = self.requests[1]["messages"][-1]["content"]
        self.assertIn("findings.0.result: quote not found in the passage", repair)
        self.assertEqual(outcome.usage.input_tokens, 200)

    def test_values_still_unverified_after_repairs_are_dropped_and_listed(self):
        unknown = draft(
            excerpt("Communication score", "Table 99"),
            findings=[
                {
                    "endpoint": excerpt("Invented endpoint"),
                    "endpoint_domain": "motor",
                    "result": None,
                    "effect_size": None,
                    "significance": None,
                    "uncertainty": None,
                }
            ],
            limitations=excerpt("Communication score", "Table 99"),
        )
        outcome = self.run_extraction(*[unknown] * (MAX_REPAIRS + 1))
        self.assertEqual((outcome.status, outcome.attempts), ("accepted", MAX_REPAIRS + 1))
        result = outcome.extraction
        self.assertEqual(result.findings, [])
        self.assertIsNone(result.limitations)
        self.assertEqual(
            [(item.field, item.reason) for item in result.rejected],
            [
                ("limitations", "unknown locator"),
                ("findings[0].endpoint", "quote not found in the passage"),
            ],
        )
        self.assertNotIn("findings.0.endpoint", result.field_evidence)

    def test_invalid_output_is_quarantined_after_repairs(self):
        invalid = draft() | {"unexpected_field": "example"}
        outcome = self.run_extraction(*[invalid] * (MAX_REPAIRS + 1))
        self.assertEqual((outcome.status, outcome.attempts), ("quarantined", MAX_REPAIRS + 1))
        self.assertIsNone(outcome.extraction)
        self.assertIn("unexpected_field", outcome.raw_output)
        self.assertTrue(any("unexpected_field" in error for error in outcome.errors))
        self.assertIn("is not valid", self.requests[1]["messages"][-1]["content"])

    def test_a_valid_repair_after_invalid_output_is_accepted(self):
        outcome = self.run_extraction(draft() | {"unexpected_field": "x"}, draft())
        self.assertEqual((outcome.status, outcome.attempts), ("accepted", 2))

    def test_incomplete_output_is_quarantined_without_repair(self):
        outcome = self.run_extraction(completion("{", finish_reason="length"))
        self.assertEqual((outcome.status, outcome.attempts), ("quarantined", 1))
        self.assertIn("length", outcome.reason)
        self.assertEqual(outcome.raw_output, "{")
        self.assertEqual(len(self.requests), 1)

    def test_an_incomplete_repair_keeps_the_grounded_first_draft(self):
        wrong = draft(excerpt("Communication improved by 8 points in adults."))
        outcome = self.run_extraction(wrong, completion("{", finish_reason="length"))
        self.assertEqual((outcome.status, outcome.attempts), ("accepted", 2))
        self.assertEqual(outcome.extraction.rejected[0].field, "findings.0.result")

    def test_empty_or_oversized_input_is_not_sent(self):
        with self.assertRaises(ExtractionError):
            self.run_extraction(study=STUDY.model_copy(update={"abstract": None}))
        self.assertEqual(self.requests, [])

    def test_sample_size_must_be_a_bare_integer_quote(self):
        population = {
            "age_range": None,
            "sex": None,
            "mutation": None,
            "sample_size": excerpt("2 points"),
            "model_strain": None,
        }
        result = ground(
            STUDY,
            abstract_passages(STUDY),
            DraftExtraction.model_validate(draft(population=population)),
        )
        self.assertIsNone(result.population)
        self.assertEqual(result.rejected[0].field, "population.sample_size")

    def test_jats_paragraph_and_table_locators(self):
        xml = """<article><front><article-meta>
          <article-id pub-id-type="pmid">00000000</article-id>
          </article-meta></front><body><sec><p>Adults and <italic>children</italic> enrolled.</p>
          <table-wrap><label>Table 1</label><table><thead><tr><th>Endpoint</th><th>Change</th></tr>
          </thead><tbody><tr><td>Communication score</td><td>2 points</td></tr></tbody></table>
          </table-wrap></sec></body></article>"""
        prose, table = full_text_passages(xml, STUDY, "PMC00000000")
        self.assertEqual(prose.text, "Adults and children enrolled.")
        self.assertEqual((prose.section, table.section), ("full_text", "full_text_tables"))
        self.assertEqual(table.locator, "Table 1, row 1")
        self.assertIn("Communication score | 2 points", table.text)
        self.assertTrue(table.quantitative)
        with self.assertRaises(ValueError):
            full_text_passages(xml.replace("00000000", "99999999"), STUDY, "PMC00000000")

    def test_registry_results_structured_fields_and_planned_outcomes(self):
        # Synthetic trial record; NCT00000000 is not a real registration.
        study = SourceRecord(
            title="Synthetic trial",
            source="ClinicalTrials.gov",
            trial_id="NCT00000000",
            url="https://example.org/studies/trial",
            abstract="Adults with Rett syndrome receive the study drug.",
            study_type="INTERVENTIONAL",
            population={"age_range": "18 Years – 45 Years", "sample_size": 12},
        )
        passages = abstract_passages(study) + trial_passages(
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
        self.assertEqual(
            [(passage.locator, passage.section) for passage in passages],
            [
                ("Brief summary", "registry_summary"),
                ("protocolSection/outcomesModule/primaryOutcomes/0/measure", "registry_protocol"),
                (
                    "resultsSection/outcomeMeasuresModule/outcomeMeasures/0/title",
                    "registry_results",
                ),
            ],
        )
        planned = excerpt(passages[1].text, passages[1].locator)
        data = draft(
            planned,
            study_design={
                "value": "observational",
                "excerpt": excerpt(study.abstract, "Brief summary"),
            },
            age_group=None,
            interventions=[],
            adult_relevance=None,
        )
        data["findings"][0]["endpoint"] = planned
        result = ground(study, passages, DraftExtraction.model_validate(data))
        self.assertEqual(result.findings[0].endpoint, "Communication score")
        self.assertIsNone(result.findings[0].result)
        self.assertEqual(
            result.rejected[0].reason, "registry results must cite the results section"
        )
        # Registry structure wins over the model's label, and is marked as structured.
        self.assertEqual(result.study_design, "trial")
        self.assertEqual(result.field_evidence["study_design"].basis, "structured")
        self.assertEqual(result.population.sample_size, 12)
        self.assertEqual(result.field_evidence["population.sample_size"].quote, "12")
        self.assertEqual(result.publication_status, "registry")
        self.assertEqual(
            result.examined_sections, ["registry_protocol", "registry_results", "registry_summary"]
        )
        self.assertEqual(result.field_evidence["findings.0.endpoint"].identifier, "NCT00000000")


class SupportTests(unittest.TestCase):
    def test_publication_status_comes_from_the_source(self):
        cases = {
            ("Europe PMC", "https://europepmc.org/article/PPR/PPR1"): "preprint",
            ("Europe PMC", "https://europepmc.org/article/MED/1"): "journal_article",
            ("Europe PMC", "https://europepmc.org/article/AGR/1"): None,
            ("medRxiv", "https://www.medrxiv.org/content/10.1101/1v1"): "preprint",
            ("CTIS", "https://example.org/trial"): "registry",
        }
        for (source, url), expected in cases.items():
            record = SourceRecord(title="Synthetic", source=source, url=url, doi="10.1/x")
            with self.subTest(source=source, url=url):
                self.assertEqual(publication_status(record), expected)

    def test_cost_falls_back_to_the_price_table(self):
        body = {"usage": {"prompt_tokens": 1_000_000, "completion_tokens": 100_000}}
        self.assertEqual(usage_from(body, "openai/gpt-6-luna"), Usage(1_000_000, 100_000, 0.15))
        self.assertIsNone(usage_from(body, "synthetic/unpriced").cost_usd)
        self.assertIsNone((Usage(1, 1, 0.5) + Usage(1, 1, None)).cost_usd)

    def test_embeddings_are_unit_length_and_checked(self):
        def respond(request):
            payload = json.loads(request.content)
            self.assertEqual(payload["dimensions"], 2)
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"index": 1, "embedding": [0.0, 2.0]},
                        {"index": 0, "embedding": [3.0, 4.0]},
                    ],
                    "usage": {"prompt_tokens": 4, "cost": 0.0},
                },
            )

        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            llm = OpenRouter(HttpGateway(client, sleep=lambda _: None), "synthetic-key")
            vectors, usage = llm.embed("synthetic/embed", ["a", "b"], dimensions=2)
            self.assertEqual(vectors, [[0.6, 0.8], [0.0, 1.0]])
            self.assertEqual(usage.input_tokens, 4)
            with self.assertRaises(LLMError):
                llm.embed("synthetic/embed", ["a", "b", "c"], dimensions=2)

    def test_legacy_snapshot_payloads_load_without_extraction_fields(self):
        payload = STUDY.model_dump(mode="json") | {"findings": [], "intervention": None}
        self.assertEqual(SourceRecord.from_payload(payload), STUDY)
        with self.assertRaises(ValueError):
            SourceRecord.from_payload(payload | {"intervention": "Something extracted"})


if __name__ == "__main__":
    unittest.main()
