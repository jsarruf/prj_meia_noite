"""Local, read-only NF-e/NFC-e preflight. Never authorizes or transmits a note."""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date
from decimal import Decimal, ROUND_HALF_UP, localcontext
from pathlib import Path
from urllib.parse import unquote, urlsplit
from urllib.request import url2pathname

from . import core

MAX_XML = 250_000
MAX_SCHEMA = 5_000_000
MAX_CATALOG = 2_000_000
CENT = Decimal("0.01")
RTC = "NT 2025.002-RTC v1.62 (23/12/2026; conferir vigência)"
MOC = "MOC 7.0, Anexo I"
CATALOG_SOURCE = "https://dfe-portal.svrs.rs.gov.br/CFF/ClassificacaoTributaria"
RULE_VERSION = "1.1.0"
NT_VERSION = "1.62"
NT_PUBLISHED = date(2026, 12, 23)
NT_SOURCE = ("https://dfe-portal.svrs.rs.gov.br/NFE/DownloadArquivoEstatico/"
             "?sistema=NFE&tipoArquivo=3&nomeArquivo=NT_2025.002_v1.62_RTC_NF-e_IBS_CBS_IS_261223_1900.pdf")
# Reviewed implementation metadata: dates are from the historical timetable
# and rule observations in the published NT. Dates for older rule revisions
# are deliberately not inferred using this snapshot.
RTC_RULES = {
    "UB12-10": {"models": ("55", "65"), "hom": date(2026, 7, 1), "prod": None, "page": 50},
    "UB14-10": {"models": ("55", "65"), "page": 51},
    "UB14-20": {"models": ("55", "65"), "page": 51},
    "UB14-25": {"models": ("55", "65"), "page": 51},
    "UB16b-10": {"models": ("55",), "hom": date(2027, 2, 22), "prod": date(2027, 3, 22), "page": 53},
    "UB16c-10": {"models": ("55",), "hom": date(2027, 2, 22), "prod": date(2027, 3, 22), "page": 53},
    **{r: {"models": ("55", "65"), "hom": date(2026, 12, 7), "prod": date(2026, 12, 14), "page": p}
       for r, p in (("UB35-10", 55), ("UB54-10", 58), ("UB67-10", 64))},
    "UB54a-10": {"models": ("55", "65"), "page": 58},
    **{r: {"models": ("55", "65"), "page": 89} for r in
       ("W34-10", "W34-20", "W41-10", "W46-10", "W47-10", "W56-10")},
}


def version_key(value):
    match = re.fullmatch(r"(\d+)\.(\d+)([a-z]?)", value or "")
    return (int(match[1]), int(match[2]), match[3]) if match else None



def parser():
    from lxml import etree
    return etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True,
                           huge_tree=False, recover=False)


def read_limited(path, limit):
    with Path(path).open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Arquivo acima do limite.")
    return raw


def safe_document(raw, xml_parser, base_url=None):
    from lxml import etree
    root = etree.fromstring(raw, xml_parser, base_url=base_url)
    if root.getroottree().docinfo.doctype:
        raise ValueError("DTD e entidades não são permitidos.")
    return root


def compile_schema(entry):
    """Accept an operator-selected local XSD and dependencies inside its directory only."""
    from lxml import etree
    entry = Path(entry).resolve(strict=True)
    directory = entry.parent
    if entry.suffix.lower() != ".xsd":
        raise ValueError("Informe o XSD de entrada do pacote.")
    p = parser()

    class LocalSchemas(etree.Resolver):
        def resolve(self, url, public_id, context):
            parts = urlsplit(url)
            # Windows absolute paths may be passed without a file scheme.
            if parts.scheme not in ("", "file") and not re.match(r"^[A-Za-z]:[/\\]", url):
                raise ValueError("Dependência externa de XSD não permitida.")
            if parts.netloc or parts.query or parts.fragment:
                raise ValueError("Dependência externa de XSD não permitida.")
            candidate = Path(url2pathname(unquote(parts.path))) if parts.scheme == "file" else Path(unquote(url))
            if not candidate.is_absolute():
                candidate = directory / candidate
            candidate = candidate.resolve(strict=True)
            if not candidate.is_relative_to(directory) or candidate.suffix.lower() != ".xsd":
                raise ValueError("Dependência fora da pasta de schemas.")
            raw = read_limited(candidate, MAX_SCHEMA)
            safe_document(raw, parser())
            return self.resolve_string(raw, context, base_url=candidate.as_uri())

    p.resolvers.add(LocalSchemas())
    root = safe_document(read_limited(entry, MAX_SCHEMA), p, entry.as_uri())
    if root.tag != "{http://www.w3.org/2001/XMLSchema}schema" or root.get("targetNamespace") != core.NS[1:-1]:
        raise ValueError("XSD não corresponde ao namespace NF-e.")
    return etree.XMLSchema(root)


