from __future__ import annotations
import argparse
import csv
import html
import io
import os
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import core as m
from . import archive, impact, repoqa, preflight

def h(o): return html.escape(str(o),quote=True)
def table(head, rows):
    return "<div class='scroll'><table><thead><tr>"+"".join(f"<th>{h(i)}</th>" for i in head)+"</tr></thead><tbody>"+ "".join("<tr>"+"".join(f"<td>{h(t)}</td>" for t in r)+"</tr>" for r in rows)+"</tbody></table></div>"
def heading(n,title,description):
    return f"<div class='sec'><span>{n}</span><div><h2>{title}</h2><p>{description}</p></div></div>"
def day(s):
    return f"{s[8:10]}/{s[5:7]}/{s[:4]}" if len(s)>=10 else 'não informada'

AREA_LABELS = dict(zip(impact.AREAS, ("Cadastro", "Cálculo", "Montagem do XML", "Integrações", "Testes")))


def impact_recommendations(result):
    recommendations = result["code"]["testes_recomendados"]
    return (table(["Cenário", "Objetivo"], [(item["cenario"], item["objetivo"]) for item in recommendations])
            if recommendations else "<p>Nenhum cenário específico foi identificado.</p>")


def impact_analyst(result, question, current):
    states = {"nao_encontrado": "Não encontrei evidência nas áreas analisadas.",
              "nao_analisado": "Área sem evidência analisável nesta execução."}
    areas = []
    for key, area in result["code"]["areas"].items():
        detail = states.get(area["status"], area["resumo"])
        sources = " ".join(f"[{ref}]" for ref in area["evidencias"])
        areas.append(f"<li><strong>{AREA_LABELS[key]}</strong> · {h(detail)} {h(sources)}</li>")
    fiscal = result["fiscal"]
    if fiscal["versao_anterior_indisponivel"]:
        warning = "<p>Versão anterior indisponível para comparação no acervo local.</p>"
    else:
        warning = ""
    if fiscal["vigencia_indisponivel"]:
        warning += "<p>Vigência não localizada para pelo menos um requisito, ou faltam requisitos documentados.</p>"
    changes = table(
        ["Requisito ou mudança", "Modelo", "Ambiente", "Vigência", "Referências"],
        [(item["descricao"], item["modelo"], item["ambiente"], item["vigencia"],
          ", ".join(item["evidencias"])) for item in fiscal["mudancas"]],
    ) if fiscal["mudancas"] else "<p>Os trechos locais não sustentam uma mudança identificável.</p>"
    sources = "".join(
        f"<li><strong>{h(row['id'])}</strong> · <a href='/nt/{int(row['documento'])}'>"
        f"{h(row['titulo'])} · v{h(row['versao'])} · página {int(row['pagina'])}</a><br>{h(row['trecho'])}</li>"
        for row in result["note_evidence"]
    )
    review = result["review"]
    cited = ", ".join(review["evidencias"])
    scan = f"{result['files_read']} arquivo(s) lido(s)" + (" · varredura parcial" if result["capped"] else "")
    return f"""<h2>{h(question)}</h2>
<p><strong>Revisão · {h(review['status'])}</strong> · {h(review['justificativa'])} {h(cited)}</p>
<h3>Hoje no sistema</h3><ul>{''.join(areas)}</ul><p>{scan}. <a href='/codigo'>Ver arquivos, linhas e testes</a></p>
<h3>O que a NT exige</h3><p><a href='/nt/{int(current["id"])}'>{h(current["title"])} · v{h(current["version"])}</a></p>
{warning}{changes}<details><summary>Trechos e páginas da NT</summary><ul>{sources}</ul></details>
<h3>Como validar no XML</h3>{impact_recommendations(result)}
<p>Validação XML/XSD e regressão ainda pendentes. <a href='/analista/xml'>Abrir teste de XML</a>.</p>"""


