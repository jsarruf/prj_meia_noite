import json
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from radar import preflight
from radar.web import make_server

FIXTURES = Path(__file__).resolve().parents[1] / "examples" / "prevalidacao"
XML = (FIXTURES / "nota-demo.xml").read_text(encoding="utf-8")
SCHEMA = FIXTURES / "schema-demo.xsd"
CATALOG = FIXTURES / "catalogo-demo.json"

try:
    import lxml  # noqa: F401
except ImportError:
    lxml = None


@unittest.skipUnless(lxml, "lxml required for preflight")
class PreflightTest(unittest.TestCase):
    def validate(self, xml=XML, schema=SCHEMA, catalog=CATALOG):
        return preflight.validate(xml, schema_path=schema, catalog_path=catalog)

    def codes(self, report):
        return {r["code"] for r in report["diagnostics"]}

    def test_positive_nfce_and_nfe(self):
        for model in ("55", "65"):
            with self.subTest(model=model):
                r = self.validate(XML.replace("<mod>55</mod>", f"<mod>{model}</mod>"))
                self.assertEqual(r["status"], "aprovado_no_escopo")
                self.assertEqual(r["modelo"], model)
                self.assertFalse(r["autorizacao_sefaz"])
                self.assertEqual(r["diagnostics"], [])

    def test_schema_required_attribute(self):
        r = self.validate(XML.replace(' versao="4.00"', ""))
        self.assertEqual(r["status"], "reprovado")
        self.assertIn("XSD_INVALIDO", self.codes(r))

    def test_absent_schema_and_stale_catalog(self):
        r = self.validate(schema=None)
        self.assertEqual(r["status"], "inconclusivo")
        self.assertIn("XSD_AUSENTE", self.codes(r))
        r = self.validate(XML.replace("2099-02-01", "2100-02-01"))
        self.assertEqual(r["status"], "inconclusivo")
        self.assertIn("CATALOGO_VIGENCIA", self.codes(r))

    def test_errors_and_warnings(self):
        self.assertIn("XML_INVALIDO", self.codes(self.validate("<NFe>")))
        self.assertIn("XML_MODELO", self.codes(self.validate(XML.replace("<mod>55", "<mod>57"))))
        self.assertIn("UB14-20", self.codes(self.validate(XML.replace("<CST>000", "<CST>200"))))
        self.assertIn("UB14-10", self.codes(self.validate(XML.replace("000999", "999999"))))
        r = self.validate(XML.replace("<vProd>100.00", "<vProd>99.00").replace("<vCBS>0.90</vCBS></gCBS></IBSCBSTot>", "<vCBS>0.99</vCBS></gCBS></IBSCBSTot>"))
        self.assertEqual(r["status"], "revisar")
        self.assertTrue({"I11-10", "I11-20", "W56-10"} <= self.codes(r))

    def test_nt_scope_and_newer_revision(self):
        older = self.validate(XML.replace("2099-02-01", "2026-12-01").replace("000999", "999999"))
        self.assertIn("NT_HISTORICA", self.codes(older))
        self.assertNotIn("UB14-10", self.codes(older))
        stale = preflight.validate(XML.replace("000999", "999999"), schema_path=SCHEMA,
                                   catalog_path=CATALOG, latest_nt_version="1.63")
        self.assertEqual(stale["status"], "inconclusivo")
        self.assertIn("NT_DESATUALIZADA", self.codes(stale))
        self.assertNotIn("UB14-10", self.codes(stale))

    def test_presence_rtc_homologation_vs_production(self):
        missing = re.sub(r"<IBSCBS>.*?</IBSCBS>", "", XML, flags=re.S).replace("<emit/>", "<emit><CRT>3</CRT></emit>")
        missing = re.sub(r"<IBSCBSTot>.*?</IBSCBSTot>", "", missing, flags=re.S)
        hom = self.validate(missing)
        self.assertIn("UB12-10", self.codes(hom))
        prod = self.validate(missing.replace("<tpAmb>2", "<tpAmb>1"))
        self.assertNotIn("UB12-10", self.codes(prod))
        self.assertIn("RTC_OBRIGACAO_LEGAL", self.codes(prod))
        self.assertEqual(prod["nt"]["rules"]["UB12-10"], "vigencia_nao_atingida")

    def test_reduction_future_activation(self):
        xml = XML.replace("<vBC>100.00</vBC>", "<vBC>100.00</vBC><gRedBC><vRedBCIBS>101.00</vRedBCIBS></gRedBC>")
        hom_early = self.validate(xml.replace("2099-02-01", "2027-02-21"))
        self.assertNotIn("UB16b-10", self.codes(hom_early))
        hom = self.validate(xml.replace("2099-02-01", "2027-02-22"))
        self.assertIn("UB16b-10", self.codes(hom))
        prod_early = self.validate(xml.replace("2099-02-01", "2027-03-21").replace("<tpAmb>2", "<tpAmb>1"))
        self.assertNotIn("UB16b-10", self.codes(prod_early))
        prod = self.validate(xml.replace("2099-02-01", "2027-03-22").replace("<tpAmb>2", "<tpAmb>1"))
        self.assertIn("UB16b-10", self.codes(prod))
        nfce = self.validate(xml.replace("<mod>55", "<mod>65"))
        self.assertNotIn("UB16b-10", self.codes(nfce))

    def test_rtc_item_calculations(self):
        report = self.validate(XML.replace("<pIBSUF>0.10", "<pIBSUF>0.50").replace("<pCBS>0.90", "<pCBS>1.50"))
        self.assertEqual(report["status"], "revisar")
        self.assertTrue({"UB35-10", "UB67-10"} <= self.codes(report))
        report = self.validate(XML.replace("<vIBS>0.30", "<vIBS>0.50", 1))
        self.assertIn("UB54a-10", self.codes(report))

    def test_removed_rule_and_total_requirement(self):
        r = self.validate(XML.replace("<vBCIBSCBS>100.00", "<vBCIBSCBS>200.00"))
        self.assertNotIn("W35-10", self.codes(r))
        r = self.validate(re.sub(r"<IBSCBSTot>.*?</IBSCBSTot>", "", XML, flags=re.S))
        self.assertIn("W34-20", self.codes(r))

    def test_dtd_and_no_raw_data_in_diagnostics(self):
        payload = '<!DOCTYPE NFe [<!ENTITY x SYSTEM "file:///etc/passwd">]><NFe>&x;</NFe>'
        self.assertIn("XML_INVALIDO", self.codes(self.validate(payload)))
        self.assertIn("XML_INVALIDO", self.codes(self.validate(payload.encode("utf-16"))))
        marker = "CLIENTE_SIGILOSO_123"
        r = self.validate(XML.replace('versao="4.00"', f'{marker}="value"'))
        self.assertNotIn(marker, json.dumps(r))

    def test_external_schema_include_blocked(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "bad.xsd"
            path.write_text(SCHEMA.read_text().replace("tipos-demo.xsd", "https://example.org/schema.xsd"))
            r = self.validate(schema=path)
            self.assertIn("XSD_INDISPONIVEL", self.codes(r))
            path.write_text(SCHEMA.read_text().replace("tipos-demo.xsd", (FIXTURES / "tipos-demo.xsd").as_uri()))
            r = self.validate(schema=path)
            self.assertIn("XSD_INDISPONIVEL", self.codes(r))

    def test_catalog_model_indicator(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "catalog.json"
            c = json.loads(CATALOG.read_text())
            c["entries"][0]["models"] = ["55"]
            p.write_text(json.dumps(c))
            r = self.validate(XML.replace("<mod>55", "<mod>65"), catalog=p)
            self.assertIn("UB14-25", self.codes(r))

    def test_numeric_overflow_and_tolerance(self):
        r = self.validate(XML.replace("<vProd>100.00", "<vProd>100.01"))
        self.assertNotIn("I11-10", self.codes(r))
        r = self.validate(XML.replace("<qCom>2.0000", "<qCom>999999999999999.9999999999").replace("<vUnCom>50.00", "<vUnCom>999999999999999.9999999999"))
        self.assertIn("I11-10", self.codes(r))

    def test_cli_exit_and_json(self):
        cmd = [sys.executable, "-m", "radar.preflight", "-", "--schema", str(SCHEMA), "--catalog", str(CATALOG)]
        for xml, expected in ((XML, 0), ("<NFe>", 1), (XML.replace("000999", "999999"), 2)):
            proc = subprocess.run(cmd, input=xml, text=True, capture_output=True, check=False)
            self.assertEqual(proc.returncode, expected, proc.stderr)
            self.assertFalse(json.loads(proc.stdout)["autorizacao_sefaz"])
        proc = subprocess.run(cmd[:4], input=XML, text=True, capture_output=True, check=False)
        self.assertEqual(proc.returncode, 3)

    def test_web_entrypoint_and_rag_privacy(self):
        with tempfile.TemporaryDirectory() as d:
            with make_server(Path(d)/"radar.sqlite", 0, "local", preflight_schema=SCHEMA, preflight_catalog=CATALOG) as srv:
                thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": .02}, daemon=True)
                thread.start()
                base = f"http://127.0.0.1:{srv.server_port}"
                try:
                    with urlopen(base+"/analista/prevalidacao") as f:
                        body = f.read().decode()
                    self.assertIn("Pré-validação fiscal", body)
                    csrf = re.search("name='csrf' value='([^']+)'", body)[1]
                    def post(path, **fields):
                        fields["csrf"] = csrf
                        req = Request(base+path, data=urlencode(fields).encode())
                        with urlopen(req, timeout=5) as f:
                            return f.read().decode()
                    self.assertIn("Aprovado no escopo", post("/prevalidar", xml=XML))
                    post("/reference", nt="NT 2025.002", locator="demo", passage="UB14-20 confira o CST e cClassTrib")
                    with patch("radar.core.answer_local", return_value="Rever classificação") as model:
                        body = post("/prevalidar", xml=XML.replace("000999", "999999").replace("<CST>000", "<CST>200"), explain="1")
                        self.assertIn("Revisão necessária", body)
                        self.assertIn("Explicação da IA local", body)
                        self.assertNotIn("999999", repr(model.call_args))
                        self.assertNotIn("<NFe", repr(model.call_args))
                finally:
                    srv.shutdown()
                    thread.join()


if __name__ == "__main__":
    unittest.main()
