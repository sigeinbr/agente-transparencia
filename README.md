# Agente de Transparência (piloto)

Avalia o portal da transparência de prefeituras, câmaras e RPPS pelos critérios da
Cartilha PNTP 2026 (ATRICON): o robô entra pelo site oficial do órgão, segue a regra
dos 3 cliques, confere cada critério e gera a nota, o nível e um plano de melhoria.

## Como usar (Windows)

1. `1-instalar.bat` — instala o Python (se faltar) e os componentes do robô. Só na primeira vez.
2. `2-iniciar.bat` — abre o programa no navegador (http://127.0.0.1:8765).
3. Escolha a cidade e o poder e clique em **Avaliar**, ou monte uma fila com **+ Adicionar à fila**.

Os relatórios ficam na pasta `relatorios/` (fora do Git), com data e hora no nome: avaliar o mesmo órgão duas vezes no dia não apaga a primeira.

Antes de enviar uma mudança de código ao Git, rode `5-testes.bat` (menos de 1 minuto, sem navegador).

## Pastas e arquivos

| Arquivo | O que faz |
|---|---|
| `app/app.py` | Servidor local, tela, fila de avaliações e conferência de pendências |
| `app/robo.py` | Robô de navegação (Playwright + Edge/Chrome) |
| `app/avaliacao.py` | Regras dos critérios, cálculo da nota (fórmula do PNTP) e relatórios |
| `app/criterios.json` | Critérios da matriz 2026, palavras-chave e regras de cada um |
| `app/oficial.py` | Leitura dos dados abertos do PNTP 2026 (nota e respostas oficiais) |
| `app/divergencia.json` | Calibração: diferença medida entre o robô e o PNTP (faixa provável) |
| `app/dados/` | Dados abertos do PNTP 2026 compactados (notas, respostas e datas) |
| `app/index.html` | Tela do programa |
| `testes/` | Testes automáticos do motor e do servidor (`5-testes.bat`) |
| `ferramentas/aprender.py` | Rodada de aprendizado (`6-aprender.bat`): recalibra, mede contra o PNTP e prepara a revisão do Claude |
| `CLAUDE.md` | Roteiro que as sessões do Claude Code seguem neste projeto |
| `requirements.txt` | Versões fixas dos componentes instalados pelo `1-instalar.bat` |

## Documentação

Como o sistema funciona, de onde vêm os dados oficiais do PNTP, o aprendizado e a manutenção: [docs/DOCUMENTACAO.md](docs/DOCUMENTACAO.md).
