# Avaliador de Transparência PNTP: roteiro para o Claude

Responder sempre em português. A documentação técnica está em `docs/DOCUMENTACAO.md`.

## Regras fixas

- Nada de API paga da Anthropic: toda IA roda pelo plano do Claude (nesta sessão ou em subagentes) ou é local e gratuita.
- `relatorios/` tem dados de clientes e nunca vai para o Git (o repositório é público).
- Commit e push só com aprovação explícita do usuário, a cada vez.
- Nenhuma regra, peso ou número do motor muda sem medir antes e depois contra o PNTP (`ferramentas/aprender.py`
  ou `ferramentas/revisao_regras.py testar`). Mudança sem ganho medido não entra.
- Testes: `.venv/Scripts/python.exe -m unittest discover -s testes` (ou `5-testes.bat`).
- `app/criterios.json` é gravado com `json.dumps(indent=1, ensure_ascii=False)`, sem quebra de linha no fim.
- O aprendizado é feito de eventos em `aprendizado/eventos/` (um arquivo novo por avaliação, correção, decisão ou
  recalibração, nunca alterado). Não editar à mão.

## Em toda sessão: rodada de aprendizado

Depois de atender o pedido principal, verificar se chegou coisa nova desde a última medição (`aprendizado/medicoes/`,
o arquivo mais recente, contra os eventos novos). Se chegou, propor ao usuário uma rodada de aprendizado.

## Roteiro "revisar o aprendizado"

1. `git pull` (ou pedir ao usuário o Pull no GitHub Desktop).
2. Rodar `.venv/Scripts/python.exe ferramentas/aprender.py`, se ainda não foi rodado hoje. Ler
   `relatorios/calibracao/aprendizado_<data>.md`: números, comparação com a rodada anterior e correções da equipe.
3. Se piorou: descobrir a causa (`revisao_regras.py comparar` entre as medições de `relatorios/calibracao/medidas_*.json`)
   antes de qualquer regra nova.
4. Ler `relatorios/calibracao/revisao/criterio_*.md` (pode dividir entre subagentes) e gravar as propostas em
   `relatorios/calibracao/revisao/propostas.json`, no formato descrito em `ferramentas/revisao_regras.py`.
   Só propor regra para página errada; rigor do Tribunal com o conteúdo não se resolve com palavra.
   As correções da equipe valem mais que a calibração: uma correção "errou" sugere exclusão; um link indicado
   sugere palavra.
5. `ferramentas/revisao_regras.py testar` e `aplicar` só as propostas com ganho maior que a perda.
6. Rodar `aprender.py` de novo e conferir que melhorou. Rodar os testes.
7. Relatar ao usuário em linguagem simples (o que mudou, quanto melhorou, o que ficou de fora) e pedir aprovação
   para o commit.

## Ideias já testadas e descartadas (não repetir sem dado novo)

- IA julgando o texto das páginas (piloto de 18/12/2026): 68% de acerto contra 70% do robô; a coleta entrega texto
  incompleto. Repetir só depois de o robô clicar nas consultas e abrir os PDFs.
- Número da consulta da Betha como sinal do critério: cada cliente tem numeração própria (13.909 links conferidos).
- Recalibração linear da nota provável: sem ganho fora da amostra (19/12/2026).
