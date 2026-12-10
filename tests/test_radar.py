import hashlib
import json
import re
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from radar import core as m
from radar.web import make_server

def fixture(version):
    return (f'<time>04/12/2026</time><h2><a href="#">Nota T&#233;cnica 2025.002 v{version} - RTC</a></h2>'
            '<h2>Pacote de schemas - NT 2025.002 v8.4</h2>').encode()

class CoreTest(unittest.TestCase):
    def test_parse(self):
        rows=m.parse_notices(fixture("1.60").decode())
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["date"],"2026-12-04")
    def test_sync_reports_and_preserves(self):
        with tempfile.TemporaryDirectory() as folder:
            db=Path(folder)/"radar.sqlite"
            self.assertIn("Base inicial",m.sync_sources(db,lambda _:fixture("1.50"))[0][1])
            self.assertIn("1 versão",m.sync_sources(db,lambda _:fixture("1.60"))[0][1])
            self.assertIn("0 versão",m.sync_sources(db,lambda _:fixture("1.60"))[0][1])
            self.assertIn("preservado",m.sync_sources(db,lambda _:b"<h2>Maintenance</h2>")[0][1])
            with m.db(db) as c:
                self.assertEqual(c.execute("select count(*) from publications").fetchone()[0],4)
                self.assertEqual(c.execute("select count(*) from status where result='erro'").fetchone()[0],2)
    def test_repository_read_only_and_secret_filter(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)
            (p/"emitir.py").write_text("IBSCBS = vBCIBSCBS\n")
            (p/"secret.py").write_text("IBSCBS = 'hidden'\n")
            (p/".git").mkdir()
            (p/".git"/"scan.py").write_text("IBSCBS = 'hidden'\n")
            before={f.relative_to(p):hashlib.sha256(f.read_bytes()).hexdigest() for f in p.rglob("*") if f.is_file()}
            h,_,n,_,_=m.scan(p)
            self.assertEqual(n,1)
            self.assertEqual(h["DEMO-01"],[("emitir.py",1,"IBSCBS")])
            self.assertEqual(before,{f.relative_to(p):hashlib.sha256(f.read_bytes()).hexdigest() for f in p.rglob("*") if f.is_file()})
    def test_link_not_followed(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            file=Path(b)/"external.py";file.write_text("IBSCBS=true")
            try: (Path(a)/"link.py").symlink_to(file)
            except OSError: self.skipTest("symlink not permitted on host")
            self.assertEqual(m.scan(a)[2],0)
    def test_scan_cap(self):
        with tempfile.TemporaryDirectory() as f:
            Path(f,"emitir.py").write_text("IBSCBS")
            result=m.scan(f,limit=0)
        self.assertTrue(result[3])
    def test_xml_pass_and_reject(self):
        x='<NFe xmlns="http://www.portalfiscal.inf.br/nfe"><infNFe><ide><mod>55</mod></ide></infNFe></NFe>'
        self.assertIn("NF-e (55)",m.check_xml(x)[1])
        self.assertIn("NFC-e (65)",m.check_xml(x.replace(">55<",">65<"))[1])
        self.assertFalse(m.check_xml(x.replace(">55<",">57<"))[0])
        self.assertFalse(m.check_xml('<!DOCTYPE x>'+x)[0])
        self.assertFalse(m.check_xml("<NFe/>")[0])
    def test_xsd_comparison(self):
        old='<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"><xs:element name="campo" type="xs:string"/></xs:schema>'
        new=old.replace('type="xs:string"','type="xs:decimal"')
        out=m.compare_xsd(old,new)
        self.assertEqual(len(out),1)
        self.assertIn("type=xs:decimal",out[0][2])
        self.assertEqual(m.compare_xsd(new,new),[])
        with self.assertRaises(ValueError): m.compare_xsd(new,"<NFe/>")
    def test_local_ai_payload(self):
        def fake(payload):
            obj=json.loads(payload)
            self.assertEqual(obj["model"],"qwen-local:8b")
            self.assertIn("evidencias",obj["messages"][1]["content"])
            self.assertNotIn("repositório",obj["messages"][1]["content"])
            return {"message":{"content":"Não consta nos trechos [1]."}}
        self.assertTrue(m.answer_local("qwen-local:8b","tag", [{"id":1,"passage":"tag"}],fake).endswith("[1]."))
        with self.assertRaises(ValueError): m.answer_local("qwen:cloud","tag",[{}],fake)
        with self.assertRaises(ValueError): m.answer_local("local","tag",[],fake)

class WebTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.db=Path(self.temp.name)/"radar.sqlite"
        self.srv=make_server(self.db,0)
        self.address=f"http://127.0.0.1:{self.srv.server_port}"
        self.thread=threading.Thread(target=self.srv.serve_forever,kwargs={"poll_interval":.03},daemon=True)
        self.thread.start()
        self.token=re.search(r"name='csrf' value='([^']+)'",self.get("/")).group(1)
    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close(); self.thread.join(); self.temp.cleanup()
    def get(self,route):
        with urlopen(self.address+route,timeout=4) as f: return f.read().decode("utf-8")
    def post(self,route, headers=None, **data):
        data.setdefault("csrf",self.token)
        req=Request(self.address+route,data=urlencode(data).encode(),headers=headers or {})
        with urlopen(req,timeout=4) as f: return f.read().decode("utf-8")
    def test_demo_review_and_export(self):
        self.assertIn("RADAR FISCAL",self.get("/"))
        repo=Path(self.temp.name)/"repo"
        repo.mkdir()
        (repo/"emitir.py").write_text("IBSCBS = 1\n")
        self.assertNotIn("Testar com repos",self.get("/codigo"))
        result=self.post("/scan",repo=str(repo))
        self.assertIn("emitir.py",result)
        self.assertIn("IBSCBS",self.get("/relatorio.csv"))
        self.assertIn("Status salvo",self.post("/review",rule="DEMO-01",status="Revisado"))
        self.assertIn("<option selected>Revisado",self.get("/codigo"))
    def test_source_lookup_has_evidence(self):
        self.assertIn("Nenhum trecho relacionado",self.post("/ask",question="IBS/CBS"))
        self.assertIn("salvo",self.post("/reference",nt="Piloto fictício",locator="teste",passage="IBSCBS é exemplo."))
        self.assertIn("IBSCBS é exemplo",self.post("/ask",question="IBSCBS"))
    def test_csrf_and_host(self):
        with self.assertRaises(HTTPError) as err: self.post("/scan", csrf="bad")
        self.assertEqual(err.exception.code,403)
        with self.assertRaises(HTTPError) as err: self.post("/scan",headers={"Origin":"https://example.com"})
        self.assertEqual(err.exception.code,403)
    def test_escape_input(self):
        self.post("/reference",nt="<script>alert(1)</script>",locator="demo",passage="IBSCBS")
        body=self.post("/ask",question="IBSCBS")
        self.assertNotIn("<script>alert",body)
        self.assertIn("&lt;script&gt;",body)
if __name__=="__main__": unittest.main()
