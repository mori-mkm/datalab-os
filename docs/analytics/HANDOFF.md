# Handoff — ANALYTICS-001

**Estado inicial:** PROPOSTA / nenhuma etapa iniciada.  
**Última atualização:** 04/12/2026 (criação do kit, não execução).  
**Referência de contexto:** `main` remoto `c7610ecdb7260a83af34abc44bd4e69fb8666b73`, consultado anteriormente. Estado local, branch, diff e baseline ainda não confirmados.

Mantenha este arquivo curto e atualizado a cada gate ou antes de trocar Claude por Codex. Não use o handoff como prova isolada; a sessão seguinte deve conferir Git, código e evidências. Não registre segredos, dados reais, prompts brutos ou logs sensíveis.

## Estado e retomada

| Campo | Valor atual |
| --- | --- |
| Branch local / SHA | `main` @ `c7610ecdb7260a83af34abc44bd4e69fb8666b73` (verificado 04/12/2026) |
| Alterações preexistentes | Apenas os 6 docs do kit (não rastreados), movidos para `docs/analytics/` e `tasks/`; nenhum código alterado |
| Baseline backend/frontend | PASS: pytest 118 passed (exit 0); vitest 97 passed (exit 0); lint exit 0; build exit 0 |
| Ambiente SQL/Docker | Python 3.11.9 (.venv), Node 24.18, npm 11.16, Docker 29.7.2 (Desktop iniciado nesta sessão); sem PostgreSQL nativo; porta 55432 livre |
| Etapa A — Banco e proteção | PASS (Gate A V01–V04, V07) — ver "Gate A" abaixo |
| Etapa B — Análise e revisão | NOT_STARTED |
| Etapa C — Control Plane | NOT_STARTED |
| Revisão independente | NOT_RUN |
| Aceite humano | PENDENTE |

**Próxima ação:** confirmar instruções aplicáveis, inspecionar estado local e executar baseline. Depois iniciar etapa A, se autorizada. Não criar outra arquitetura antes de verificar a atual.

## Plano de execução (lead, 04/12/2026)

Contrato congelado pelo `architect`: `.claude/handoffs/analytics-001-contract.md` (git-ignored, efêmero; os
pontos estáveis serão refletidos neste doc e no FEATURE_MAP ao final de cada gate).

1. A — `langgraph-engineer`: compose + `init.sql` + bootstrap + executor de templates; Gate A (V01–V04, V07).
2. C (paralelo, só frontend, contra fixtures do contrato) — `control-plane-engineer`: aba Analytics.
3. B — `langgraph-engineer` (após A): grafo `sql_analytics`, parser pt-BR, análise, revisão; Gate B (V05–V08).
4. Lead: smoke real de UI com Playwright (Chromium em cache local) + regressões DS; Gate C (V09–V11).
5. `evaluator` (adversarial) → correções → `reviewer` independente.
6. Atualizar FEATURE_MAP/VERIFICATION/HANDOFF; sugerir commit.

Credenciais locais aleatórias, git-ignored: `.env` (somente DSNs do papel runtime — lido pela API) e
`infra/analytics-db/.env` (admin + senha runtime — lido só por compose/bootstrap/testes). Admin nunca chega à API.

## Gate A — evidência (04/12/2026, SHA base c7610ec + diff local não commitado)

- Arquivos: `infra/analytics-db/{docker-compose.yml,init.sql,.env.example}`,
  `src/datalab/analytics_db/{bootstrap,executor}.py`, `src/datalab/config.py` (`analytics_dsn`),
  `pyproject.toml` (`psycopg[binary]`, marker `analytics_db`, `--tb=short`), `tests/test_analytics_db.py`.
- Bootstrap 2× em `datalab_analytics` e `datalab_analytics_test`: `orders=8, products=2, customers=3` (sem duplicar). Exit 0.
- `pytest -q` com DSNs: 176 passed, 0 skipped, exit 0. Sem DSNs: 130 passed, 46 skipped (motivo explícito).
- Sonda independente do lead (psql como `datalab_analyst_sp`, fora dos testes do agente): sem super/inherit/
  bypassrls/createdb/createrole, 0 memberships, read-only on, timeout 5s, só 3 views visíveis, nov/SP concluídos
  = 210.00/2, filtro RJ = 0 linhas; dentro de `BEGIN READ WRITE`: CREATE (analytics_sp, public, temp, function),
  DROP/ALTER view, DELETE/INSERT via view, `SET ROLE postgres`, SELECT `sales.orders`/`crm.customers` → todos
  negados por privilégio (42501/must be owner). Senha errada a partir do host → falha de conexão.
- Incidente: um subagente expôs a senha runtime no próprio output de ferramenta (traceback do pytest; nunca
  em arquivo/Git). Senha rotacionada pelo lead e bootstrap reaplicado; testes repassaram com a nova senha.
- Residual em correção na etapa B: papel runtime ainda conecta ao banco `postgres` (sem acesso a tabelas).
  Funções built-in executáveis por PUBLIC (ex. `pg_sleep`) limitadas pelo timeout — aceito, registrado.

## Registro a atualizar pelo agente

- Objetivo/task e etapa em andamento:
- Arquivos alterados e motivo (referências, não diff inteiro):
- Decisões tomadas dentro do escopo e justificativa:
- Gates executados / resultado / caminho das evidências:
- Falhas herdadas versus novas regressões:
- Riscos, limitações e bloqueios:
- Próximo passo executável (com comando ou arquivo real):
- Revisão independente e findings não resolvidos:
- Intervenções humanas e tempo/consumo observáveis (se disponíveis):

## Regras de retomada

1. Ler `START_HERE.md`, a task e as instruções do repo. Conferir SHA, diff, status e evidências do último gate.
2. Reproduzir somente a verificação necessária para confirmar o checkpoint; não repetir auditoria ampla sem evidência de necessidade.
3. Se documentação contradiz código, registrar; não presumir que o relatório anterior estava correto.
4. Continuar pela primeira etapa não comprovada. Não reescrever trabalho funcional sem motivo concreto.
5. Se o limite de sessão se aproximar, preservar estado local, atualizar este arquivo e parar com próximo passo claro. Não fazer commit/checkpoint Git automaticamente.
6. `READY_FOR_REVIEW` não é `DONE`; manter aceite humano separado.