def impact_code(result, current):
    rows = [(row["id"], row["arquivo"], row["linha"] if row["linha"] == row["fim"]
             else f"{row['linha']}–{row['fim']}", row["simbolo"]) for row in result["code_evidence"]]
    evidence = (table(["ID", "Arquivo relativo", "Linhas", "Símbolo"], rows)
                if rows else "<p>Nenhuma evidência de código localizada nesta análise.</p>")
    return (f"<h3>Última análise de impacto · {h(current['title'])} · v{h(current['version'])}</h3>"
            f"{evidence}<h3>Testes recomendados</h3>{impact_recommendations(result)}"
            "<p>Validação XML/XSD e regressão ainda pendentes.</p>")


def preflight_html(result):
    labels = {"aprovado_no_escopo": "Aprovado no escopo implementado",
              "reprovado": "Falha de pré-validação", "revisar": "Revisão necessária",
              "inconclusivo": "Validação incompleta"}
    checks = table(["Verificação", "Resultado"], list(result["checks"].items()))
    nt = result["nt"]
    rules = table(["Regra NT", "Estado"], list(nt["rules"].items()))
    nt_info = (f"<p>Pacote de regras: <strong>NT {h(nt['number'])} v{h(nt['version'])}</strong> · "
               f"<a href='{h(nt['source'])}' target='_blank' rel='noreferrer'>PDF oficial</a> · "
               f"Última revisão no acervo: {h(nt['latest_available'] or 'não informada')} · cobertura parcial.</p>")
    rows = [(i["severity"], i["code"], i["path"], i["message"], i["correction"], i["reference"])
            for i in result["diagnostics"]]
    findings = table(["Nível", "Regra", "Local", "Problema", "Sugestão", "Referência"], rows) if rows else "<p>Nenhuma divergência nas verificações executadas.</p>"
    return (f"<h3>{h(labels[result['status']])}</h3>"
            f"<p>Modelo: {h(result['modelo'] or 'não identificado')} · Ambiente: {h(result['ambiente'] or 'não identificado')} · "
            f"XSD: {h(result['schema'] or 'não verificado')} · Catálogo: {h(result['catalogo'] or 'não verificado')}</p>"
            + nt_info + checks + findings + "<details><summary>Regras NT verificadas ou não aplicadas</summary>" + rules + "</details>" +
            "<p class='muted'>Pré-validação parcial: não equivale à autorização SEFAZ, não verifica assinatura, cadastros externos nem todas as regras fiscais. Nenhuma nota foi transmitida.</p>")


