import hashlib
import os
import re
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError
from urllib.parse import urlencode

from examples import impact_demo as demo
from radar import core, impact, repoqa
from radar.web import make_server


def synthetic_client(model, stage, payload, schema):
    if stage == "fiscal":
        refs = [row["id"] for row in payload["evidencias"]]
        return {"mudancas": [{
            "descricao": "Exigir vTaxaDemo no modelo 65 em homologação.",
            "modelo": "65", "ambiente": "homologação", "vigencia": "01/02/2099",
            "evidencias": refs,
        }]}
    if stage == "codigo":
        rows = [row for row in payload["evidencias"] if row["arquivo"].endswith("montagem_xml.py")]
        areas = {area: {"status": "nao_encontrado", "resumo": "", "evidencias": []}
                 for area in impact.AREAS}
        if rows:
            areas["montagem_xml"] = {"status": "encontrado", "resumo": "Montagem da NFC-e.",
                                     "evidencias": [rows[0]["id"]]}
        return {"areas": areas, "testes_recomendados": [
            {"cenario": "Ausência de vTaxaDemo", "objetivo": "Validar rejeição no XML."}]}
    notes = payload["evidencias_fiscais"]
    code = payload["evidencias_codigo"]
    adherent = any("raise ValueError" in row["trecho"] for row in code)
    return {"status": "aderente" if adherent else "divergente",
            "justificativa": "A regra foi comparada com a condição na montagem do XML.",
            "evidencias": [row["id"] for row in notes + code]}


class ImpactTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.db = self.root / "radar.sqlite"
        self.current_id = demo.seed(self.db)
        self.repo = self.root / "repo"
        shutil.copytree(demo.REPO, self.repo)

    def run_case(self, previous=True, code=True, date=True):
        old = {"id": 1, "version": "1.00", "title": demo.TITLE, "model": "NFC-e"}
        new = dict(old, id=self.current_id, version="1.10")
        old_notes = [(1, " ".join(demo.NOTES["1.00"]))] if previous else []
        lines = demo.NOTES["1.10"] if date else demo.NOTES["1.10"][:-1]
        new_notes = [(1, " ".join(lines))]
        before = {p: hashlib.sha256(p.read_bytes()).digest() for p in self.repo.rglob("*.py")}
        with patch.object(impact, "ollama_json", side_effect=synthetic_client) as client:
            result = impact.run_pipeline("local", demo.QUESTION, old, new, old_notes, new_notes,
                                         str(self.repo) if code else None)
        self.assertEqual([(c.args[0], c.args[1]) for c in client.call_args_list],
                         [("local", "fiscal"), ("local", "codigo"), ("local", "revisao")])
        self.assertEqual(before, {p: hashlib.sha256(p.read_bytes()).digest() for p in self.repo.rglob("*.py")})
        self.assertFalse(result["xml_validation_executed"])
        self.assertFalse(result["regression_executed"])
        return result

    def test_adherent(self):
        result = self.run_case()
        self.assertEqual(result["review"]["status"], "aderente")
        self.assertEqual(result["fiscal"]["mudancas"][0]["vigencia"], "01/02/2099")
        self.assertEqual(result["files_read"], 5)
        self.assertIn("documentos/montagem_xml.py", {row["arquivo"] for row in result["code_evidence"]})

    def test_divergent(self):
        path = self.repo / "documentos" / "montagem_xml.py"
        path.write_text('def montar_xml_nfce(modelo, ambiente, vTaxaDemo):\n'
                        '    return {} if vTaxaDemo is None else {"vTaxaDemo": vTaxaDemo}\n', encoding="utf-8")
        self.assertEqual(self.run_case()["review"]["status"], "divergente")

    def test_missing_evidence_or_invented_date_is_inconclusive(self):
        for missing in ("previous", "code", "date"):
            with self.subTest(missing=missing):
                result = self.run_case(**{missing: False})
                self.assertEqual(result["review"]["status"], "inconclusivo")
                if missing == "date":
                    self.assertTrue(result["fiscal"]["vigencia_indisponivel"])
                if missing == "previous":
                    self.assertTrue(result["fiscal"]["versao_anterior_indisponivel"])

    def test_ollama_unavailable_shows_no_conclusion(self):
        with patch.object(core, "opener") as opener:
            opener.return_value.open.side_effect = URLError("conexão recusada")
            with self.assertRaises(impact.OllamaUnavailable):
                impact.ollama_json("local", "fiscal", {}, impact.FISCAL_SCHEMA)
        with patch.object(impact, "ollama_json", side_effect=impact.OllamaUnavailable("Ollama local indisponível.")):
            body, code = self.web_analysis("local")
        self.assertIn("Ollama local indisponível", body)
        self.assertNotIn("Revisão ·", body)
        self.assertNotIn("Última análise de impacto", code)

    def test_web_renders_three_blocks_and_code_evidence(self):
        with patch.object(repoqa, "pages", return_value=()), \
             patch.object(repoqa, "impact_note_evidence",
                          side_effect=[[(1, " ".join(lines))] for lines in demo.NOTES.values()]), \
             patch.object(impact, "ollama_json", side_effect=synthetic_client):
            body, code = self.web_analysis("local")
        for label in ("Hoje no sistema", "O que a NT exige", "Como validar no XML",
                      "Revisão · aderente", "01/02/2099", "página 1"):
            self.assertIn(label, body)
        self.assertIn("documentos/montagem_xml.py", code)
        self.assertIn("Testes recomendados", code)
        self.assertIn("Validação XML/XSD e regressão ainda pendentes", code)

    def test_missing_immediate_predecessor_does_not_substitute_older_revision(self):
        with core.db(self.db) as c:
            c.execute("""INSERT INTO nt_archive (model, number, version, title, published, source_url)
                         VALUES ('NFC-e', '2099.001', '1.09', 'Intermediária', '', 'fixture:missing')""")
        with patch.object(repoqa, "impact_note_evidence", return_value=[(1, "Requisito atual")]):
            old, new, old_notes, new_notes = impact.archived_pair(self.db, self.current_id, demo.QUESTION)
        self.assertEqual((old["version"], new["version"]), ("1.09", "1.10"))
        self.assertEqual(old_notes, [])
        self.assertEqual(new_notes, [(1, "Requisito atual")])

    def web_analysis(self, model):
        with make_server(self.db, 0, model, self.repo) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            addr = f"http://127.0.0.1:{server.server_port}"
            opener = core.opener()
            try:
                with opener.open(addr + "/analista", timeout=10) as response:
                    page = response.read().decode()
                    self.assertIn("script-src 'self'", response.headers["Content-Security-Policy"])
                self.assertIn("src='/impact-progress.js' defer", page)
                self.assertIn('id="impact-progress" role="status"', page)
                with opener.open(addr + "/impact-progress.js", timeout=10) as response:
                    self.assertEqual(response.headers.get_content_type(), "text/javascript")
                token = re.search(r"name='csrf' value='([^']+)'", page)[1]
                fields = {"csrf": token, "question": demo.QUESTION, "nt_id": self.current_id}
                with opener.open(addr + "/impact", urlencode(fields).encode(), timeout=450) as response:
                    body = response.read().decode()
                with opener.open(addr + "/codigo", timeout=10) as response:
                    return body, response.read().decode()
            finally:
                server.shutdown()
                thread.join()

    @unittest.skipUnless(os.getenv("RADAR_TEST_OLLAMA_MODEL"), "modelo local não solicitado")
    def test_end_to_end_local_ollama(self):
        body, code = self.web_analysis(os.environ["RADAR_TEST_OLLAMA_MODEL"])
        for label in ("Hoje no sistema", "O que a NT exige", "Como validar no XML", "01/02/2099"):
            self.assertIn(label, body)
        self.assertRegex(body, r"Revisão · (aderente|divergente|inconclusivo)")
        self.assertIn("documentos/montagem_xml.py", code)
        self.assertIn("Testes recomendados", code)

    def test_xml_xsd_fixtures(self):
        folder = demo.REPO.parent
        schema = (folder / "nfce-demo.xsd").read_text(encoding="utf-8")
        valid = (folder / "valido.xml").read_text(encoding="utf-8")
        invalid = (folder / "sem-taxa.xml").read_text(encoding="utf-8")
        try:
            self.assertTrue(repoqa.validate_standalone(valid, schema)[0])
            self.assertFalse(repoqa.validate_standalone(invalid, schema)[0])
        except ImportError:
            self.skipTest("lxml não instalado")
