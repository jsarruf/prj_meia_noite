"""Arquivo local de PDFs públicos da SVRS. Não lê o repositório do emissor."""
from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import tempfile
import threading
from html.parser import HTMLParser
from pathlib import Path, PureWindowsPath
from urllib.parse import urlencode
from urllib.request import Request, build_opener

from . import core

BASE = "https://dfe-portal.svrs.rs.gov.br"
HANDLER = re.compile(r"""\s*download_arquivo_estatico\(\s*'([A-Za-z]+)'\s*,\s*3\s*,\s*'([^']+)'\s*\)\s*;?\s*""")
NOTE = re.compile(r"\bnota\s+t[eé´]cnica\b|\bnota\s+te´cnica\b", re.I)
NUMBER = re.compile(r"\b(20\d{2})[ ._-]+(\d{2,3})\b")
VERSION = re.compile(r"\bv(?:ers[aã]o)?\s*\.?\s*(\d+)[._ ](\d+)([a-z]?)", re.I)
MAX_PDF = 25_000_000
LOCK = threading.Lock()
SYSTEMS = {"NFE", "NFCE", "DFE"}

class Catalog(HTMLParser):
    def __init__(self, model):
        super().__init__(convert_charrefs=True)
        self.model = model
        self.in_heading = False
        self.link = None
        self.title = []
        self.in_time = False
        self.date = ""
        self.time = []
        self.documents = {}
    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "time":
            self.in_time = True
            self.time = [attrs.get("datetime") or ""]
        elif tag == "h2":
            self.in_heading = True
            self.link = None
            self.title = []
        elif tag == "a" and self.in_heading:
            self.link = HANDLER.fullmatch(attrs.get("onclick") or "")
    def handle_data(self, s):
        if self.in_heading:
            self.title.append(s)
        if self.in_time:
            self.time.append(s)
    def handle_endtag(self, tag):
        if tag == "time" and self.in_time:
            self.in_time = False
            text = " ".join(self.time)
            iso = re.search(r"\b\d{4}-\d{2}-\d{2}\b", text)
            dmy = re.search(r"(\d{2})/(\d{2})/(\d{4})", text)
            self.date = iso[0] if iso else ("-".join(dmy[i] for i in (3,2,1)) if dmy else "")
        if tag != "h2" or not self.in_heading:
            return
        self.in_heading = False
        title = " ".join("".join(self.title).split())
        if not self.link or not NOTE.search(title):
            return
        system, name = self.link.groups()
        system = system.upper()
        if system not in SYSTEMS or not name.lower().endswith(".pdf") or not 5 < len(name) <= 250:
            return
        if PureWindowsPath(name).name != name or any(c in name for c in "/\\:\x00\r\n"):
            return
        normalized = re.sub(r"(?i)\bnt(?=\d)", "NT ", name.replace("_"," "))
        n = NUMBER.search(title) or NUMBER.search(normalized)
        v = VERSION.search(title) or VERSION.search(normalized)
        number = f"{n[1]}.{n[2].zfill(3)}" if n else ""
        version = f"{v[1]}.{v[2]}{v[3]}" if v else ""
        url = f"{BASE}/{system}/DownloadArquivoEstatico/?" + urlencode(
            {"sistema":system,"tipoArquivo":3,"nomeArquivo":name})
        self.documents.setdefault(url,(self.model, number, version, title[:300], self.date, url))

def catalog(model, raw):
    p = Catalog(model)
    p.feed(raw.decode("utf-8-sig", errors="replace"))
    if not p.documents:
        raise ValueError("Nenhum PDF de NT encontrado no catálogo.")
    return list(p.documents.values())

def setup(c):
    c.execute("""CREATE TABLE IF NOT EXISTS nt_archive (
        id INTEGER PRIMARY KEY, model TEXT NOT NULL, number TEXT NOT NULL, version TEXT NOT NULL,
        title TEXT NOT NULL, published TEXT NOT NULL, source_url TEXT NOT NULL, digest TEXT,
        stored_at TEXT, error TEXT, attempted TEXT, UNIQUE(model,source_url))""")
    c.execute("""CREATE TABLE IF NOT EXISTS nt_sync (
        model TEXT PRIMARY KEY, checked TEXT NOT NULL, detail TEXT NOT NULL, ok INTEGER NOT NULL)""")

