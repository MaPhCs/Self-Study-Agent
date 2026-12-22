import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from rdflib import Graph, Literal, RDF, RDFS, SH, URIRef

from ai_log_collector.coach_rdf_view import rdf_payload, write_rdf_view
from ai_log_collector.semantic_graph import KG, NODE, SPAN, new_graph


class RDFViewTests(unittest.TestCase):
    def test_edition_layers_and_source_literal_are_preserved(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / ("a" * 64)
            folder.mkdir()
            (folder / "summary.json").write_text(json.dumps({"conforms": True, "edition": folder.name}))
            report = Graph()
            check = URIRef("urn:test:report")
            report.add((check, RDF.type, SH.ValidationReport))
            report.add((check, SH.conforms, Literal(True)))
            report.serialize(folder / "validation.ttl", format="turtle")
            data = new_graph()
            data.add((NODE.note, RDF.type, KG.Request))
            data.add((NODE.note, KG.cites, SPAN.one))
            data.add((NODE.note, RDFS.label, Literal("연습 </script>", lang="ko")))
            data.serialize(folder / "data.ttl", format="turtle")
            inferred = new_graph()
            inferred.add((NODE.note, RDF.type, KG.UserIntentRecord))
            inferred.serialize(folder / "inferred-types.ttl", format="turtle")
            schema = new_graph()
            schema.add((KG.Request, RDFS.subClassOf, KG.UserIntentRecord))
            schema.serialize(folder / "ontology.ttl", format="turtle")
            choice = {"source": {"chunk_id": "one", "edition": folder.name, "quote": "내 연습"}}
            payload = rdf_payload(folder, [choice])
            self.assertEqual(payload["rdf"]["counts"], {"asserted": 3, "ontology": 1, "inferred": 1})
            self.assertEqual(payload["rdf"]["start"], str(NODE.note))
            nodes = {n["id"]: n for n in payload["nodes"]}
            self.assertEqual(nodes[str(SPAN.one)]["excerpt"], "내 연습")
            self.assertIn("@ko", nodes[str(NODE.note)]["attributes"][0]["value"])
            self.assertTrue(any(e["source"] == str(NODE.note) and e["target"] == str(KG.UserIntentRecord)
                                and e["layer"] == "inferred" for e in payload["edges"]))
            html = write_rdf_view(Path(tmp) / "rdf.html", folder, [choice]).read_text()
            data_block = html.split('id="payload">')[1].split("</script>")[0]
            self.assertEqual(json.loads(data_block), payload)
            self.assertNotIn("<", data_block)
            choice["source"]["edition"] = "old"
            with self.assertRaises(ValueError):
                rdf_payload(folder, [choice])
