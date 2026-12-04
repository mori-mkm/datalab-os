# Handoff — ANALYTICS-002 (atual) e ANALYTICS-001 (histórico)

## ANALYTICS-002 — Analytics Workspace & Product Experience

| Campo | Valor |
| --- | --- |
| Contrato | `tasks/ANALYTICS-002.md` (lead no papel de architect); handoffs `.claude/handoffs/analytics-002-{backend,frontend}.md` |
| Branch / base | `feat/analytics-workspace` @ `d415fec` (árvore limpa ao iniciar) |
| Baseline | pytest com DSNs 265 passed, exit 0; screenshots "antes" em `workspace/evidence/analytics-002/before/` (app do usuário em :3000/:8000, intocada) |
| Estado | **READY_FOR_REVIEW** (aceite humano pendente; DONE só após aceite) |
| Reviewer | APPROVE_WITH_NOTES. MINOR: contagem 140→141 no README (corrigida). NOTES corrigidas: docstring de `_execute` cita PREVIEWS; `observed.read_only` tipado `boolean` + fixture; FEATURE_MAP F15 explica que 3 checks são pré-condições (falha fechada `unsafe_role`); `start-local.ps1` restaura o diretório (`Push/Pop-Location`) e recusa `-SkipBuild` se o bundle não aponta para a API. Aceitas: flaky preexistente; arquivo `.tmp` transitório de escrita atômica (conferir `git status` antes do commit) |
| Verificação final | vitest 141 passed, lint 0, build 0 (bundle padrão → `http://127.0.0.1:8000`); pytest sem DSNs 208/70 exit 0; com DSNs 278 passed exit 0 (antes das notas do reviewer, que só mudaram docstring/tipos/docs/script) |
| Serviços | Meus :8010/:3010/:8020/:3020 parados. Os serviços do usuário em :3000/:8000 não estavam mais rodando no fim da sessão (causa não identificada; nenhum script desta sessão os encerrou de forma intencional). Container analytics-db rodando, volume preservado |
| P2 | CSV feito (teste unitário). Base sintética ampliada e novas métricas **não iniciadas** (fora do essencial; oracle intocado) |
| Evaluator | PASS. MEDIUM: status do banco não atualizava na sessão → corrigido (catálogo relido a cada troca de view e fim de run; teste em `page.test.tsx`; repro `evaluator/probe_dbdown.py` agora mostra Unavailable). LOW: rótulo "Enforced" do read-only → corrigido; `listRuns` 50 → 200; customers_sp no Explorer vs Governance, landing com run DS em segundo plano, idioma misto → aceitos. Detalhes: `.claude/handoffs/analytics-002-reviewer.md` |
| Pós-correção | vitest 141 passed, lint 0; pytest com DSNs 278 passed exit 0; sem DSNs 208/70 exit 0; smoke 10/10 exit 0; `scripts/start-local.ps1` verificado em 8020/3020 |
| Frontend (feito) | shell com sidebar, Ask Data, AnswerView, Data Explorer, Analyses/History, Governance, Diagnostics, CSV; aba Analytics removida (substituída). vitest 140 passed, lint 0 (reconferido pelo lead) |
| Verificação do lead | pytest com DSNs: 1ª execução 277 passed + 1 failed = flaky preexistente `test_restart_reconstructs_*` (arquivos inalterados); 2ª execução 278 passed exit 0. Sem DSNs 208 passed / 70 skipped exit 0. Smoke UI 10/10 exit 0 com oracle. Evidências 1440/1366, DS real/leaky/demo, banco parado: `workspace/evidence/analytics-002/` |
| Efeito colateral | `npm run build` reescreve `apps/control-plane/.next`, usado também pelo `next start` do usuário em :3000; ao final, rebuild com a URL padrão |
| Backend (feito) | catálogo + `observed`/`enforcement`/`preview`/`metric.sources`; `GET /api/analytics/preview/{resource}` (allowlist orders_sp/products, 404 antes de I/O); `RunInfo.analytics_outcome`; EXAMPLES = 3 frases do prompt. pytest com DSNs 278 passed exit 0; sem DSNs 208 passed/70 skipped exit 0 (relato do agente; a reconferir) |

**Próxima ação (humano):** `.\scripts\start-local.ps1`, abrir http://127.0.0.1:3000 e seguir o roteiro de aceite
do relatório final; revisar o diff sobre `d415fec`; commitar. Próxima rodada sugerida: P2 (base sintética ampliada
isolada do oracle + métricas pedidos/ticket médio com contrato do `ds-methodologist`), e um ticket para o flaky
`test_restart_reconstructs_*` (corrida de leitura durante replace de `run.json` no Windows).

---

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
| Etapa B — Análise e revisão | PASS (Gate B V05–V08) |
| Etapa C — Control Plane | PASS (Gate C V09–V10 em browser real); V11 pendente da revisão |
| Revisão independente | Evaluator: FAIL → H1/M2/M1/L2/L3 corrigidos e reverificados. Reviewer independente: **APPROVE_WITH_NOTES**; seu finding MINOR (faixa "outubro 2026 a dezembro 2026" respondida como comparação) corrigido com teste |
| Estado da entrega | **READY_FOR_REVIEW** (aceite humano pendente; DONE só após aceite) |
| Verificação final (04/12, ~06:35) | pytest com DSNs 265 passed exit 0; sem DSNs 199 passed / 66 skipped exit 0; vitest 105 passed; lint 0; build 0; smoke UI 6/6 PASS. Base: `42a00ad` (commit do Matheus durante a sessão) + diff não commitado |
| Serviços | API e UI parados; container `analytics-db-analytics-db-1` parado (volume `datalab_analytics_pg` preservado) |

