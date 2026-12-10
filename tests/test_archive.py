import tempfile
import threading
import unittest
from pathlib import Path
from urllib.request import urlopen
from radar import archive, core
from radar.web import make_server

PAGE=b"""<h2><a onclick="download_arquivo_estatico('NFE',3,'NT_2025.002_v1.60_teste.pdf');">Nota T&#233;cnica 2025.002 - RTC v1.60</a></h2>
<h2><a onclick="download_arquivo_estatico('DFE',3,'NT_2026.006_v1.01_teste.pdf');">Nota T&#233;cnica DFe conjunta</a></h2>
<h2><a onclick="download_arquivo_estatico('NFE',3,'../outside.pdf');">Nota T&#233;cnica 2025.002 v1.70</a></h2>
<h2><a onclick="download_arquivo_estatico('NFE',3,'schema.zip');">Nota T&#233;cnica 2025.002 v1.80</a></h2>"""
PDF=b"%PDF-1.7\n% fixture mocked\n%%EOF\n"

class ArchiveTest(unittest.TestCase):
    def test_archive_persists_and_deduplicates(self):
        parsed=archive.catalog("NF-e",PAGE)
        self.assertEqual(len(parsed),2)
        self.assertEqual(parsed[0][1:3],("2025.002","1.60"))
        self.assertEqual(parsed[1][1:3],("2026.006","1.01"))
        calls=[]
        def fake(url, limit, accept):
            calls.append(url)
            return PAGE if url.endswith("/Documentos") else PDF
        with tempfile.TemporaryDirectory() as folder:
            db=Path(folder)/"test.sqlite"
            result,more=archive.collect(db,fake)
            self.assertFalse(more)
            self.assertTrue(all("2 novos" in x for x in result))
            self.assertEqual(len(list(archive.directory(db).glob("*.pdf"))),1)
            self.assertEqual(len(calls),6)
            archive.collect(db,fake)
            self.assertEqual(len(calls),8)
            server=make_server(db,0)
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                base=f"http://127.0.0.1:{server.server_port}"
                with urlopen(base+"/publicacoes?q=2025.002",timeout=4) as r:
                    html=r.read().decode()
                    self.assertIn("Abrir PDF",html)
                    self.assertNotIn("Checagem básica de XML",html)
                    self.assertNotIn("Inspecionar pasta local",html)
                    self.assertNotIn("DFe conjunta",html)
                with urlopen(base+"/codigo",timeout=4) as r:
                    self.assertIn("Inspecionar pasta local",r.read().decode())
                with urlopen(base+"/analista/xml",timeout=4) as r:
                    html=r.read().decode()
                    self.assertIn("Checagem básica de XML",html)
                    self.assertNotIn("Inspecionar pasta local",html)
                with urlopen(base+"/nt/1",timeout=4) as r:
                    self.assertEqual(r.headers.get_content_type(),"application/pdf")
                    self.assertEqual(r.read(),PDF)
            finally:
                server.shutdown()
                server.server_close()
                thread.join()
    def test_reject_non_pdf_and_truncated_pdf(self):
        with tempfile.TemporaryDirectory() as folder:
            db=Path(folder)/"test.sqlite"
            for raw in (b"<html>erro</html>",b"%PDF-1.7\ntruncated"):
                with self.assertRaises(ValueError):
                    archive.save_pdf(db,raw)
            self.assertFalse(archive.directory(db).exists())