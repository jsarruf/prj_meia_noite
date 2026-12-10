# Meia-Noite | Radar Fiscal
Painel local para o analista e o desenvolvedor; piloto de **NF-e (55) e NFC-e (65)**.

## Rodar no Windows
1. Extraia o ZIP em uma **pasta separada** do repositório corporativo. O painel básico requer Python 3.10+. O Painel de Impacto usa `pypdf` para ler os PDFs e o teste de XSD usa `lxml`.
2. Execute **iniciar.cmd** na pasta extraída, ou rode no PowerShell:
   ```powershell
   py -3 -m radar.web
   ```
3. Abra **http://127.0.0.1:8765** no navegador. O servidor escuta apenas neste computador. Deixe essa janela do terminal aberta.
4. Na área **Código**, informe a pasta local do repositório e clique em **Inspecionar pasta local**. A pasta fica salva para o comparativo. A Bancada do analista usa essa configuração.

## O que já funciona
- Coleta de catálogos oficiais da [NF-e](https://dfe-portal.svrs.rs.gov.br/NFe/Documentos) e [NFC-e](https://dfe-portal.svrs.rs.gov.br/Nfce/Documentos), com versão/data, histórico SQLite, distinção entre primeira coleta e novidades e preservação da base em caso de falha. A [página da SVRS](https://dfe-portal.svrs.rs.gov.br/NFe/Documentos) é a fonte para os marcos destacados da NT 2025.002 v1.60.
- Leitura de código sem executar ou alterar arquivos. Indícios de ponto de impacto por termos, arquivo e linha; status de revisão e CSV. O CSV guarda até 20 ocorrências por critério; o painel indica o total. Regras demo são editáveis em `radar/core.py` e não decidem conformidade.
- Checagem básica de XML (namespace e modelo) e diferenças entre declarações de dois XSDs. Use apenas XML devidamente anonimizado.
- Base local de evidências: informe a NT, a página/seção e cole um trecho oficial. A busca recupera os trechos por termos, mesmo sem IA. Os trechos ficam no banco local, não no projeto fiscal.

## IA local opcional
Inicie o Ollama com `OLLAMA_NO_CLOUD=1` e `OLLAMA_HOST=127.0.0.1:11434`, usando um modelo já instalado localmente. Rode `iniciar.cmd --ollama-model NOME_DO_MODELO_LOCAL`. O Radar usa apenas o endpoint de loopback, sem proxy e sem redirecionamentos, e passa ao modelo a pergunta e os trechos selecionados. A síntese depende da qualidade desses trechos e pode errar sua interpretação.

### Atalho do piloto no Windows
Com o Ollama portátil do Radar e o modelo instalados, rode `pwsh -NoProfile -ExecutionPolicy Bypass -File .\iniciar-ia.ps1` no terminal da pasta e abra http://127.0.0.1:8770/analista. Feche a instância anterior do painel se a porta 8770 estiver em uso. Use apenas a cópia local do repositório autorizada pela empresa.

## Painel de Impacto de NT

Na **Bancada do analista → Impacto de NT**, escolha uma versão de NF-e ou NFC-e arquivada e pergunte “Como o sistema funciona hoje e o que muda com essa NT?”. Para concentrar a busca em uma regra, inclua o nome do campo XML ou da rejeição. O mesmo modelo local roda as etapas **Fiscal**, **Código** e **Revisão** em sequência.

- **Fiscal** usa a revisão imediatamente anterior conhecida no mesmo catálogo e os PDFs locais. As referências apontam para versão e página do PDF. A extração requer `pypdf` e trabalha com trechos selecionados, sem OCR. Revisão anterior indisponível e vigência ausente ficam explícitas. O piloto confirma datas citadas no formato `DD/MM/AAAA` ou `AAAA-MM-DD`.
- **Código** procura evidências em cadastro, cálculo, montagem do XML, integrações e testes. A busca lê formatos de fonte suportados, respeita limites de arquivos e bytes e identifica varreduras parciais. “Não encontrei evidência” descreve o alcance da busca. Caminhos relativos, linhas e testes recomendados da última análise ficam na tela **Código** até a próxima análise, troca de pasta ou reinício.
- **Revisão** cruza as citações e apresenta **aderente**, **divergente** ou **inconclusivo** para o cenário analisado. Se o Ollama estiver indisponível ou a resposta estruturada for inválida, o painel exibe o problema sem classificar. O Radar não executa o repositório analisado nem grava trechos de código ou XML em logs. Teste de XML/XSD roda separadamente na Bancada. A regressão depende dos testes determinísticos do projeto.

### Executar o cenário sintético no Windows

Use o mesmo Python para preparar e rodar o piloto. Se o interpretador do Radar estiver fora do launcher `py`, substitua `py -3` por `& "C:\caminho\python.exe"`. Se precisar preparar as dependências, instale `pypdf` e `lxml` nesse Python com `py -3 -m pip install pypdf lxml`. O Radar também procura `pypdf` na pasta local `.radar-deps`.

Com o Ollama local ativo, rode no PowerShell:

```powershell
py -3 -B -m examples.impact_demo
py -3 -B -m radar.web --db data/impacto-demo/radar.sqlite --repo examples/impacto/repositorio --port 8771 --no-auto-sync --ollama-model qwen3:4b-instruct
```

1. Abra **http://127.0.0.1:8771/analista**, selecione **NT FICTÍCIA 2099.001 v1.10** e faça a pergunta acima. Substitua o nome do modelo no comando se estiver usando outro modelo local.
2. Confira **Hoje no sistema**, **O que a NT exige** e **Como validar no XML**. A nota fictícia passa a exigir `vTaxaDemo` no modelo 65 em homologação a partir de 01/02/2099. Em **Código**, confira o arquivo `documentos/montagem_xml.py`, as linhas e os cenários recomendados.
3. Em **Bancada do analista → Teste de XML**, cole `examples/impacto/valido.xml` e o XSD autônomo `examples/impacto/nfce-demo.xsd`. Repita com `examples/impacto/sem-taxa.xml`. Com `lxml` instalado, o primeiro deve passar e o segundo deve falhar. As amostras e o schema são fictícios.

O banco e os PDFs sintéticos ficam em `data/impacto-demo/`. O comando acima desliga a coleta automática nessa execução. Para rodar a suíte e, com o Ollama ativo, incluir o teste ponta a ponta:

```powershell
py -3 -B -m unittest discover -s tests -v
$env:RADAR_TEST_OLLAMA_MODEL = 'qwen3:4b-instruct'
py -3 -B -m unittest discover -s tests -v
Remove-Item Env:RADAR_TEST_OLLAMA_MODEL
```

## Limites e próximos passos
- A comparação não valida schema completo, assinatura, protocolo, tributos ou serialização. O nome reconhecido em código é só indício. Para produção: importar PDF/schema com hash, versionar regras com artigo/NT, ambiente/modelo/UF/vigência, validar XML com XSD completo e testar amostras positivas/negativas com aprovação humana.
- Fase 2: integração Git somente leitura com revisão de permissões, associar achados a commit, e ampliar para outros documentos. Nenhum Git, credencial ou dado corporativo é usado nesta versão.
- Guarde a pasta e o banco onde a política da empresa autorize. Não exponha o servidor na rede nem inclua segredos, certificados ou XML de clientes. Use um usuário de leitura no repositório, quando possível.
- Testes locais: `py -3 -m unittest discover -s tests -v`.

## Arquivo automático de NTs
- Ao iniciar o painel, as páginas **Publicações**, **Código** e **Bancada do analista** ficam separadas. Em Publicações, procure a NT e clique em **Abrir PDF**.
- O programa consulta os catálogos públicos da SVRS, baixa em pequenos lotes e grava os PDFs em `data/notas-tecnicas/`, com índice local no SQLite. PDFs idênticos compartilham o mesmo arquivo físico. O histórico não é excluído se uma nota sair do catálogo. A fila inicial continua a cada 90 segundos; depois, a checagem é de 6 em 6 horas enquanto o painel estiver rodando. Não há atualização se o painel e qualquer agendamento manual estiverem fechados.
- Use `python -m radar.web --sync` para um lote avulso ou agendamento local. Use `--no-auto-sync` para desligar a rotina durante uma sessão. A atualização consulta somente a SVRS, sem enviar o código. A extração de trechos pelo Painel de Impacto acontece sob demanda. O acervo não detecta alterações que reutilizem o mesmo nome ou endereço.