def make_server(db_path, port, model="", repo=None, preflight_schema=None, preflight_catalog=None):
    token=secrets.token_urlsafe(22)
    data={"scan":None,"repo":"","impact":""}
    with m.db(db_path) as c:
        archive.setup(c)
        c.execute("CREATE TABLE IF NOT EXISTS radar_settings (name TEXT PRIMARY KEY, value TEXT NOT NULL)")
        row=c.execute("SELECT value FROM radar_settings WHERE name='repo'").fetchone()
        configured={"repo":row[0] if row else ""}
    def is_configured():
        try: return bool(configured["repo"] and m.normalize_root(configured["repo"]))
        except (ValueError,OSError): return False
    def form(action, body, label):
        return (f"<form method='post' action='/{action}'><input type='hidden' name='csrf' value='{token}'>"+
                body+f"<button>{h(label)}</button></form>")
    def box(name,caption,placeholder=""):
        return f"<label>{h(caption)}<textarea name='{name}' rows='4' placeholder='{h(placeholder)}' required></textarea></label>"
    def render(message="", extra="", view="publicacoes", query="", nt_id=""):
        with m.db(db_path) as c:
            status={r["model"]:dict(r) for r in c.execute("SELECT * FROM status")}
            archive.setup(c)
            archive_status=c.execute("SELECT * FROM nt_sync ORDER BY model").fetchall()
            docs=c.execute("SELECT * FROM nt_archive ORDER BY published DESC, number DESC, model, id").fetchall()
            archive_count=sum(bool(d["digest"]) for d in docs)
            refs=c.execute("SELECT id,nt,locator FROM references_local ORDER BY id DESC LIMIT 8").fetchall()
            reviews=dict(c.execute("SELECT rule,status FROM reviews WHERE workspace=?",(data["repo"],)).fetchall())
            count=c.execute("SELECT count(DISTINCT number||':'||version) FROM publications").fetchone()[0]
        alert=f"<aside id='resultado' role='status'>{h(message)}</aside>" if message else ""
        if extra: alert+="<section class='panel'>"+extra+"</section>"
        urls=" · ".join(f"<a href='{h(u)}' rel='noreferrer' target='_blank'>{h(n)} na SVRS ↗</a>" for n,u in m.SOURCES.items())
        check="".join(f"<p><strong>{h(n)}</strong> · {h(status[n]['detail'])} <small>Consulta em {h(status[n]['checked'].replace('T',' '))}</small></p>" for n in m.SOURCES if n in status)
        nav="".join(
            f"<a href='/{slug}'" + (" aria-current='page'" if view==slug or (slug=="analista" and view in {"perguntas","xml","prevalidacao"}) else "") + f">{h(label)}</a>"
            for slug,label in (("publicacoes","Publicações"),("codigo","Código"),("analista","Bancada do analista")))
        search=("<form action='/publicacoes' method='get' role='search'>"
                f"<label>Buscar por NT, versão, título ou modelo<input name='q' maxlength='80' value='{h(query)}' placeholder='2025.002 ou NFC-e'></label>"
                "<button>Buscar</button> <a href='/publicacoes'>Limpar</a></form>")
        archive_check="".join(f"<p><strong>{h(r['model'])}</strong> · {h(r['detail'])} <small>{h(r['checked'].replace('T',' '))}</small></p>" for r in archive_status)
        match=m.tokens(query)
        def row(r):
            pdf=(f"<a href='/nt/{int(r['id'])}' target='_blank' rel='noreferrer'>Abrir PDF ↗</a>" if r["digest"]
                 else ("Falhou; nova tentativa automática" if r["error"] else "Na fila"))
            cells=[r["model"],r["title"],r["version"] or "—",day(r["published"])]
            return "<tr>"+"".join(f"<td>{h(t)}</td>" for t in cells)+f"<td>{pdf}</td></tr>"
        visible=[r for r in docs if not match or match <= m.tokens(f'{r["title"]} {r["model"]} {r["version"]} {r["number"]}')]
        pubs=("<div class='scroll'><table><thead><tr><th>Modelo</th><th>Nota técnica</th><th>Versão</th><th>Publicação</th><th>Arquivo local</th></tr></thead><tbody>"
              +"".join(map(row,visible))+"</tbody></table></div>") if visible else "<p>Nenhum resultado. A primeira coleta pode levar alguns minutos.</p>"

        hit_html=""
        kpi=0
        if data["scan"] is not None:
            hits,counts,visited,capped,skipped=data["scan"]; kpi=sum(counts.values())
            hit_html=f"<p><strong>{visited}</strong> arquivos lidos · {kpi} ocorrências · {skipped} arquivos ignorados por leitura, tamanho ou formato.</p>"
            if capped: hit_html+="<aside>Varredura parcial: atingiu o limite de arquivos ou bytes.</aside>"
            for k,rule in m.RULES.items():
                occurrences=hits[k]
                hit_html+=f"<details open><summary>{h(rule['label'])} · {counts[k]} ocorrência(s)</summary><p>{h(rule['review'])}</p>"
                hit_html+=table(["Arquivo relativo","Linha","Termo"],occurrences) if occurrences else "<p>Nenhum indício textual encontrado. Isso não comprova ausência de implementação.</p>"
                if counts[k]>len(occurrences): hit_html+=f"<p>Mostrando {len(occurrences)} do total acima.</p>"
                choice="".join(f"<option {'selected' if reviews.get(k,'Pendente')==x else ''}>{h(x)}</option>" for x in ("Pendente","Em análise","Revisado"))
                hit_html+=form("review",f"<input type='hidden' name='rule' value='{h(k)}'><label>Status do analista <select name='status'>{choice}</select></label>","Salvar status")+"</details>"
            hit_html+="<p><a href='/relatorio.csv'>Exportar relatório de indícios (CSV) ↓</a></p>"
        analyst_nav="<nav class='subnav' aria-label='Bancada do analista'>"+"".join(
            f"<a href='/{route}'"+(" aria-current='page'" if view==v else "")+f">{h(label)}</a>"
            for route,v,label in (("analista","analista","Impacto de NT"),("analista/xml","xml","Teste de XML"),("analista/prevalidacao","prevalidacao","Pré-validação fiscal"),
                                  ("analista/perguntas","perguntas","Referências e perguntas")))+"</nav>"
        options="".join(f"<option value='{int(d['id'])}'{' selected' if str(d['id'])==nt_id else ''}>"
                        f"{h(d['model'])} | {h(d['title'])} | v{h(d['version'] or '—')} | {day(d['published'])}</option>"
                        for d in docs if d["digest"])
        select_nt=f"<label>Nota técnica arquivada<select name='nt_id' required><option value=''>Selecione a versão</option>{options}</select></label>"
        compare_hint=("<p>Repositório configurado para leitura local.</p>" if is_configured() else
            "<aside>O dev pode configurar o repositório em <a href='/codigo'>Código</a> para incluir evidências da implementação.</aside>")
        root_field=fr"<label>Pasta do repositório no computador<input name='repo' placeholder='C:\projetos\copia-local' value='{h(configured['repo'] or data['repo'])}' maxlength='900'></label>"
        # Reference passages are stored only in the local SQLite db and displayed only on request as evidence.
        ref_cad=table(["ID","NT / fonte","Página ou seção"],[(r["id"],r["nt"],r["locator"]) for r in refs]) if refs else "<p>Nenhum trecho oficial cadastrado para o assistente.</p>"
        ai_field="<p>Busca textual local habilitada. Para síntese com IA, configure um Ollama local pelo terminal do painel.</p>"
        if model: ai_field=f"<p>IA local configurada: <code>{h(model)}</code>. Quando houver trechos pertinentes, gera um resumo e sugere testes. Confira a resposta nas fontes.</p>"
        body=f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Meia-Noite | Radar Fiscal</title><link rel="stylesheet" href="/style.css?v=4">{"<script src='/impact-progress.js' defer></script>" if view == "analista" else ""}</head><body class="{h(view)}"><header><a class="brand" href="/">Meia-Noite <span>RADAR FISCAL</span></a><nav aria-label="Áreas do painel">{nav}</nav><span class="tag">LOCAL · V3</span></header><main>
