"""Cria um acervo isolado com uma NT fictícia de NFC-e e duas versões em PDF."""
import argparse
from pathlib import Path

from radar import archive, core

TITLE = "NT FICTÍCIA 2099.001 · Campo vTaxaDemo"
QUESTION = "Como o sistema funciona hoje e o que muda com essa NT?"
NOTES = {
    "1.00": (
        "Nota Técnica FICTÍCIA 2099.001 v1.00",
        "Seção 2 - Regra de emissão.",
        "No modelo 65 em homologação, o campo vTaxaDemo é opcional.",
        "A ausência de vTaxaDemo é aceita nesse cenário.",
    ),
    "1.10": (
        "Nota Técnica FICTÍCIA 2099.001 v1.10",
        "Seção 2 - Regra de emissão.",
        "No modelo 65 em homologação, o campo vTaxaDemo passa a ser obrigatório.",
        "A ausência de vTaxaDemo deve ser rejeitada nesse cenário.",
        "Vigência em homologação: 01/02/2099.",
    ),
}
REPO = Path(__file__).resolve().parent / "impacto" / "repositorio"


def pdf(lines):
    commands = [b"BT /F1 12 Tf 45 790 Td 22 TL"]
    for line in lines:
        text = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        commands.append(f"({text}) Tj T*".encode("cp1252"))
    stream = b"\n".join(commands + [b"ET"])
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
    ]
    document = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(document))
        document.extend(b"%d 0 obj\n%s\nendobj\n" % (number, obj))
    xref = len(document)
    document.extend(b"xref\n0 6\n0000000000 65535 f \n")
    for offset in offsets:
        document.extend(b"%010d 00000 n \n" % offset)
    document.extend(b"trailer << /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % xref)
    return bytes(document)


def seed(db_path):
    with core.db(db_path) as c:
        archive.setup(c)
        for version, lines in NOTES.items():
            digest = archive.save_pdf(db_path, pdf(lines))
            c.execute(
                """INSERT OR IGNORE INTO nt_archive
                   (model, number, version, title, published, source_url, digest, stored_at)
                   VALUES ('NFC-e', '2099.001', ?, ?, '', ?, ?, ?)""",
                (version, TITLE, f"fixture:2099.001:{version}", digest, core.utc()),
            )
        return c.execute("SELECT id FROM nt_archive WHERE source_url='fixture:2099.001:1.10'").fetchone()[0]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("data/impacto-demo/radar.sqlite"))
    args = parser.parse_args()
    seed(args.db)
    print(f"Acervo sintético em {args.db}. Repositório sintético em {REPO}.")