def load_catalog(path):
    """Normalized, explicitly versioned snapshot prepared by a fiscal reviewer."""
    data = json.loads(read_limited(path, MAX_CATALOG))
    if not isinstance(data, dict):
        raise ValueError("Catálogo inválido.")
    version = data.get("version")
    if not isinstance(version, str) or not re.fullmatch(r"[A-Za-z0-9._ -]{1,80}", version):
        raise ValueError("Versão do catálogo inválida.")
    if data.get("source") != CATALOG_SOURCE:
        raise ValueError("Informe a fonte oficial no catálogo.")
    start, end = (date.fromisoformat(data[k]) for k in ("valid_from", "valid_to"))
    if start > end:
        raise ValueError("Vigência inválida.")
    rows = data["entries"]
    if not isinstance(rows, list) or not rows:
        raise ValueError("Catálogo vazio.")
    entries = {}
    for row in rows:
        cst, code, models = row["cst"], row["cClassTrib"], row["models"]
        if (not isinstance(cst, str) or not re.fullmatch(r"[0-9]{3}", cst)
                or not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code)
                or code in entries or not isinstance(models, list)
                or any(m not in ("55", "65") for m in models)):
            raise ValueError("Registro de catálogo inválido ou duplicado.")
        entries[code] = (cst, models)
    return version, start, end, entries


def field(node, path):
    if node is None:
        return ""
    return (node.findtext("/".join(core.NS + name for name in path.split("/"))) or "").strip()


def element(node, path):
    if node is None:
        return None
    return node.find("/".join(core.NS + name for name in path.split("/")))