def read_public(url, limit, accept):
    # URLs are either fixed catalog URLs or derived from validated filenames and three fixed SVRS routes.
    req = Request(url,headers={"User-Agent":"MeiaNoiteRadarFiscal/0.2","Accept":accept})
    with build_opener(core.NoRedirect()).open(req,timeout=15) as f:
        blocks = bytearray()
        while len(blocks) <= limit:
            block = f.read(min(131072,limit+1-len(blocks)))
            if not block:
                break
            blocks.extend(block)
        if len(blocks) > limit:
            raise ValueError("Resposta acima do limite.")
    return bytes(blocks)

def directory(db_path):
    return Path(db_path).resolve().parent / "notas-tecnicas"

def pdf_path(db_path,digest):
    if not isinstance(digest,str) or not re.fullmatch(r"[0-9a-f]{64}",digest):
        return None
    return directory(db_path) / f"{digest}.pdf"

def save_pdf(db_path, raw):
    if not raw.startswith(b"%PDF-") or b"%%EOF" not in raw[-4096:] or not 20 <= len(raw) <= MAX_PDF:
        raise ValueError("Resposta não é um PDF completo dentro do limite.")
    digest = hashlib.sha256(raw).hexdigest()
    target = pdf_path(db_path,digest)
    target.parent.mkdir(parents=True,exist_ok=True)
    if not target.is_file():
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as f:
                tmp = Path(f.name)
                f.write(raw)
            os.replace(tmp,target)
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
    return digest

def collect(db_path, read=None, batch=6):
    read = read or read_public
    if not LOCK.acquire(blocking=False):
        return ["A atualização já está em andamento."], False
    results = []
    more = False
    try:
        for model,url in core.SOURCES.items():
            try:
                entries = catalog(model,read(url,4_000_000,"text/html"))
                with core.db(db_path) as c:
                    setup(c)
                    c.executemany("INSERT OR IGNORE INTO nt_archive(model,number,version,title,published,source_url) VALUES(?,?,?,?,?,?)",entries)
                    pending = c.execute("""SELECT id, source_url FROM nt_archive WHERE model=? AND digest IS NULL
                        ORDER BY attempted IS NOT NULL, attempted, published DESC, id LIMIT ?""",(model,batch)).fetchall()
                saved=errors=0
                for row in pending:
                    try:
                        digest=save_pdf(db_path,read(row["source_url"],MAX_PDF,"application/pdf, application/octet-stream"))
                        with core.db(db_path) as c:
                            c.execute("UPDATE nt_archive SET digest=?,stored_at=?,error=NULL,attempted=? WHERE id=?",
                                      (digest,core.utc(),core.utc(),row["id"]))
                        saved += 1
                    except (OSError, ValueError):
                        errors += 1
                        with core.db(db_path) as c:
                            c.execute("UPDATE nt_archive SET error=?,attempted=? WHERE id=?",
                                      ("Não foi possível obter um PDF válido da SVRS.",core.utc(),row["id"]))
                with core.db(db_path) as c:
                    left=c.execute("SELECT count(*) FROM nt_archive WHERE model=? AND digest IS NULL",(model,)).fetchone()[0]
                    new_left=c.execute("SELECT count(*) FROM nt_archive WHERE model=? AND digest IS NULL AND attempted IS NULL",(model,)).fetchone()[0]
                    more = more or bool(new_left)
                    msg=f"{saved} novos PDF(s) salvos · {left} pendente(s)"
                    if errors:
                        msg+=f" · {errors} falha(s) neste lote"
                    c.execute("INSERT OR REPLACE INTO nt_sync VALUES(?,?,?,1)",(model,core.utc(),msg))
                results.append(f"{model}: {msg}.")
            except (OSError, ValueError):
                msg="Catálogo indisponível ou alterado. O arquivo anterior foi preservado."
                with core.db(db_path) as c:
                    setup(c)
                    c.execute("INSERT OR REPLACE INTO nt_sync VALUES(?,?,?,0)",(model,core.utc(),msg))
                results.append(f"{model}: {msg}")
        return results,more
    finally:
        LOCK.release()

def watch(db_path, stop):
    while not stop.is_set():
        try:
            _, more = collect(db_path)
        except (OSError, sqlite3.Error):
            # Preserve the last successful state and try again next cycle.
            more = False
        stop.wait(90 if more else 6*60*60)