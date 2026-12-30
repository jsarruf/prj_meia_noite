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

## Pré-validação fiscal de XML (NF-e 55 / NFC-e 65)

Nova etapa independente de **Impacto de NT** e do antigo **Teste de XML**.
Recebe uma `NFe` individual antes do envio, sem transmitir, assinar, gravar ou alterar a nota.
O motor Python não depende de IA: devolve diagnósticos com código, severidade,
localização no XML, motivo, sugestão de revisão e referência. A IA local opcional
consulta os trechos cadastrados na Bancada e explica os achados, sem receber
a nota, valores ou identificadores; não modifica o resultado.

### Configuração local e execução

1. Instale `lxml` no Python do Radar. Baixe o pacote XSD aplicável diretamente
   do [portal oficial SVRS](https://dfe-portal.svrs.rs.gov.br/NFe/Documentos).
   Na verificação de 29/12/2026, o pacote listado foi **010i v1.02**,
   publicado em 07/12/2026. Confira versão, ambiente, finalidade e cronograma
   antes de usar. Extraia o ZIP em pasta local autorizada, mantendo os XSDs
   dependentes juntos. Para a nota individual pronta para transmissão,
   indique `nfe_v4.00.xsd`; não selecione o XSD de lote ou de protocolo.
   O validador resolve os includes/imports locais somente dentro dessa pasta,
   sem acesso a rede. A assinatura pode ser exigida pelo schema, mas sua
   validade criptográfica não é verificada.
2. Prepare localmente um snapshot JSON da
   [Tabela de Classificação Tributária oficial](https://dfe-portal.svrs.rs.gov.br/CFF/ClassificacaoTributaria).
   Mantenha códigos como strings (zeros à esquerda), versão e intervalo de
   vigência confirmado pelo analista fiscal. `models` deve conter os modelos
   elegíveis conforme indNFe/indNFCe. Use tabela completa, revisada, não a demo.
   O exemplo abaixo é **inteiramente fictício**, inclusive código e vigência,
   e só ilustra a forma de entrada:

   ```json
   {
     "version": "FICTICIO-2099",
     "source": "https://dfe-portal.svrs.rs.gov.br/CFF/ClassificacaoTributaria",
     "valid_from": "2099-01-01",
     "valid_to": "2099-12-31",
     "entries": [{"cst": "000", "cClassTrib": "000999", "models": ["55", "65"]}]
   }
   ```

   O sistema não baixa nem assume vigência da classificação automaticamente.
3. Inicie o painel (ajuste os caminhos locais):

   ```powershell
   py -3 -m radar.web --preflight-schema "C:\fiscal\schemas\nfe_v4.00.xsd" --preflight-catalog "C:\fiscal\catalogo.json"
   ```

   Abra **http://127.0.0.1:8765/analista/prevalidacao** ou Bancada do analista →
   Pré-validação fiscal. Cole uma nota anonimizada e clique em pré-validar.
   A configuração anterior e as análises de impacto permanecem intactas.
   Use também `--ollama-model NOME_LOCAL` para a explicação opcional.

### Integração com o emissor

O ERP pode chamar o motor diretamente em Python ou usar um subprocesso local,
antes da transmissão; não é necessário fazer chamadas à IA:

```python
from radar.preflight import validate

resultado = validate(xml_gerado, schema_path="schemas/nfe_v4.00.xsd",
                     catalog_path="catalogo.json", latest_nt_version="1.62")
# Decisão de integração sob política do emissor: revisar erros/alertas/pendências.
# Mesmo o estado aprovado_no_escopo NÃO autoriza a emissão por si só.
```

```powershell
py -3 -m radar.preflight "nota.xml" --schema "schemas/nfe_v4.00.xsd" --catalog "catalogo.json"
```

Aceita também `-` como arquivo (stdin binário), produz JSON em stdout e código
0 (`aprovado_no_escopo`), 1 (`reprovado`, erro estrutural), 2 (`revisar`, alerta)
ou 3 (`inconclusivo`, falta de evidência/configuração). O resultado informa
as categorias verificadas, a revisão das regras, o nome do XSD, a versão do
catálogo e o estado de cada regra implementada (executada, revisar, não
avaliada, modelo não aplicável, vigência não atingida ou revisão pendente).
O painel compara a versão implementada à versão mais nova da NT 2025.002
identificada no acervo. Se houver uma posterior, não executa as regras da
revisão antiga como se fossem atuais. Em integração CLI/Python, passe
`--latest-nt-version` / `latest_nt_version` com a versão conhecida pelo ERP.
Documentos anteriores a 23/12/2026 não recebem automaticamente a revisão v1.62;
o piloto marca revisão histórica pendente. Versões futuras precisam de análise,
implementação e testes, não de regras geradas automaticamente pelo modelo. Em nenhum caso a rotina transmite ou retorna autorização SEFAZ.

### Escopo inicial

- Parser XML protegido contra DTD/entidades, limite de 250 KB, namespace,
  modelo, ambiente, data e presença de grupos essenciais; schema completo
  quando configurado, com indicação da linha inválida.
- Aplicabilidade por modelo, ambiente, data de emissão e revisão da NT.
  UB12-10, restrita a notas normais CRT 3 sem cProdANP, em homologação
  (a partir de 01/07/2026 conforme a NT; esta implementação só cobre a revisão
  v1.62 em diante). Em produção a NT v1.62 indica implantação futura dessa RV;
  a falta do grupo suscita revisão da obrigação fiscal, não uma rejeição
  automática. Casos com exceções exigem conferência.
  UB16b-10/UB16c-10: redução de base não superior à base declarada, apenas
  modelo 55, desde 22/02/2027 em homologação e 22/03/2027 em produção
  conforme cronograma; não antecipa essas RVs.
- CST/cClassTrib: formato e conferência do par e modelo permitido no catálogo
  revisado, com vigência na data da nota (UB14-10, UB14-20, UB14-25).
- Comparações de produto comercial/tributável para nota normal, MOC 7.0
  Anexo I (I11-10 / I11-20, facultativas); base/aliquota informadas, redução,
  diferimento e devolução para os valores de IBS UF, município e CBS
  (UB35-10/UB54-10/UB67-10); soma IBS por item sem grupo de crédito presumido
  (UB54a-10); presença de totais (W34-10/W34-20) e soma dos valores declarados
  dos itens (W41-10/W46-10/W47-10/W56-10).
- Referência conferida: [NT 2025.002-RTC v1.62, 23/12/2026](https://dfe-portal.svrs.rs.gov.br/NFE/DownloadArquivoEstatico/?sistema=NFE&tipoArquivo=3&nomeArquivo=NT_2025.002_v1.62_RTC_NF-e_IBS_CBS_IS_261223_1900.pdf),
  páginas 50, 51, 53, 55, 58, 64 e 89 (regras pelos identificadores acima).
  A W35-10 foi removida nessa revisão e não é aplicada. Comparações numéricas
  são alertas conservadores, com tolerância de um centavo; não são retornos
  reais de rejeição. Não determina automaticamente a alíquota ou o
  enquadramento correto, nem cobre todas as regras por UF, ambiente, versão,
  regime, datas de ativação, benefícios, exceções e demais grupos.
- O piloto não valida assinatura digital, consulta contribuinte, nem garante
  aceitação. Não use sozinho como bloqueio definitivo em produção; teste em
  homologação e aprove o catálogo, o pacote XSD e as regras com o fiscal.
  A ausência de IBSCBS não é automaticamente rejeitada fora do cenário
  explícito da UB12-10; classificação sem evidência permanece pendente.

### Teste local sem dados reais

```powershell
py -3 -m radar.preflight examples/prevalidacao/nota-demo.xml --schema examples/prevalidacao/schema-demo.xsd --catalog examples/prevalidacao/catalogo-demo.json
py -3 -m radar.web --no-auto-sync --preflight-schema examples/prevalidacao/schema-demo.xsd --preflight-catalog examples/prevalidacao/catalogo-demo.json
py -3 -m unittest discover -s tests -v
```

O XSD e o catálogo de exemplo são **fictícios**, não substituem os oficiais.
O XML demo passa apenas no schema sintético; não pode ser transmitido.
Alterar `vProd`, `vCBS` ou `cClassTrib` permite testar os alertas. O pacote
oficial foi compilado localmente com os includes; a suíte testa schemas
sintéticos com dependências, XML malformado, vigência, erros, cálculos,
privacidade, fluxo HTTP e integração CLI. Nenhum XML real é incluído no Git.