<div class="hero"><p class="strap">ENGENHARIA FISCAL · NF-e 55 / NFC-e 65</p><h1>O que mudou.<br>Onde revisar.</h1><p>Monitore publicações oficiais e relacione as mudanças ao emissor local, sem enviar o código a serviços externos.</p><div class="metrics"><div><span>PDFs no arquivo</span><strong>{archive_count}</strong></div><div><span>Indícios na última varredura</span><strong>{kpi}</strong></div><div><span>Modelo de trabalho</span><strong>Somente leitura</strong></div></div></div>
{analyst_nav if view in {"analista","xml","perguntas","prevalidacao"} else ""}{alert}
<!--view:publicacoes--><section class="panel" id="fontes">{heading("01","Publicações oficiais","O painel consulta a SVRS ao iniciar e baixa os PDFs em lotes. Com a fila vazia, verifica novas publicações a cada 6 horas enquanto estiver rodando.")}<div class="featured"><span class="tag">CASO INICIAL · RTC</span><h3>{h(m.SEED['title'])}</h3><p>Publicada em {day(m.SEED['date'])}. Marcos indicados pelo portal: {h(' · '.join(m.SEED['milestones']))}. Confirme cada fase e o escopo no documento oficial.</p></div><p>{urls}</p>{archive_check}{search}{form("sync","","Atualizar arquivo agora")}{pubs}</section><!--/view-->
<!--view:codigo--><section class="panel" id="codigo">{heading("02","Código · área do dev","Informe a pasta do repositório local. O painel salva o caminho e inspeciona o fonte sem executar ou alterar arquivos.")}{form("scan",root_field,"Inspecionar pasta local")}<p class="muted">Os resultados são indícios para revisão, não uma confirmação de conformidade fiscal. Links simbólicos, pastas de credenciais e arquivos de dados ficam fora.</p>{data['impact']}{hit_html}</section><!--/view-->
<!--view:analista--><section class="panel" id="analista">{heading("03","Painel de Impacto de NT","Compare uma versão arquivada com sua versão anterior e com o código local.")}{compare_hint}
{form("impact",select_nt+box("question","Qual regra você quer conferir?","Como o sistema funciona hoje e o que muda com essa NT?"),"Analisar impacto")}
<p id="impact-progress" role="status"></p>
</section><!--/view-->
<!--view:xml--><section class="panel" id="teste-xml">{heading("03","Teste de XML","Use apenas notas fictícias ou anonimizadas. O XML não é salvo no banco nem enviado para fora.")}
<div class="split"><div><h3>Checagem básica de XML</h3>{form("xml",box("xml","XML anonimizado")+"<label>XSD autônomo (opcional)<textarea name='schema' rows='3' placeholder='Cole um XSD sem dependências para testar a estrutura'></textarea></label>","Testar XML")}<p class="muted">Com XSD autônomo, testa o schema informado. O pacote oficial completo, a assinatura e os cálculos fiscais não são validados neste teste.</p></div>
<div><h3>Comparar dois XSDs</h3><p>Lista mudanças nas declarações dos dois textos, sem resolver includes ou imports.</p>{form("xsd",box("before","XSD anterior")+box("after","XSD novo"),"Comparar estruturas")}</div></div></section><!--/view-->
<!--view:prevalidacao--><section class="panel" id="prevalidacao">{heading("04","Pré-validação fiscal","NF-e e NFC-e individuais antes da transmissão. Use somente XML autorizado, fictício ou anonimizado. Nada é gravado nem transmitido.")}
<p>Schema local: <strong>{'configurado' if preflight_schema else 'não configurado'}</strong> · Tabela CST/cClassTrib: <strong>{'configurada' if preflight_catalog else 'não configurada'}</strong>. Consulte o README para configurar o pacote e a vigência.</p>
{form("prevalidar",box("xml","XML da nota (individual)") + ("<label><input type='checkbox' name='explain' value='1'> Buscar explicação nas referências locais e IA local (sem enviar conteúdo do XML)</label>" if model else ""), "Pré-validar XML")}
<p class="muted">Valida schema configurado, formato, classificação e comparações aritméticas selecionadas. A IA é apenas explicativa; o ERP continua responsável pela transmissão.</p></section><!--/view-->
<!--view:perguntas--><section class="panel" id="perguntas">{heading("03","Referências e perguntas","Pesquise nos trechos oficiais que você guardou para revisão. Para comparar versões, use Impacto de NT.")}
<div class="split"><div><h3>Consultar documentação</h3>{ai_field}{form("ask",box("question","Sua pergunta","Ex.: o que a NT diz sobre o grupo IBS/CBS?"),"Consultar referências")}</div>
<div><h3>Trecho de referência</h3>{form("reference","<label>NT e versão<input name='nt' maxlength='120' required placeholder='2025.002 v1.60'></label><label>Página ou seção<input name='locator' maxlength='120' required></label>"+box("passage","Trecho copiado de fonte oficial"),"Salvar trecho local")}{ref_cad}</div></div></section><!--/view-->
<footer>Meia-Noite | Radar Fiscal · apoio à revisão, sem parecer de conformidade.</footer></main></body></html>"""
        visible_body=re.sub(r"<!--view:([a-z]+)-->(.*?)<!--/view-->",
                            lambda match: match[2] if match[1]==view else "",body,flags=re.S)
        return visible_body.encode("utf-8")
    if repo:
        path=m.normalize_root(repo)
        data.update(repo=str(path),scan=m.scan(path))
        configured["repo"]=str(path)

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(12)
        def log_message(self,*args):
            pass
        def good_host(self):
            return self.headers.get("Host","") in {f"127.0.0.1:{self.server.server_port}",f"localhost:{self.server.server_port}"}
        def out(self, value, mime="text/html; charset=utf-8", status=200, name=None):
            self.send_response(status)
            self.send_header("Content-Type",mime)
            self.send_header("Content-Length",str(len(value)))
            self.send_header("Cache-Control","no-store")
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("Referrer-Policy","same-origin")
            self.send_header("Content-Security-Policy","default-src 'none'; style-src 'self'; script-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
            if name: self.send_header("Content-Disposition",f'attachment; filename="{name}"')
            self.end_headers()
            self.wfile.write(value)
        def do_GET(self):
            if not self.good_host(): return self.out(b"Host invalido",status=403)
            path=urlsplit(self.path).path
            if path in {"/","/publicacoes","/codigo","/analista","/analista/xml","/analista/perguntas","/analista/prevalidacao"}:
                q=parse_qs(urlsplit(self.path).query).get("q",[""])[0][:80]
                return self.out(render(view=path.rsplit("/",1)[-1] or "publicacoes",query=q))
            if mt:=re.fullmatch(r"/nt/([1-9][0-9]{0,9})",path):
                with m.db(db_path) as c:
                    archive.setup(c)
                    rec=c.execute("SELECT digest FROM nt_archive WHERE id=?",(int(mt[1]),)).fetchone()
                f=archive.pdf_path(db_path,rec["digest"]) if rec else None
                if f and f.is_file() and f.stat().st_size<=archive.MAX_PDF:
                    return self.out(f.read_bytes(),"application/pdf")
                return self.out(b"PDF ainda nao arquivado",status=404)
            if path=="/style.css":
                return self.out((Path(__file__).parent/"style.css").read_bytes(),"text/css; charset=utf-8")
            if path=="/impact-progress.js":
                return self.out((Path(__file__).parent/"impact-progress.js").read_bytes(),
                                "text/javascript; charset=utf-8")
            if path=="/relatorio.csv" and data["scan"]:
                buf=io.StringIO()
                w=csv.writer(buf,delimiter=";")
                w.writerow(["critério","arquivo","linha","termo"])
                for rule,found in data["scan"][0].items():
                    for file,line,term in found:
                        # Prevent spreadsheet formula interpretation of filenames.
                        w.writerow([m.RULES[rule]['label'], "'"+file if file[:1] in "=+-@\t\r" else file,line,term])
                return self.out(buf.getvalue().encode("utf-8-sig"),"text/csv; charset=utf-8",name="radar-fiscal.csv")
            return self.out(b"Pagina nao encontrada",status=404)
        def do_POST(self):
            origin=self.headers.get("Origin")
            if not self.good_host() or (origin and origin!="http://"+self.headers["Host"]): return self.out(b"Origem invalida",status=403)
            if self.headers.get_content_type()!="application/x-www-form-urlencoded": return self.out(b"Formato invalido",status=415)
            try: n=int(self.headers.get("Content-Length","0"))
            except ValueError: n=0
            if not 0<n<1_800_000: return self.out(b"Formulario muito grande ou ausente",status=413)
            try: fields=parse_qs(self.rfile.read(n).decode("utf-8"),keep_blank_values=True,max_num_fields=12)
            except (ValueError,UnicodeError): return self.out(b"Formulario invalido",status=400)
            get=lambda k:fields.get(k,[""])[0].strip()
            if not secrets.compare_digest(get("csrf").encode(),token.encode()): return self.out(b"Formulario expirado",status=403)
            route=urlsplit(self.path).path
            msg=""
            extra=""
            try:
                if route=="/sync":
                    if not archive.LOCK.locked():
                        threading.Thread(target=archive.collect,args=(db_path,),daemon=True).start()
                    msg="Atualização solicitada. Recarregue Publicações em instantes para ver os arquivos salvos."
                elif route=="/scan":
                    path=m.normalize_root(get("repo"))
                    result=m.scan(path)
                    data.update(scan=result,repo=str(path),impact="")
                    with m.db(db_path) as c:
                        c.execute("INSERT OR REPLACE INTO radar_settings VALUES('repo',?)",(str(path),))
                    configured["repo"]=str(path)
                    msg="Varredura concluída. Revise os indícios na área Código."
                elif route=="/review":
                    if not data["repo"] or get("rule") not in m.RULES or get("status") not in {"Pendente","Em análise","Revisado"}:
                        raise ValueError("Seleção de revisão inválida.")
                    with m.db(db_path) as c:
                        c.execute("INSERT OR REPLACE INTO reviews VALUES(?,?,?,?)",(data["repo"],get("rule"),get("status"),m.utc()))
                    msg="Status salvo localmente. Revisado não significa conformidade fiscal."
                elif route=="/xml":
                    valid,msg=m.check_xml(get("xml"))
                    if valid and get("schema"):
                        try:
                            passed,lines=repoqa.validate_standalone(get("xml"),get("schema"))
                            msg=("XML aceito pelo XSD fornecido." if passed else
                                 "O XML não passou no XSD fornecido. Confira as linhas: "+", ".join(str(i) for i in lines)+".")
                            msg+=" Resultado estrutural, não confirmação fiscal."
                        except ImportError:
                            msg+=" A validação XSD precisa do lxml neste Python."
                elif route=="/prevalidar":
                    with m.db(db_path) as c:
                        versions = [r[0] for r in c.execute("SELECT DISTINCT version FROM nt_archive WHERE number='2025.002'")]
                    known = [v for v in versions if preflight.version_key(v) is not None]
                    latest = max(known, key=preflight.version_key) if known else None
                    report = preflight.validate(get("xml"), schema_path=preflight_schema, catalog_path=preflight_catalog, latest_nt_version=latest)
                    msg = "Pré-validação local concluída."
                    extra = preflight_html(report)
                    if get("explain") == "1" and model:
                        # Only fixed rule codes and descriptions, not XML, paths, values or document identifiers.
                        selected = [i for i in report["diagnostics"] if i["severity"] in {"erro", "alerta"}][:8]
                        q = "Explique estas verificações e como revisar: " + "; ".join(i["code"] + " " + i["message"] for i in selected)
                        with m.db(db_path) as c:
                            refs = m.retrieve(c, q) if selected else []
                        if refs:
                            extra += "<h3>Referências locais</h3>" + table(
                                ["ID", "NT", "Página / seção", "Trecho"],
                                [(r["id"], r["nt"], r["locator"], r["passage"]) for r in refs])
                            try:
                                answer = m.answer_local(model, q[:600], refs)
                                extra += "<h3>Explicação da IA local (não altera o resultado)</h3><p class='answer'>" + h(answer) + "</p>"
                            except (OSError, ValueError, AttributeError):
                                extra += "<p>IA local indisponível. O resultado determinístico foi preservado.</p>"
                        else:
                            extra += "<p>Sem referências locais pertinentes. Consulte a documentação oficial.</p>"
                elif route=="/impact":
                    data["impact"] = ""
                    q, nt_id = get("question"), get("nt_id")
                    if not 3 <= len(q) <= 600 or not re.fullmatch(r"[1-9][0-9]{0,9}", nt_id):
                        raise ValueError("Selecione uma NT e informe a regra que deseja conferir (até 600 caracteres).")
                    if not model:
                        raise impact.OllamaUnavailable("Ollama local indisponível para a análise. Inicie o Radar com um modelo local configurado.")
                    old, current, old_notes, new_notes = impact.archived_pair(db_path, int(nt_id), q)
                    result = impact.run_pipeline(model, q, old, current, old_notes, new_notes,
                                                 configured["repo"] if is_configured() else None)
                    if not new_notes:
                        msg = "Sem texto legível do PDF atual para análise. Confira o arquivo local e a instalação do pypdf."
                    extra = impact_analyst(result, q, current)
                    data["impact"] = impact_code(result, current)
                elif route=="/xsd":
                    diff=m.compare_xsd(get("before"),get("after"))
                    msg=f"{len(diff)} diferença(s) de declaração nos arquivos fornecidos. Confirme o contexto antes de usar."
                    if diff: extra=table(["Caminho no XSD","Anterior","Novo"],diff[:60])
                elif route=="/reference":
                    nt,locator,passage=get("nt"),get("locator"),get("passage")
                    if not all((nt,locator,passage)) or len(nt)>120 or len(locator)>120 or len(passage)>4500:
                        raise ValueError("Informe a NT, a página/seção e um trecho de até 4.500 caracteres.")
                    with m.db(db_path) as c:
                        c.execute("INSERT INTO references_local(nt,locator,passage,created) VALUES (?,?,?,?)",(nt,locator,passage,m.utc()))
                    msg="Trecho salvo no banco local."
                elif route=="/ask":
                    q=get("question")
                    if not q or len(q)>600: raise ValueError("Digite uma pergunta de até 600 caracteres.")
                    with m.db(db_path) as c: refs=m.retrieve(c,q)
                    if not refs: msg="Nenhum trecho relacionado nesta base. Cadastre a seção oficial antes de responder."
                    else:
                        msg="Trechos localizados. Confira o documento oficial e a aplicação para o cenário."
                        extra=table(["ID","NT","Página / seção","Trecho"],[(r["id"],r["nt"],r["locator"],r["passage"]) for r in refs])
                        if model:
                            try:
                                answer=m.answer_local(model,q,refs)
                                extra="<h3>Sugestão da IA local</h3><p class='answer'>"+h(answer)+"</p>"+extra
                            except (OSError,ValueError,AttributeError):
                                msg="A IA local não respondeu. Veja a evidência recuperada abaixo."
                else:
                    return self.out(b"Pagina nao encontrada",status=404)
            except impact.OllamaUnavailable as exc:
                msg = str(exc)
            except impact.ImpactModelError:
                msg = "A resposta do Ollama não pôde ser verificada pelas evidências. Análise sem conclusão."
            except ValueError as exc:
                msg=str(exc)
            except OSError:
                msg="Não foi possível ler esse caminho local. Verifique a pasta e as permissões."
            views={"/sync":"publicacoes","/scan":"codigo","/review":"codigo","/xml":"xml",
                   "/prevalidar":"prevalidacao","/xsd":"xml","/reference":"perguntas","/ask":"perguntas","/impact":"analista"}
            view=views.get(route,"analista")
            return self.out(render(msg,extra,view=view,nt_id=get("nt_id") if route=="/impact" else ""))
    return HTTPServer(("127.0.0.1",port),Handler)

def main():
    ap=argparse.ArgumentParser(description="Meia-Noite | Radar Fiscal")
    ap.add_argument("--port",type=int,default=8765)
    ap.add_argument("--db",default=str(m.ROOT/"data"/"radar.sqlite"))
    ap.add_argument("--repo",help="Cópia local do projeto para inspeção somente leitura")
    ap.add_argument("--ollama-model",default="",help="Modelo instalado localmente no Ollama")
    ap.add_argument("--preflight-schema", help="XSD de entrada local para pré-validação fiscal")
    ap.add_argument("--preflight-catalog", help="Catálogo JSON local de CST/cClassTrib")
    ap.add_argument("--sync",action="store_true",help="Consultar o arquivo de PDFs e sair (permite agendamento local)")
    ap.add_argument("--no-auto-sync",action="store_true",help="Não consultar automaticamente ao abrir o painel")
    args=ap.parse_args()
    if args.sync:
        result,_=archive.collect(args.db)
        for line in result: print(line)
        raise SystemExit(int(any("Catálogo indisponível" in line for line in result)))
    with make_server(args.db,args.port,args.ollama_model,args.repo,args.preflight_schema,args.preflight_catalog) as server:
        print(f"Meia-Noite em http://127.0.0.1:{server.server_port}",flush=True)
        stop=threading.Event()
        if not args.no_auto_sync:
            threading.Thread(target=archive.watch,args=(args.db,stop),daemon=True).start()
        try: server.serve_forever()
        except KeyboardInterrupt: pass
        finally: stop.set()

if __name__=="__main__": main()
