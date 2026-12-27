"""Tests for disease profiles. "Synthetic disorder" and the gene SYNG1 are not real."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from gene_research import api, diseases
from gene_research.agents import prompts
from gene_research.agents.orchestrator import ROLES
from gene_research.diseases import list_diseases, load_disease, run_disease
from gene_research.watch.rules import load_rules
from gene_research.watch.runner import load_config

PROFILE = """name = "Synthetic disorder"
short_name = "Synthetic"
genes = ["SYNG1", "SYNG2"]
animal_genes = ["Syng1"]
relevance_terms = ["synthetic disorder", "syng1"]
related_field = "metabolic disorders"
related_disorders = ["Other synthetic disorder"]

[watch]
pubmed_query = "SYNG1"
europe_pmc_query = "TITLE_ABS:SYNG1"
condition = "Synthetic disorder"
"""


class DiseaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.write(PROFILE)

    def write(self, text, name="synthetic"):
        (self.root / f"{name}.toml").write_text(text, encoding="utf-8")

    def test_every_shipped_profile_loads_with_its_watch_and_rules(self):
        self.assertIn(diseases.DEFAULT_DISEASE, list_diseases())
        for disease_id in list_diseases():
            with self.subTest(disease=disease_id):
                disease = load_disease(disease_id)
                self.assertTrue(load_config(disease).sources)
                self.assertTrue(load_rules(disease))

    def test_the_api_lists_the_profiles_and_names_an_invalid_one(self):
        client = TestClient(api.app)
        with mock.patch.object(diseases, "DISEASES", self.root):
            listed = client.get("/api/diseases")
            self.write("name = ", "broken")
            broken = client.get("/api/diseases")
        self.assertEqual(
            listed.json(),
            {
                "default": "rett",
                "diseases": [
                    {
                        "id": "synthetic",
                        "name": "Synthetic disorder",
                        "genes": ["SYNG1", "SYNG2"],
                        "related_disorders": ["Other synthetic disorder"],
                    }
                ],
            },
        )
        self.assertEqual(broken.status_code, 500)
        self.assertIn("broken.toml", broken.json()["detail"])

    def test_unknown_and_invalid_profiles_are_refused(self):
        for bad in ("missing", "../synthetic", "Synthetic", ""):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "No disease profile"):
                load_disease(bad, self.root)
        self.write(PROFILE.replace('short_name = "Synthetic"\n', ""), "incomplete")
        with self.assertRaisesRegex(ValueError, "(?s)Invalid disease profile.*short_name"):
            load_disease("incomplete", self.root)

    def test_relevance_matches_whole_terms_only(self):
        disease = load_disease("synthetic", self.root)
        self.assertTrue(disease.is_relevant("A SYNG1 mouse"))
        self.assertTrue(disease.is_relevant("Adults with (Synthetic Disorder)"))
        for text in ("SYNG10 in yeast", "A synthetic polymer", "Rett syndrome", ""):
            with self.subTest(text=text):
                self.assertFalse(disease.is_relevant(text))

    def test_runs_recorded_before_profiles_are_rett_runs(self):
        self.assertEqual(run_disease({"question": "Synthetic?"}).id, "rett")
        with self.assertRaisesRegex(ValueError, "No disease profile 'missing'"):
            run_disease({"disease": "missing"})

    def test_nothing_about_rett_reaches_another_disease(self):
        disease = load_disease("synthetic", self.root)
        config, rules = load_config(disease), load_rules(disease)
        texts = [prompts.orchestrator(disease)]
        for role in ROLES:
            texts += [role.prompt(disease), role.description]
        for rule in rules:
            texts += [rule.question, *rule.sub_questions]
        for text in texts:
            self.assertNotRegex(text, r"(?i)\brett\b|mecp2|angelman")
        self.assertIn("Synthetic disorder", texts[0])
        self.assertFalse({"rsrt", "irsf"} & set(config.sources))
        # Fact fields are filled in later, by `evaluate`.
        questions = {rule.id: rule.question for rule in rules}
        self.assertIn("{identifier}", questions["gene_targeted_outcome"])
        self.assertIn("SYNG1/SYNG2-targeted therapies", questions["gene_targeted_outcome"])


if __name__ == "__main__":
    unittest.main()