def validate(xml: str | bytes, *, schema_path=None, catalog_path=None, latest_nt_version=None):
    """Return JSON-compatible diagnostics; never persist or disclose XML values.

    'aprovado_no_escopo' means only the configured schema and implemented checks
    passed; it is not SEFAZ authorization or an instruction to transmit.
    """
    issues = []
    checks = {"estrutura": "pendente", "xsd": "pendente", "classificacao": "pendente",
              "calculos": "pendente", "revisao_nt": "pendente"}
    evaluations = {}
    result = {"rule_version": RULE_VERSION, "nt": {"number": "2025.002", "version": NT_VERSION,
              "published": NT_PUBLISHED.isoformat(), "source": NT_SOURCE,
              "latest_available": latest_nt_version, "coverage": "parcial", "rules": evaluations},
              "status": "inconclusivo", "modelo": None,
              "ambiente": None, "schema": None, "catalogo": None, "checks": checks,
              "diagnostics": issues, "autorizacao_sefaz": False}
    def add(code, level, path, message, correction, source=""):
        if code in RTC_RULES:
            source = f"{RTC}, p. {RTC_RULES[code]['page']}"
            if level == "alerta":
                evaluations[code] = "revisar"
        issues.append(dict(code=code, severity=level, path=path, message=message,
                           correction=correction, reference=source))
    def finish():
        for code in RTC_RULES:
            evaluations.setdefault(code, "nao_avaliada")
        levels = {i["severity"] for i in issues}
        if "erro" in levels:
            result["status"] = "reprovado"
        elif "alerta" in levels:
            result["status"] = "revisar"
        elif any(v == "pendente" for v in checks.values()):
            result["status"] = "inconclusivo"
        else:
            result["status"] = "aprovado_no_escopo"
        return result

    try:
        from lxml import etree
    except ImportError:
        add("DEPENDENCIA", "pendente", "XML", "lxml não instalado.", "Instale lxml no Python do Radar.")
        return finish()
    # The UI already supplies decoded Unicode; normalize only the declaration,
    # without mutating any business fields. CLI bytes preserve declared encoding.
    if isinstance(xml, str):
        xml = re.sub(r"^(\ufeff?<\?xml\s+[^?]*?encoding\s*=\s*)(['\"])[^'\"]+\2",
                     r'\1"UTF-8"', xml, count=1, flags=re.I).encode("utf-8")
    if not xml or len(xml) > MAX_XML:
        add("XML_TAMANHO", "erro", "XML", "XML ausente ou acima do limite.", "Informe uma nota de até 250 KB.")
        return finish()
    try:
        root = safe_document(xml, parser())
    except (etree.XMLSyntaxError, ValueError):
        add("XML_INVALIDO", "erro", "XML", "XML malformado ou com DTD/entidades.",
            "Revise a sintaxe e remova DTD/entidades.")
        return finish()
    if root.tag != core.NS + "NFe":
        add("XML_MODELO", "erro", "NFe", "Esperado documento NFe individual antes da transmissão.",
            "Use NF-e/NFC-e, não nfeProc, lote ou outro DF-e.")
        return finish()
    inf = element(root, "infNFe")
    model = field(inf, "ide/mod")
    env = field(inf, "ide/tpAmb")
    result.update(modelo=model if model in ("55", "65") else None,
                  ambiente=env if env in ("1", "2") else None)
    if inf is None or model not in ("55", "65"):
        add("XML_MODELO", "erro", "infNFe/ide/mod", "Modelo NF-e/NFC-e ausente ou inválido.",
            "Confira o namespace e ide/mod (55 ou 65).")
        return finish()
    if env not in ("1", "2"):
        add("XML_AMBIENTE", "erro", "infNFe/ide/tpAmb", "Ambiente ausente ou inválido.",
            "Informe produção (1) ou homologação (2).")
    try:
        issued = date.fromisoformat(field(inf, "ide/dhEmi")[:10])
    except ValueError:
        issued = None
        add("XML_DATA", "erro", "infNFe/ide/dhEmi", "Data de emissão ausente ou inválida.",
            "Confira dhEmi no leiaute vigente.")
    # Scope the rule snapshot to document date, environment and revision.
    newer = version_key(latest_nt_version)
    expected = version_key(NT_VERSION)
    nt_active = issued is not None and issued >= NT_PUBLISHED and env in ("1", "2")
    if not nt_active:
        add("NT_HISTORICA", "pendente", "NT 2025.002", "Data/ambiente fora da revisão de regras implementada.",
            "Selecione regras históricas revisadas para esta data.", RTC)
    elif latest_nt_version and (newer is None or newer > expected):
        nt_active = False
        add("NT_DESATUALIZADA", "pendente", "NT 2025.002", "Há uma revisão mais nova da NT informada no acervo.",
            "Atualize e teste o catálogo de regras antes de confiar na validação fiscal.", RTC)
    else:
        checks["revisao_nt"] = "ok"

    def applicable(code):
        rule = RTC_RULES[code]
        if not nt_active:
            evaluations.setdefault(code, "revisao_pendente")
            return False
        if model not in rule["models"]:
            evaluations.setdefault(code, "modelo_nao_aplicavel")
            return False
        key = "prod" if env == "1" else "hom"
        if key in rule and (rule[key] is None or issued < rule[key]):
            evaluations.setdefault(code, "vigencia_nao_atingida")
            return False
        evaluations.setdefault(code, "executada")
        return True

    for name in ("ide", "emit", "total"):
        if element(inf, name) is None:
            add("XML_GRUPO", "erro", "infNFe/" + name, "Grupo obrigatório não encontrado.",
                "Confira a montagem da nota e o XSD.")
    items = inf.findall(core.NS + "det")
    if not items:
        add("XML_ITENS", "erro", "infNFe/det", "Nenhum item encontrado.", "Informe os itens da nota.")
    checks["estrutura"] = "falhou" if any(i["severity"] == "erro" for i in issues) else "ok"

    if schema_path:
        try:
            schema = compile_schema(schema_path)
            result["schema"] = Path(schema_path).name
            if schema.validate(root):
                checks["xsd"] = "ok"
            else:
                checks["xsd"] = "falhou"
                for error in list(schema.error_log)[:20]:
                    # Never return the full lxml error (it may echo identifiers/values).
                    add("XSD_INVALIDO", "erro", f"linha {error.line}",
                        "O XML diverge do XSD selecionado.", "Revise o campo, ordem ou obrigatoriedade nessa linha.",
                        "Pacote XSD local")
        except (OSError, ValueError, etree.XMLSchemaParseError, etree.XMLSyntaxError):
            add("XSD_INDISPONIVEL", "pendente", "XSD", "Pacote local não pôde ser carregado.",
                "Confira o XSD de entrada, suas dependências e a versão/ambiente.")
    else:
        add("XSD_AUSENTE", "pendente", "XSD", "Schema completo não configurado.",
            "Configure o XSD oficial local correspondente ao documento, versão e ambiente.")

    catalog = None
    if catalog_path:
        try:
            version, start, end, entries = load_catalog(catalog_path)
            result["catalogo"] = version
            if issued is not None and start <= issued <= end:
                catalog = entries
            else:
                add("CATALOGO_VIGENCIA", "pendente", "IBSCBS", "Data da nota fora da vigência do catálogo.",
                    "Selecione tabela oficial aplicável à data.", CATALOG_SOURCE)
        except (OSError, ValueError, TypeError, KeyError):
            add("CATALOGO_INVALIDO", "pendente", "IBSCBS", "Catálogo local não pôde ser validado.",
                "Confira versão, vigência, fonte e registros.", CATALOG_SOURCE)

    def money(node, path, location):
        value = field(node, path)
        if not value:
            return None
        if not re.fullmatch(r"[0-9]{1,15}(?:\.[0-9]{1,10})?", value):
            add("NUMERO_INVALIDO", "erro", location + "/" + path, "Valor numérico inválido.",
                "Revise o formato decimal conforme o XSD.")
            return None
        return Decimal(value)

    def compare(actual, expected, code, location, reference):
        if code in RTC_RULES and not applicable(code):
            return
        if actual is not None and expected is not None and abs(actual - expected) > CENT:
            add(code, "alerta", location, "Divergência aritmética nas verificações implementadas.",
                "Confira os valores de origem e recalcule com as regras e exceções vigentes.", reference)

    groups = []
    rtc_items = 0
    classified = 0
    checked_calcs = 0
    for index, item in enumerate(items, 1):
        location = f"infNFe/det[{index}]"
        prod = element(item, "prod")
        if prod is None or element(item, "imposto") is None:
            add("XML_ITEM", "erro", location, "Grupo de produto ou imposto ausente.", "Revise a montagem do item.")
        # Normal invoices only. Facultative SEFAZ checks remain alerts, never hard rejection.
        if field(inf, "ide/finNFe") == "1" and prod is not None:
            v = money(prod, "vProd", location + "/prod")
            for qtag, utag, code in (("qCom", "vUnCom", "I11-10"), ("qTrib", "vUnTrib", "I11-20")):
                q, u = money(prod, qtag, location + "/prod"), money(prod, utag, location + "/prod")
                if v is not None and q is not None and u is not None:
                    checked_calcs += 1
                    with localcontext() as ctx:
                        ctx.prec = 60
                        expected = (q * u).quantize(CENT, rounding=ROUND_HALF_UP)
                    compare(v, expected, code,
                            location + "/prod/vProd", MOC)
        rtc = element(item, "imposto/IBSCBS")
        # UB12-10: scope only unequivocal normal, CRT=3 cases without ANP.
        # Other cases require the referenced invoice and the mono fuel table.
        ordinary = field(inf, "emit/CRT") == "3" and field(inf, "ide/finNFe") == "1" and not field(prod, "comb/cProdANP")
        if ordinary:
            active = applicable("UB12-10")
            if rtc is None:
                if active:
                    add("UB12-10", "alerta", location + "/imposto/IBSCBS",
                        "Grupo IBS/CBS ausente em nota normal de regime normal em homologação.",
                        "Confira o preenchimento do IBS/CBS conforme a vigência e exceções da NT.", RTC)
                elif nt_active and env == "1":
                    add("RTC_OBRIGACAO_LEGAL", "pendente", location + "/imposto/IBSCBS",
                        "Grupo IBS/CBS não informado; a regra UB12-10 ainda não está ativada em produção nesta revisão.",
                        "Não confunda ausência de rejeição com dispensa da obrigação; confirme com o fiscal.", RTC)
        if rtc is None:
            continue
        rtc_items += 1
        cst, code = field(rtc, "CST"), field(rtc, "cClassTrib")
        loc = location + "/imposto/IBSCBS"
        if not re.fullmatch(r"[0-9]{3}", cst) or not re.fullmatch(r"[0-9]{6}", code):
            add("RTC_FORMATO", "erro", loc, "CST ou cClassTrib ausente ou formato inválido.",
                "Confira o grupo IBS/CBS no XSD e na tabela oficial.", RTC)
        elif catalog is not None and applicable("UB14-10"):
            classified += 1
            if code not in catalog:
                add("UB14-10", "alerta", loc + "/cClassTrib", "Código não localizado no catálogo configurado.",
                    "Confira o código e a completude da tabela oficial.", RTC)
            else:
                expected_cst, models = catalog[code]
                if applicable("UB14-20") and cst != expected_cst:
                    add("UB14-20", "alerta", loc + "/CST", "Par CST/cClassTrib divergente do catálogo.",
                        "Revise a classificação tributária do item.", RTC)
                if applicable("UB14-25") and model not in models:
                    add("UB14-25", "alerta", loc + "/cClassTrib", "Classificação não habilitada para o modelo na tabela.",
                        "Revise os indicadores de NF-e/NFC-e.", RTC)
        group = element(rtc, "gIBSCBS")
        if group is not None:
            group_loc = loc + "/gIBSCBS"
            groups.append((group_loc, group))
            base = money(group, "vBC", group_loc)
            for field_name, rule in (("vRedBCIBS", "UB16b-10"), ("vRedBCCBS", "UB16c-10")):
                if field(group, "gRedBC/" + field_name) and applicable(rule):
                    reduction_amount = money(group, "gRedBC/" + field_name, group_loc)
                    if base is not None and reduction_amount is not None and reduction_amount > base:
                        add(rule, "alerta", group_loc + "/gRedBC/" + field_name,
                            "Redução de base supera a base informada.", "Confira a redução e a base de cálculo.", RTC)
            # Formula checks use only reported values, not the fiscal determination
            # of the correct base/rate. Missing optional groups are zero; if present
            # but malformed, skip the calculation (the XSD reports the structure).
            for sub, rate, value, reduction, rule in (
                ("gIBSUF", "pIBSUF", "vIBSUF", "vRedBCIBS", "UB35-10"),
                ("gIBSMun", "pIBSMun", "vIBSMun", "vRedBCIBS", "UB54-10"),
                ("gCBS", "pCBS", "vCBS", "vRedBCCBS", "UB67-10"),
            ):
                part = element(group, sub)
                if part is None:
                    continue
                part_loc = group_loc + "/" + sub
                rate_path = "gRed/pAliqEfet" if element(part, "gRed") is not None else rate
                rate_value = money(part, rate_path, part_loc)
                amount = money(part, value, part_loc)
                red = money(group, "gRedBC/" + reduction, group_loc) if field(group, "gRedBC/" + reduction) else Decimal(0)
                dif = money(part, "gDif/vDif", part_loc) if element(part, "gDif") is not None else Decimal(0)
                returned = money(part, "gDevTrib/vDevTrib", part_loc) if element(part, "gDevTrib") is not None else Decimal(0)
                if all(v is not None for v in (base, rate_value, amount, red, dif, returned)):
                    with localcontext() as ctx:
                        ctx.prec = 60
                        expected = ((base - red) * rate_value / 100 - dif - returned).quantize(CENT, rounding=ROUND_HALF_UP)
                    checked_calcs += 1
                    compare(amount, expected, rule, part_loc + "/" + value, RTC)
            # A presumed credit can reduce IBS; without its indicator we cannot
            # decide how much to deduct. Skip that comparison in those cases.
            if not any(node.tag.rsplit("}", 1)[-1].startswith("gCredPres") for node in rtc.iter()):
                values = [money(group, path, group_loc) for path in ("gIBSUF/vIBSUF", "gIBSMun/vIBSMun", "vIBS")]
                if all(v is not None for v in values):
                    checked_calcs += 1
                    compare(values[2], values[0] + values[1], "UB54a-10", group_loc + "/vIBS", RTC)

    if classified and catalog is not None:
        checks["classificacao"] = "revisar" if any(i["code"].startswith("UB14-") for i in issues) else "ok"
    elif catalog is None:
        add("CATALOGO_AUSENTE", "pendente", "IBSCBS", "Classificações não conferidas em tabela vigente.",
            "Configure uma tabela oficial revisada, com vigência.", CATALOG_SOURCE)
    else:
        add("RTC_NAO_AVALIADO", "pendente", "IBSCBS", "Nenhum par RTC pôde ser conferido.",
            "Confirme se IBS/CBS é exigido para a operação e vigência.")

    # Totals for ordinary gIBSCBS only. Don't infer missing credits, special regimes or rates.
    totals = element(inf, "total/IBSCBSTot")
    if rtc_items and totals is None and applicable("W34-20"):
        add("W34-20", "alerta", "infNFe/total/IBSCBSTot", "Itens têm IBSCBS mas não há total IBS/CBS.",
            "Confira a geração de totais e as exceções vigentes.", RTC)
    if totals is not None and not rtc_items and applicable("W34-10"):
        add("W34-10", "alerta", "infNFe/total/IBSCBSTot", "Total IBS/CBS presente sem grupo IBS/CBS nos itens.",
            "Confira a geração dos grupos e totais.", RTC)
    # W35-10 was explicitly removed in NT v1.62; do not generate that alert.
    for item_path, total_path, code in (
        ("gIBSUF/vIBSUF", "gIBS/gIBSUF/vIBSUF", "W41-10"),
        ("gIBSMun/vIBSMun", "gIBS/gIBSMun/vIBSMun", "W46-10"),
        ("vIBS", "gIBS/vIBS", "W47-10"),
        ("gCBS/vCBS", "gCBS/vCBS", "W56-10"),
    ):
        if groups and totals is not None:
            values = [money(g, item_path, loc) for loc, g in groups]
            actual = money(totals, total_path, "infNFe/total/IBSCBSTot")
            if actual is not None and all(v is not None for v in values):
                checked_calcs += 1
                compare(actual, sum(values, Decimal(0)), code,
                        "infNFe/total/IBSCBSTot/" + total_path, RTC)
    if any(i["code"] == "XML_ITEM" for i in issues):
        checks["estrutura"] = "falhou"
    if checked_calcs:
        checks["calculos"] = "revisar" if any(i["severity"] == "alerta" and i["code"].startswith(("I11-", "W", "UB16", "UB35-", "UB54", "UB67-")) for i in issues) else "ok"
    else:
        add("CALCULOS_NAO_AVALIADOS", "pendente", "infNFe", "Não houve valores suficientes para as comparações.",
            "Confira os grupos de produto e totais no schema.")
    return finish()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("xml", help="Arquivo XML local; use - para entrada padrão")
    ap.add_argument("--schema", help="XSD oficial local de entrada")
    ap.add_argument("--catalog", help="Snapshot JSON de classificações com vigência")
    ap.add_argument("--latest-nt-version", help="Última versão conhecida da NT 2025.002 (bloqueia conclusão se mais nova)")
    args = ap.parse_args()
    try:
        raw = sys.stdin.buffer.read(MAX_XML + 1) if args.xml == "-" else read_limited(args.xml, MAX_XML)
        result = validate(raw, schema_path=args.schema, catalog_path=args.catalog, latest_nt_version=args.latest_nt_version)
    except (OSError, ValueError):
        result = {"status": "inconclusivo", "diagnostics": [{"code": "LEITURA", "severity": "pendente",
                  "message": "Não foi possível ler o XML local dentro do limite."}], "autorizacao_sefaz": False}
    print(json.dumps(result, ensure_ascii=True))
    return {"aprovado_no_escopo": 0, "reprovado": 1, "revisar": 2, "inconclusivo": 3}[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