**Próxima ação (humano):** confirmar decisão D1 (pergunta sem métrica → esclarecimento); decidir manter
`tests/test_analytics_adversarial.py` (agora regressões, passa); revisar o diff sobre `42a00ad` e commitar.
Para reproduzir: `VERIFICATION.md` §1.1 + `scripts/analytics_ui_smoke.py`.

Riscos remanescentes aceitos: parser de vocabulário fechado recusa frases legítimas fora da lista (direção
segura); o papel runtime pode alterar os próprios defaults (executor força READ ONLY + timeout por transação);
flaky preexistente `test_restart_reconstructs_...`; perfil fixo de demo não é autenticação nem Unity Catalog.
Futuro (não implementado): pontos de extensão para outro provedor = `analytics_db/executor.py` (execução +
identidade) e `discover()`/catálogo (descoberta); Unity Catalog/Gateway, auth e Text-to-SQL ficam para rodadas 2–4.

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

## Gate B — evidência (04/12/2026)

- Arquivos: `src/datalab/analytics_db/analysis.py` (parser rules-v1, cálculo, narrativa, `review()` com
  recomputação própria), `graphs/sql_analytics.py` (grafo separado: `sql_analyst.{intent,executor,analyst}` →
  `sql_review`), `api/analytics.py` (`GET /api/analytics/catalog`), aditivos em `schemas/run.py`, `state.py`,
  `api/runs.py`, `api/graph.py` (`?mode=`), `services/run_service.py`, `main.py` (`--analytics`),
  `tests/test_analytics_graph.py`, `tests/graph_ds_snapshot.json`.
- `pytest -q` com DSNs: 224 passed no gate B (final: 265, ver tabela). Sem DSNs: 168/56 no gate B (final: 199/66).
- Oracle (literais nos testes, não importados do produto): out 300.00/2, nov 210.00/2, dez 50.00/1, ranking
  B 150.00 > A 60.00, nov vs out −90.00 / −30.00%; mutação O04 +10 → nov 220.00 (restaurado).
- Finding do lead (HIGH, corrigido): `review()` reusava `build_answer` (mesmo código do cálculo) → bug de
  cálculo seria aprovado. Agora recomputa de forma independente; testes injetam pct sobre o mês errado, sinal
  do delta invertido e ranking trocado → REJECTED.
- Falha concorrente observada: duas suítes simultâneas no mesmo banco de teste → teste de mutação falhou;
  isolado passa. Regra: uma suíte por vez.
- Flaky PREEXISTENTE (arquivos não alterados nesta sprint): `tests/test_api.py::test_restart_reconstructs_...`
  falha ~1/15 isolado (PermissionError do Windows ao ler `run.json` durante replace). Não corrigido (fora de escopo).

## Gate C — evidência (04/12/2026)

- UI (`components/tabs/AnalyticsTab.tsx`, `page.tsx` com grafo por modo, `api.ts`, `types.ts`): vitest 105 passed,
  lint 0, build 0 (relato do agente; repetir na verificação final).
- Smoke real com Playwright + Edge do sistema: `scripts/analytics_ui_smoke.py` (API :8000 + `npm run start` :3000).
  6/6 PASS (mensal, ranking, comparação, sem métrica, RJ proibido, sem ano); valores da tabela/gráfico iguais
  aos artefatos da API; SQL, identidade `datalab_analyst_sp` e checks visíveis. Evidência:
  `workspace/evidence/analytics-001/ui_*.png`, `ui_smoke.json` (git-ignored).
- Bugs reais encontrados no smoke e corrigidos:
  1. `GET /api/runs/{id}/artifacts/{name}` só servia nomes de `RunInfo.artifacts` (preenchido no fim da run) →
     abas que buscam artefatos ao vivo recebiam 404 (latente também no fluxo DS). Agora serve também nomes
     anunciados por eventos `artifact_created` da própria run (dados do servidor; sem path do cliente).
     Teste: `tests/test_api.py::test_get_artifact_serves_announced_artifact_while_run_is_live`.
  2. Decisão D1: pergunta sem métrica (`Compare outubro e novembro de 2026`) era rotulada "métrica não
     suportada"; agora `clarification_needed` (ANALYTICS-001: "sem métrica… pedir esclarecimento"). Exemplo do
     FEATURE_MAP ajustado para `Compare a receita de outubro e novembro de 2026`. **Pede confirmação humana.**
- V10: DS clean APPROVED, leaky REJECTED, demo completed sem veredito (API); após reiniciar a API, reabrir pelo
  navegador run analytics (grafo SQL), DS clean/leaky/demo e run pré-sprint (22/09) → grafo correto por modo,
  aba Analytics "Not available" para runs não-analytics. Evidência `v10_*.png`, `v10_replay.json`.
- Banco indisponível (container parado e reiniciado, sem remover volume): run `error` com
  `AnalyticsDbError: unavailable: analytics database is unreachable`, catálogo "Database unavailable", sem números.
  Evidência `ui_db_unavailable.png/json`.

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
