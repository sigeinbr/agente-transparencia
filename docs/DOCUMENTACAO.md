# Avaliador de Transparência PNTP — documentação técnica

17/12/2026 · Leonardo Teixeira Fonseca

> Versão editável: [documento no Claude](https://claude.ai/artifact/AeShAk8q7DbR7Pbg7ULoE5). Ao alterar lá, exportar de novo para este arquivo.

## Visão geral

O Avaliador de Transparência é um programa local em Python que navega no portal da transparência de um município (Prefeitura ou Câmara), avalia os critérios da Matriz PNTP 2026 da ATRICON e compara o resultado com a avaliação oficial do PNTP. Ele gera um relatório técnico, uma versão para o cliente e uma planilha quando roda em lote.

| Item | Valor |
| --- | --- |
| Repositório oficial | [github.com/sigeinbr/agente-transparencia](https://github.com/sigeinbr/agente-transparencia) (branch `main`, público) |
| Pasta de trabalho no computador | `C:\GitHub\sigeinbr\agente-transparencia` |
| Linguagem | Python 3.12, com Playwright (navegador) e pypdf (leitura de PDF) |
| Navegador usado pelo robô | Microsoft Edge, depois Google Chrome, depois Chromium (o primeiro que existir) |
| Endereço da tela | `http://127.0.0.1:8765` (só no próprio computador) |
| Ciclo oficial comparado | PNTP 2026 |

**Instalar e abrir**

1. Na pasta do repositório, dar dois cliques em `1-instalar.bat`. Ele instala o Python 3.12 (via winget) se faltar, cria o ambiente `.venv` e instala Playwright e pypdf. Roda uma vez por pasta, porque `.venv` não vai para o Git.
2. Dar dois cliques em `2-iniciar.bat`. Abre a janela preta (o servidor) e o navegador na tela do sistema. A janela preta precisa ficar aberta.
3. Para atualizar: no GitHub Desktop, **Fetch origin** e **Pull origin**; depois fechar a janela preta e abrir o `2-iniciar.bat` de novo.

Mudanças em `avaliacao.py`, `robo.py`, `aprendizado.py` e `evidencias.py` valem na próxima avaliação sem reiniciar. Mudanças em `app.py` só valem depois de reiniciar o programa.

## Arquitetura: arquivos e pastas

O sistema tem quatro partes: a tela e o servidor (`app.py`, `index.html`), o robô que navega (`robo.py`), o motor que avalia e gera relatórios (`avaliacao.py`, `oficial.py`, `evidencias.py`) e o aprendizado (`aprendizado.py` + pasta `aprendizado`).

![Cada avaliação alimenta o aprendizado, que volta ao robô e às regras](arquitetura.png)

O robô coleta o portal, o motor avalia com as regras e a base oficial e gera os relatórios; cada avaliação e cada correção da equipe alimentam o aprendizado, que devolve a memória ao robô e propostas de regra para aprovação.

| Arquivo | O que faz | Quando mexer |
| --- | --- | --- |
| `app/app.py` | Servidor local na porta 8765. Recebe os pedidos da tela, roda uma avaliação por vez numa fila, guarda o andamento e serve os relatórios. Rotas: `/api/avaliar`, `/api/lote`, `/api/reconferir`, `/api/atual`, `/api/status`, `/api/relatorios`, `/api/municipios`, `/api/aprendizado`, `/api/feedback` | Nova tela ou nova função na interface |
| `app/index.html` | A tela: formulário, fila, andamento ao vivo, relatórios anteriores e a seção Aprendizado | Mudanças visuais |
| `app/robo.py` | Abre o site e o portal no navegador, clica nos menus (inclusive o menu do Portal Betha), segue o mapa do site, abre abas, lê PDFs e as colunas das tabelas. Devolve a **coleta**: a lista de páginas visitadas com título, texto, datas, anos, número de registros e cliques desde a página inicial | O robô não acha ou não lê alguma coisa |
| `app/avaliacao.py` | O motor: para cada critério, escolhe a melhor página da coleta, confere os itens, calcula o índice pela fórmula do PNTP, compara com o oficial e escreve os relatórios HTML | Regras de avaliação, fórmula, relatório |
| `app/oficial.py` | Lê os dados oficiais do PNTP (pasta `app/dados`) e acha o órgão pelo nome | Novo ciclo do PNTP |
| `app/evidencias.py` | Compara o link que o PNTP registrou com a página que o robô escolheu e explica o motivo de cada diferença | — |
| `app/aprendizado.py` | Memória por órgão, correções da equipe, propostas de regras e resíduos da calibração | Ajustar limites do aprendizado |
| `app/criterios.json` | A base de conhecimento dos critérios: para cada um, texto, classe, itens avaliados, palavras que identificam a página, palavras a excluir, conteúdo exigido e prazos. Também guarda os pesos das dimensões e as taxas oficiais de aprovação | Ensinar o robô a reconhecer (ou a recusar) uma página |
| `app/divergencia.json` | Resultado da calibração: erros por critério e a faixa padrão da nota provável | Depois de uma nova calibração |
| `app/dados/` | Dados oficiais do PNTP convertidos (ver seção Fontes de dados oficiais) e lista de municípios | Novo ciclo ou nova versão da base da ATRICON |
| `aprendizado/` | `eventos/AAAA-MM/`: um arquivo novo por avaliação, correção ou decisão sobre regra, nunca alterado depois. `memoria.json`, `observacoes.json` e `residuos.json`: base inicial, só lida. O estado de hoje é a base mais todos os eventos, em ordem de data | Não editar à mão; aprovar regras pela tela |
| `relatorios/` | Relatórios gerados (`.html` técnico, `_cliente.html`, `.json` com a coleta, `.csv` do lote). Fica fora do Git (`.gitignore`) porque tem dados de clientes | Nunca enviar ao Git |
| `testes/` | Testes automáticos (`unittest`, sem navegador nem internet): funções de texto, itens D/A/S/G/F, escolha de página, nível, fluxo completo com portal fictício, fila e nomes de relatório. Rodar com `5-testes.bat` | Ao mudar regra ou fórmula: ajustar ou acrescentar o teste do caso |
| `requirements.txt` | Versões fixas de Playwright, pypdf e openpyxl, usadas pelo `1-instalar.bat` | Para atualizar um componente: mudar a versão, rodar `1-instalar.bat` e `5-testes.bat` |
| `1-instalar.bat`, `2-iniciar.bat` | Instalação e início no Windows. O 3-atualizar-dados-pntp.bat atualiza a base oficial do PNTP (script em ferramentas/atualizar\_dados\_pntp.py) | — |

## Como uma avaliação funciona

Uma avaliação leva de 5 a 25 minutos e passa por seis etapas, sempre nesta ordem.

1. **Achar o site.** A partir de cidade, UF e poder (Prefeitura, Câmara ou RPPS), o robô testa os endereços padrão (`.gov.br`, `.leg.br`) e o site que o próprio órgão cadastrou no PNTP (quando o cadastro aponta uma página interna ou um subdomínio de serviço, como uma busca de legislação, tenta antes a página inicial do domínio principal). Avisa quando o site bloqueia robôs (página inicial com menos de 10 links).
2. **Varrer o portal (robô).** Abre até 220 páginas, no máximo 4 cliques de profundidade a partir da página inicial e 25 minutos ao todo. Segue o mapa do site primeiro, clica nos menus do Portal Betha (até 220 consultas), abre abas, lê até 25 PDFs, as colunas das tabelas e o conteúdo da maior tabela de cada página (até 50 linhas: anos citados e preenchimento de cada coluna). Lê também os menus que guardam o endereço fora do link (`href="javascript:void(0)"` com o endereço em `data-x`, em base64, ou em `data-href`/`data-url`/`data-link`). Se a página inicial ainda não mostra nenhum link de transparência, espera e lê de novo. Se a aba do navegador travar (sites pesados), abre uma aba nova e continua. O portal da transparência do estado ou da União (ex.: `transparencia.mg.gov.br`) nunca é tomado como portal do órgão. Se o site leva à página genérica da Betha, sem o código do órgão, o robô usa o portal Betha que o órgão cadastrou no PNTP (o código identifica o órgão; o retorno do login, `#access_token=...`, não). Conta os recursos de acessibilidade (contraste, tamanho da fonte) também quando vêm de um widget pronto (UserWay, EqualWeb, acessiBe e similares). Não usa a caixa de busca do site. Só aceita páginas da mesma raiz do portal informado, mais serviços do próprio órgão (e-SIC, ouvidoria) com o nome da cidade no endereço. Depois abre os links que o PNTP registrou e os endereços guardados na memória do órgão.
3. **Escolher a página de cada critério.** Para cada um dos critérios da Matriz (`criterios.json`), separa as páginas candidatas pelas palavras do critério, descarta as que têm palavras de exclusão e escolhe a melhor nesta ordem de prioridade: (1) tem a informação hoje; (2) é sobre o critério pelo nome do link ou título (ou foi indicada pela equipe ou pela memória); (3) mais itens confirmados; (4) maior nota; (5) não é página genérica; (6) mais específica; (7) mais perto da página inicial.
4. **Conferir os itens.** D = disponibilidade; A = atualidade (30 dias por padrão; tabelas 365 dias; documentos anuais até 400 dias); S = série histórica (3 anos); G = gravação em formato editável (CSV, XLS, ODS, JSON...; sem formato editável o item fica “?”, porque o PNTP aceitou PDF em 23 de 38 casos da calibração); F = filtro de pesquisa. Consulta com 0 registros e sem declaração de inexistência = D falso. Item que o robô não consegue confirmar (“?”) vale a taxa de aprovação daquele item no PNTP no mesmo estado e poder (e no mesmo critério, quando há 30 ou mais casos); sem amostra, a média nacional. Itens listados em \`itens\_presumidos\` no critério (hoje: filtro e série do 12.7) ficam “?” em vez de “não”. Páginas fora das consultas estruturadas da Betha recebem um fator de confiança (0,92 quando o título diz exatamente o que é).
5. **Calcular o índice (fórmula oficial).** Pesos dos itens: D 30%, A 30%, S 20%, G 10%, F 10%; sem D o critério vale zero. Pesos das classes: Essencial 2, Obrigatória 1,5, Recomendada 1. Cada dimensão tem o seu peso (`pesos_dimensao`). Níveis: Diamante ≥ 95, Ouro ≥ 85, Prata ≥ 75 (os três exigem 100% dos essenciais); Elevado ≥ 75, Intermediário ≥ 50, Básico ≥ 30, Inicial acima de 0. Também mede a **regra dos 3 cliques**, contando desde a página inicial do site, inclusive o clique para entrar no portal.
6. **Gerar os relatórios.** Relatório técnico (`.html`), relatório do cliente (`_cliente.html`), coleta completa (`.json`), todos com data e hora no nome (ex.: `2026-12-18-1430_pinheiral-rj_executivo.html`) e, em lote, planilha `.csv`. O do cliente traz a nota prevista (com nível e faixa), o potencial do portal (nota técnica) e o último resultado oficial, a situação por área e o que fazer em três partes: publicar o que falta, reforçar o conteúdo do que o Tribunal recusou ou costuma recusar, e declarar no questionário o que já está publicado. O PDF do cliente é gerado na hora pelo link “PDF do cliente” da tela (`app/pdf.py`, com o mesmo navegador do robô) e fica em `relatorios/` ao lado do HTML. O técnico traz: notas, comparação com o PNTP, plano de melhoria ordenado pelo ganho em pontos, modelos de declaração de inexistência, tabela de critérios com evidência e cliques, comparação de evidências e os botões de correção da equipe. Por fim, chama o aprendizado.

**Reconferir:** o botão “Conferir de novo só as pendências” reabre só as páginas dos critérios pendentes (2 a 5 minutos) e compara com a avaliação anterior.

## Fontes de dados oficiais

Tudo o que o sistema compara vem da base de dados aberta do PNTP, publicada pela ATRICON, mais a Matriz e a Cartilha do ciclo 2026. Os arquivos são convertidos uma vez e ficam em `app/dados`, então o programa não consulta a internet para isso.

| Fonte | Endereço | O que traz |
| --- | --- | --- |
| [Página de dados abertos do PNTP](https://pntp.atricon.org.br/dados-abertos/) | https://pntp.atricon.org.br/dados-abertos/ | Um pacote ZIP por ciclo (2022 a 2026) |
| [Base de dados · ciclo 2026](https://cdn.atricon.org.br/2026/11/dados_pntp_2026.zip) | https://cdn.atricon.org.br/2026/11/dados\_pntp\_2026.zip | `avaliacoes_pntp_2026.xlsx` (uma linha por órgão) e a pasta `respostas/` com uma planilha por estado (`respostas_RJ_2026.xlsx` etc.) |
| Matriz de Critérios 2026 (Final) | arquivo `Matriz de Critérios 2026 (Final).xlsx`, enviado pelo usuário | Pergunta oficial completa, classe e itens de cada critério |
| [Cartilha PNTP 2026 (TCE-SP)](https://tce.sp.gov.br/publicacoes/cartilha-pntp-ciclo-2026-orientacoes-para-cidadaos-gestores-publicos-e-tribunais-contas) | versão de 27/03/2026 | Orientações de cada critério, usadas para escrever as regras |

**Como cada arquivo do sistema é gerado**

| Arquivo em `app/dados` | Origem | Colunas usadas |
| --- | --- | --- |
| `avaliacoes_2026.json.gz` | `avaliacoes_pntp_2026.xlsx` | índice, nível, essenciais, site, nome, UF, poder, esfera e o índice de cada etapa (autoavaliação, validação do Tribunal, revisão da ATRICON) |
| `respostas_2026.json.gz` | `respostas/respostas_UF_2026.xlsx` | `entidade_id`, `criterio_texto`, `item_avaliacao`, `resposta_final` (item atendido) e `links_final` (link da evidência) |
| `etapas_2026.json.gz` | as mesmas planilhas de respostas | `resposta_avaliacao` (o que o órgão declarou), `resposta_validacao` (o que o Tribunal validou), `resposta_revisao` (garantia da qualidade da ATRICON) e `resposta_final`, num código de 4 letras por critério (ex.: TFNF = órgão sim, Tribunal não, sem revisão, final não); e a taxa de aceite de cada Tribunal por UF, poder e critério |
| `datas_2026.json.gz` | as mesmas planilhas de respostas | `created_at` (primeira e última resposta do órgão) |
| `perguntas_2026.json` | Matriz de Critérios 2026 | pergunta oficial de cada critério (usada no ícone ?) |
| `municipios.json` | lista de municípios brasileiros | nomes e UF para o campo da tela |

**Como atualizar:** baixar o ZIP do ciclo e rodar `3-atualizar-dados-pntp.bat` (arrastar o ZIP para a janela). O script `ferramentas/atualizar_dados_pntp.py` gera todos os arquivos acima para o ciclo atual. Para ciclos anteriores (2023 a 2025), gera `avaliacoes_<ano>.json.gz` e `etapas_<ano>.json.gz`, usados no histórico do órgão. Ele também corrige os acentos trocados da planilha de avaliações.

O órgão é achado pelo nome: “Prefeitura Municipal de \<cidade>” ou “Câmara Municipal de \<cidade>”, na UF e esfera municipal. RPPS não tem avaliação própria no PNTP.

**Quem escreveu o link da evidência:** a coluna `links_final` costuma repetir o link que o próprio órgão informou na autoavaliação (`links_avaliacao`). O Tribunal só preenche `links_validacao` quando muda alguma coisa. Por isso, o “link do PNTP” é, na maioria das vezes, o link indicado pelo órgão.

**Versão atual:** as planilhas convertidas são de 19/11/2026. O pacote republicado em 30/11/2026 foi baixado e conferido em 18/12/2026: as notas e as respostas dos 10.879 órgãos são idênticas, por isso a base não foi trocada.

## Comparação com o PNTP

O relatório mostra três notas e explica a diferença entre elas pelas etapas do PNTP. No PNTP, o próprio órgão responde o questionário e o Tribunal de Contas valida as respostas; o robô olha o portal como está publicado hoje.

| Nota | Como é calculada |
| --- | --- |
| **Nota técnica** | Fórmula oficial do PNTP aplicada ao que o robô encontrou no portal |
| **Nota provável no PNTP** | Nota técnica menos metade da taxa de recusa do Tribunal da UF em cada critério encontrado, ajustada pelo tipo de página da evidência (consulta da Betha, página da Betha, página do site, documento, página inicial) (`RIGOR_TRIBUNAL = 0.5` em `avaliacao.py`). A faixa em volta vem das diferenças medidas nos órgãos já avaliados (percentis 10 e 90) |
| **Nota prevista no PNTP** | 40% da nota provável + 40% do histórico do órgão no último ciclo oficial, critério a critério (chance de cada critério contar, conforme o robô achou ou não e o que aconteceu com ele no ciclo anterior: `TRANSICOES` em `avaliacao.py`) + 20% da nota oficial desse ciclo. A faixa é a da nota provável, deslocada. Sem histórico oficial, fica a nota provável. Calibração de 19/12/2026, 62 órgãos, prevendo 2026 só com dados de 2025: erro médio de 10,6 para 9,1 pontos. As ferramentas de calibração usam o ciclo anterior ao comparado (`PREVER_COM_CICLO`), para não usar o resultado que se quer prever |
| **Nota oficial** | Índice publicado pela ATRICON (`avaliacoes_2026.json.gz`), com a data em que o órgão respondeu |

**Seção “Por que a nota oficial é diferente”.** Para cada critério em que robô e PNTP discordam sobre a disponibilidade, o sistema consulta `etapas_2026.json.gz` e classifica a diferença, em pontos do índice:

- **O órgão não declarou:** o robô achou, mas o órgão respondeu “não” (ou não respondeu). São pontos fáceis de recuperar no próximo ciclo e aparecem também no relatório do cliente.
- **O Tribunal recusou:** o órgão declarou, mas o Tribunal não aceitou. Mostra a taxa de aceite daquele critério na UF. Em geral falta algum dado que a pergunta exige, a consulta está vazia ou desatualizada.
- **O robô não achou:** o PNTP aceitou e o robô não encontrou. A equipe pode ensinar o link pelo botão 🔗.
- **Itens:** diferenças em atualidade, série, gravação e filtro quando os dois acham a informação.

Também mostra a “nota oficial se o órgão tivesse declarado tudo o que publica”, que mede o erro real do robô.

A mesma seção mostra a **nota em cada etapa do PNTP** (autoavaliação → validação do Tribunal → garantia da qualidade da ATRICON), os critérios em que a garantia da qualidade mudou a validação e, quando as bases de 2023 a 2025 foram convertidas, o **histórico do órgão**: índice e nível por ciclo, quantos critérios ele não declarou e quantos teve recusados, e quais critérios publicados ele deixou de declarar de novo.

**Seção “Evidências: PNTP × robô”.** Compara, critério a critério, o link do PNTP com a página do robô: mesma página, mesma seção, o robô abriu a do PNTP mas escolheu outra, ou não chegou a ela. Quando escolheu outra, avalia a página do PNTP sozinha e diz o motivo: as duas servem; a do robô confirma mais itens; a do PNTP hoje não tem a informação; ou o robô não reconhece a página. Marca ainda link do PNTP fora do ar, link de outro site e evidência genérica.

**Na tabela de critérios:** cada linha mostra os itens que o robô confirmou ao lado dos itens oficiais; as linhas em amarelo divergem. O ícone ? mostra a pergunta oficial, a classe, os itens e se a declaração de inexistência vale. Quando o robô consegue ler as colunas da tabela, avisa os campos exigidos que faltam (lista em `CAMPOS_EXIGIDOS`). Quando lê as linhas, avisa também campo exigido vazio em mais da metade das linhas e tabela sem registros do exercício atual nem do anterior. Esses avisos ainda não mudam a nota.

## Aprendizado e base de conhecimento

O sistema aprende de quatro formas a cada avaliação, e nenhuma regra nova vale sem aprovação de uma pessoa. A base de conhecimento tem duas camadas: as regras fixas em `app/criterios.json` (editadas por quem faz manutenção) e o que o sistema aprende sozinho na pasta `aprendizado/`.

| Forma de aprender | De onde vem | O que guarda | Arquivo | Como entra na avaliação |
| --- | --- | --- | --- | --- |
| **1. Memória por órgão** | Cada avaliação e cada link informado pela equipe | Onde estava cada informação daquele órgão (endereço, nome da página, fonte “robô” ou “equipe”) | `memoria.json` | Na próxima avaliação do mesmo órgão, o robô abre esses endereços primeiro. Endereço da equipe tem prioridade máxima na escolha; endereço que saiu do ar aparece no andamento |
| **2. Comparação com o PNTP** | Resultado oficial de cada órgão avaliado | Nomes de página que o PNTP aceitou e nomes que o robô aceitou e o PNTP recusou, por critério e por órgão | `observacoes.json` | Vira **proposta de regra** quando se repete (abaixo) |
| **3. Correção da equipe** | Botões ✔ (acertou), ✘ (errou) e 🔗 (link certo) em cada critério do relatório técnico | Histórico de correções; atualiza memória e observações | `correcoes.json` | Link informado vira memória do órgão; página marcada como errada deixa de ser usada naquele órgão; a correção conta em dobro nas propostas |
| **4. Calibração contínua** | Diferença entre a nota oficial e a nota provável de cada órgão | Uma diferença por órgão | `residuos.json` | Com 10 ou mais órgãos, a faixa provável passa a ser calculada desses valores (percentis 10, 50 e 90). O centro da faixa vem dos órgãos com nota técnica parecida (abaixo de 75, de 75 a 85, acima de 85), quando há pelo menos 8 deles; a largura vem de todos. O próprio órgão não entra na conta. Cada diferença guarda a nota técnica do órgão |

**Como uma proposta de regra nasce (`aprendizado.py`, função `propostas`)**

- O mesmo nome de página precisa aparecer em pelo menos **4 órgãos** (`MIN_ORGAOS`) e concordar em pelo menos **80%** das vezes (`MIN_CONCORDANCIA`).
- Proposta **“procurar”**: o nome foi aceito e ainda não está nas palavras do critério.
- Proposta **“ignorar”**: o nome já é reconhecido pelo critério, mas foi recusado na maioria das vezes.
- Nomes genéricos (“Página inicial”, “Consultar”, “Documentos”...) e rótulos criados pelo próprio robô nunca viram proposta.

**Aprovação (tela inicial, seção Aprendizado).** Cada proposta mostra o critério, o nome da página, quantas vezes foi aceito e recusado, quantas correções da equipe e quais órgãos. **Aprovar** grava em `regras.json` e a regra vale na próxima avaliação; **Ignorar** esconde a proposta; **Desfazer** tira uma regra aprovada. As regras aprovadas são somadas às de `criterios.json` ao carregar os critérios, sem alterar esse arquivo.

**O que o aprendizado não faz:** ele ensina onde está a informação e que nome de página conta. Não aprende sozinho o rigor de cada Tribunal sobre o conteúdo da página. Isso entra pela nota provável (taxa de aceite por UF) e por regras de conteúdo escritas em `criterios.json` e `CAMPOS_EXIGIDOS`.

**Como fica guardado:** cada avaliação, correção ou decisão sobre regra vira um arquivo novo em `aprendizado/eventos/AAAA-MM/`, com data, hora e um código aleatório no nome. Nenhum arquivo é alterado depois de criado. Os arquivos `memoria.json`, `observacoes.json` e `residuos.json` são a base inicial (aprendizado até 18/12/2026) e só são lidos. Memória, observações, correções, resíduos e regras são recalculados juntando a base com os eventos em ordem de data: quando duas pessoas corrigem o mesmo ponto, vale a correção mais recente, igual em todos os computadores. Os nomes na coluna Arquivo da tabela acima são as partes desse estado.

**Compartilhar com a equipe:** a pasta `aprendizado/` vai para o Git. Como só surgem arquivos novos, duas ou mais pessoas podem aprender ao mesmo tempo e o Git junta tudo sem conflito. Fazer commit e push depois de avaliar ou corrigir, e pull antes de avaliar, para que todos usem o aprendizado mais recente.

**Arquivo ilegível:** se um arquivo do aprendizado não puder ser lido (por exemplo, com marcas de conflito do Git `<<<<<<<`), o aprendizado para com um aviso na tela e no andamento da avaliação, e nada é gravado. Ele nunca é tratado como vazio. A avaliação continua, mas sem as regras aprovadas e as correções da equipe. Para resolver, restaurar o arquivo pelo histórico do Git (GitHub Desktop > History).

**Base inicial:** a memória, as observações e os resíduos já vêm preenchidos com os 21 órgãos da calibração de dezembro de 2026.

## Manutenção

A maior parte da manutenção é de dados e regras, não de código. Toda mudança vai para o repositório da sigeinbr com commit e push, com aprovação antes de enviar.

| Tarefa | Quando | Como |
| --- | --- | --- |
| Aprovar ou ignorar propostas de regra | Semanal, ou após um lote | Tela inicial → Aprendizado. Antes de aprovar uma “procurar”, conferir se o nome não é amplo demais (ex.: “licitações” para dispensas) |
| Ensinar uma página a um critério | Quando o robô erra sempre o mesmo nome | `criterios.json` → critério → `palavras` (procurar) ou `excluir` (recusar). Texto sem acento e minúsculo. Siglas de até 4 letras só valem como palavra inteira |
| Exigir conteúdo mínimo | Quando o Tribunal recusa páginas sem certo dado | `criterios.json` → `conteudo` / `exige_conteudo`; ou `CAMPOS_EXIGIDOS` em `avaliacao.py` (colunas da tabela) |
| Ajustar prazos de atualidade | Mudança na Cartilha | `dias` no critério; padrões `DIAS_ATUALIDADE`, `PRAZO_CONTEUDO_TABELA`, `PRAZO_CONTEUDO_DOC` em `avaliacao.py` |
| Atualizar a base oficial do PNTP | Quando a ATRICON republicar o pacote | Baixar o ZIP do ciclo e rodar `3-atualizar-dados-pntp.bat`; para o histórico do órgão, fazer o mesmo com os ZIPs de 2023, 2024 e 2025 |
| Novo ciclo (ex.: 2027) | Uma vez por ano | Nova Matriz (critérios, classes, itens, pesos das dimensões) em `criterios.json` e `perguntas_<ano>.json`; novo pacote de dados; trocar `CICLO` em `oficial.py`; recalibrar |
| Recalibrar | Depois de mudar regras, e a cada ciclo do PNTP | Rodar `4-calibracao.bat` (verificação rápida e avaliações completas da lista `ferramentas/lista_calibracao.csv`, retomando de onde parou) e abrir `relatorios/calibracao/resultado_(data).html`: erro das notas, faixa e sugestões de `itens_presumidos`. Os itens são comparados na data da resposta oficial. A tabela de disponibilidade separa, por critério, o erro do robô (não achou o que o PNTP aceitou) do que não é erro dele (o órgão não declarou, ou o Tribunal recusou o que foi declarado); o mesmo resumo fica em `resultado_(data).json`. Para dividir as avaliações completas entre vários processos: `calibracao.py rodar completas 0 parte=K/N` (o processo K faz um a cada N órgãos da lista). Ajustar regras, `RIGOR_TRIBUNAL` e `divergencia.json` conforme o resultado. Depois de mudar regras, rodar `calibracao.py recalibrar`: recalcula com as regras de hoje a diferença de cada órgão já avaliado por completo e grava um evento com essas diferenças |
| Ajustar limites do robô | Portais grandes ou lentos | `CONFIG` em `robo.py`: `max_paginas` 220, `max_profundidade` 4, `tempo_max_seg` 1500, `espera_ms` 1500, `timeout_ms` 25000, `max_pdfs` |
| Ajustar o aprendizado | Se as propostas forem muitas ou poucas | `MIN_ORGAOS` (4) e `MIN_CONCORDANCIA` (0,8) em `aprendizado.py` |

**Diagnóstico rápido de um erro:** abrir o relatório técnico do órgão, ir à linha do critério (evidência, caminho e cliques), comparar com a seção “Evidências: PNTP × robô” e, se preciso, procurar a página na coleta `.json` do mesmo nome em `relatorios`.

**Cuidados:**

- O repositório é **público**. A pasta `relatorios` nunca vai para o Git (tem dados de clientes); `aprendizado` vai e contém endereços de portais públicos.
- Não editar à mão os arquivos de `aprendizado/`; usar a tela.
- Depois de mudar `app.py`, reiniciar o programa.
- O programa só aceita pedidos da própria tela: endereço `127.0.0.1` ou `localhost`, pedidos de escrita só em JSON e sem origem de outro site. Assim, um site aberto no navegador não consegue aprovar regras, registrar correções nem iniciar avaliações. A tela Aprendizado só aprova regras que o sistema propôs.
- O aprendizado só cria arquivos novos (`aprendizado/eventos/`): a calibração, a tela e outras pessoas podem gravar ao mesmo tempo sem apagar o que o outro gravou.
- Nos relatórios, só endereços `http(s)` viram link clicável. Os links da base do PNTP são digitados pelos órgãos e trazem também `javascript:` e `file:///`.
- Antes de commit, rodar `5-testes.bat`. Se um erro aparecer durante uma avaliação, o detalhe completo fica na janela preta e em `/api/status`.

## Rodada de aprendizado

`6-aprender.bat` (ou `ferramentas/aprender.py`) junta num comando o que faz o sistema melhorar com o uso:

1. Conta o que chegou desde a última rodada (avaliações, correções da equipe, decisões sobre regras).
2. Recalibra a nota prevista (`calibracao.py recalibrar`; só grava evento se alguma diferença mudou).
3. Mede o sistema em todos os órgãos avaliados por completo que têm nota oficial, os da calibração e os do dia a dia em `relatorios/`: concordância critério a critério e erro da nota prevista, sem usar o resultado que se quer prever (o próprio órgão fica fora da faixa; o histórico é o do ciclo anterior).
4. Compara com a medição anterior e avisa se piorou (erro da nota prevista mais de 0,5 ponto acima, ou concordância mais de 0,5 ponto percentual abaixo).
5. Exporta as divergências por critério para a revisão do Claude.
6. Grava o resumo (só números gerais) em `aprendizado/medicoes/`, que vai para o Git, e os detalhes em `relatorios/calibracao/aprendizado_<data>.md`, que fica no computador.

Depois, numa sessão do Claude Code, "revisar o aprendizado" segue o roteiro do `CLAUDE.md`: propostas de regra, teste, aplicação só do que tem ganho medido, nova medição. A primeira rodada (19/12/2026): 62 órgãos, concordância de 77,9%, erro médio da nota prevista de 9,19 pontos (mediana 7,17), oficial dentro da faixa em 48.

## Revisão das regras com o Claude

`ferramentas/revisao_regras.py` melhora as palavras e exclusões do `criterios.json` usando as divergências da
calibração, sem API paga: quem propõe as regras é o Claude numa sessão do Claude Code, pelo plano da empresa.
Nada muda sem medir.

1. `python ferramentas/revisao_regras.py exportar` grava, em `relatorios/calibracao/revisao/`, um arquivo por
   critério com os casos em que o motor e o PNTP discordaram e as instruções para o Claude.
2. Numa sessão do Claude Code, peça: "leia os arquivos criterio_*.md de relatorios/calibracao/revisao e grave as
   propostas em propostas.json, seguindo as instruções de cada arquivo".
3. `python ferramentas/revisao_regras.py testar` reavalia todas as coletas da calibração com cada proposta, só na
   memória, e mostra quantos casos cada uma acerta a mais (ganhos) e erra a mais (perdas).
4. `python ferramentas/revisao_regras.py aplicar <id> ...` grava no `criterios.json` só as propostas com mais ganhos
   que perdas. Revise a diferença no GitHub Desktop antes do commit.

`medir <rótulo>` e `comparar <a> <b>` tiram e comparam fotos da concordância com o PNTP.

## Calibração e limitações

Em 21 órgãos com nota oficial (Prefeituras e Câmaras de 8 estados), a nota provável ficou em média a 9,9 pontos da oficial, e a oficial caiu dentro da faixa provável em 17 deles. Calibração de 17/12/2026.

| Medida | Valor |
| --- | --- |
| Diferença média nota técnica × oficial | 12,2 pontos |
| Diferença média nota provável × oficial | 10,4 pontos |
| Erro real do robô (descontando o que o órgão não declarou) | 9,9 pontos (mediana 7,3) |
| Oficial dentro da faixa provável | 17 de 21 |
| Mesma página ou mesma seção que a evidência do PNTP | 64% dos critérios |

**De onde vem a diferença (média por órgão, em pontos do índice):** +8,6 o Tribunal recusou o que o órgão declarou; +4,6 o órgão não declarou o que publica; −1,6 o robô não achou o que o PNTP aceitou; −0,7 itens de atualidade, série, gravação e filtro (era −1,2 antes do ajuste por critério).

**Limitações conhecidas**

- O robô não prevê se o órgão vai declarar o que publica, nem o rigor de cada avaliador; por isso a faixa provável tem cerca de 30 pontos de largura.
- A avaliação oficial é de abril a junho de 2026; o portal pode ter mudado desde então.
- Sites com bloqueio de robôs (ex.: Campo Bom/RS) devolvem páginas quase vazias; o relatório avisa.
- PDFs escaneados (imagem) não são lidos.
- A leitura das colunas e das linhas das tabelas ainda não muda a nota; falta calibrar com avaliações novas.
- A amostra de calibração é pequena (21 órgãos) e quase toda de clientes do Portal Betha.

**Próximos passos sugeridos**

1. Rodar 4-calibracao.bat com a lista pronta (150 clientes Betha com nota oficial, 11 estados: 90 verificações rápidas e 60 avaliações completas) e recalibrar com o resultado.
2. Com as colunas lidas nessas avaliações, decidir quais campos exigidos passam a afetar a nota.
3. Planilha padrão da equipe com 8 a 10 portais conferidos à mão, como referência fixa.
4. Baixar as bases de 2023 a 2025 e convertê-las com 3-atualizar-dados-pntp.bat (a de 30/11/2026 já foi conferida: igual à atual).
