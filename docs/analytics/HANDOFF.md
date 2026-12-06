# Handoff — ANALYTICS-003 (v0.5) e ANALYTICS-004 (v0.6) — atual; ANALYTICS-002/001 (histórico) abaixo

Branch `feat/semantic-analytics-unity-catalog` @ `8ff2fd1` (limpa no início, 04/12/2026) + diff não commitado.
Baseline: pytest com DSNs 278 passed (exit 0); vitest 141 passed; lint 0. README.md **não** é alterado nesta rodada.

| Campo | v0.5 — ANALYTICS-003 | v0.6 — ANALYTICS-004 |
| --- | --- | --- |
| Contrato | `tasks/ANALYTICS-003.md` (architect) + `docs/analytics/SEMANTICS.md` (ds-methodologist; D1–D3 decididos pelo lead) | `tasks/ANALYTICS-004.md` (pesquisa, piloto, desvio, Gate B fixo); contrato de integração em `.claude/handoffs/analytics-004-contract.md` |
| Estado | IN_PROGRESS: implementado; smoke no browser feito; avaliação independente em andamento | IN_PROGRESS: infra + identidade + decisões UC comprovadas ao vivo; engine em implementação (fase 1: arquivos novos) |
| Serviços (desta sessão) | API :8030 e UI :3030 (build apontando :8030); Ollama app iniciado por `ollama list` nesta sessão (não estava rodando) | compose `infra/unity-catalog` (projeto `datalab-uc`, UC 127.0.0.1:18080, volume `datalab_uc_metastore`) |

**Próxima ação:** concluir avaliação v0.5 → corrigir findings → reviewer → Gate A; depois fase 2 (fiação UC) + frontend v0.6 → evaluator → reviewer → Gate B.

### Retomada 05/12/2026 (nova sessão; estado conferido, não presumido)
- Git: mesmo branch, `8ff2fd1` + diff (61 arquivos). Docker estava parado: iniciado; `analytics-db` e `datalab-uc` healthy (loopback).
- Baseline: vitest 166 passed, lint 0, tsc 0. pytest com todos os serviços: 1ª execução 736 passed / 12 failed — **todas
  UC live**, duas causas de ambiente: (1) tokens UC expirados (8 h) → novo `uc_admin.py tokens` (só re-emite tokens,
  sem tocar catálogo/snapshot; valores não impressos); (2) Windows Application Control passou a bloquear a DLL da
  extensão `delta` do DuckDB (carregava em 04/12) → `uc_engine.delta_files()`: delta-rs (`deltalake`) resolve os
  arquivos ativos do log e DuckDB lê com `read_parquet` nativo; falha fechada em reader features, partições ou arquivo
  fora da localização autorizada pelo UC (2 testes novos). Proteção do Windows não desabilitada.
- Após correções: UC tests 32 passed (live); suíte completa **750 passed, 0 skipped, exit 0**.
- O veredito do evaluator v0.5 de 04/12 se perdeu com a sessão (evidências preservadas): **re-execução** em andamento,
  com saída obrigatória `workspace/evidence/analytics-003/evaluator/VERDICT.md` (handoff `analytics-003-evaluator-rerun.md`).
- Fase 2 v0.6 = só backend (frontend v0.6 já implementado com testes): handoff `.claude/handoffs/analytics-004-backend-phase2.md`;
  começa após o veredito v0.5 (mesmos arquivos).
- Serviços desta sessão: API :8030 e UI :3030 (pids em scratchpad `my_pids.txt`).

### v0.5 — fatos verificados
- Base `datalab_commerce[_test]` (mesmo container, roles próprios, views `analytics_commerce.*` com regiões SP/MG/PR/RS; RJ/BA negadas; `tax_id` excluído). Gerador `commerce_data.py` (SEED 20250101).
- **Literais fixados (aguardam aprovação do Matheus, SEMANTICS §4(b)):** orders=15547, order_items=26863, products=40, customers=800; fingerprint `e3860cb44dfd43d42bc17a6d52fd6202d11d077fec2149856cd57e7ebb83ba5d`; escopo autorizado 2025-01 receita 756259.74 / 314 pedidos / 158 clientes; 2026-11 1570594.54 / 768 / 300; top-3 categorias 2026-11: Eletrônicos 789769.60, Casa 305178.17, Esportes 191989.19.
- As 9 perguntas de exemplo do prompt: todas `answered` + APPROVED via API real (`workspace/evidence/analytics-003/api_prompt_examples.json`); RJ → forbidden; "quantas vendas" e "mês passado" → esclarecimento; "por que…" → recusada (`causal_question`).
- Correção do flaky `test_restart_reconstructs_*`: retry curto em `PermissionError` (violação de compartilhamento do Windows) em `run_store.py` (`os.replace` e leitura de `run.json`) + helper do teste lê via `RunStore` (sem mudar asserções). 0/40 falhas após; antes ~1/15 (falhou 1× nesta sessão sem DSNs).
- Testes (lead): pytest com DSNs 603 passed exit 0 (1ª execução: 1 falha intermitente, provavelmente o flaky); sem DSNs 532/70 + 1 flaky. Após correções do parser (agente): com DSNs 689 passed, sem 619/70. vitest 159 passed, lint 0, build 0.

### v0.6 — fatos verificados (detalhes em `tasks/ANALYTICS-004.md`)
- UC OSS v0.7.0, autorização habilitada, metastore PostgreSQL dedicado, emissor OIDC local (busybox, só discovery+JWKS), `uc_admin.py init|provision` (admin). Sem token → 401.
- Decisões reais do UC observadas: tabela restrita 403; READ_WRITE 403; principal sem grants 403; create/delete/grant/schema pelo runtime 403.
- Bloqueios do ambiente (não contornados): Windows Application Control bloqueia a DLL do `cryptography` (substituído por `openssl` CLI) e do `httpfs` do DuckDB (extensão `unity_catalog` inutilizável) → engine = DuckDB `delta_scan` sobre a localização autorizada pelo UC. **Corrigido em 05/12:** `httpfs`/`unity_catalog` carregam; quem está bloqueado é a extensão `delta` → engine final = delta-rs resolve os arquivos + DuckDB `read_parquet` (ver ANALYTICS-004 §Correction).
- Limitação conhecida: storage `file://` não é protegido pelo UC (qualquer processo local lê os Delta) → teto provável **PARTIAL**.

---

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
- Evaluator v0.5 (re-run 05/12): **FAIL**, 1 HIGH (H1: compare merged per-side filters on different dimensions, and the review
  approved it) + L1–L4. `workspace/evidence/analytics-003/evaluator/VERDICT.md`. H1 confirmed by the lead and fixed: `intent._rules` →
  `clarification_needed/compare_side_filters` unless all filters sit before the 1st period or after the 2nd; 6 `test_h1_*`
  tests; the evaluator repro passes. pytest all services **756 passed, exit 0**; API :8030 restarted; live check OK.
- Browser smokes (:3030/:8030): `semantic_ui_smoke.py` 23/23 PASS (incl. real CSV download + formula guard);
  `analytics_ui_smoke.py` 10/10 PASS after the smoke selects `pg_fixture` explicitly (v0.5 default = pg_commerce; assertions
  unchanged).
- Next: v0.5 reviewer (in progress) → Gate A state; then v0.6 phase 2 (`analytics-004-backend-phase2.md`).
- **v0.5 = READY_FOR_REVIEW (05/12).** Reviewer: APPROVE_WITH_NOTES. MINOR (`semantic_review._rederived` did not check filter sides)
  + NOTE (a filter between a month and its year) were fixed with tests, and SEMANTICS §5 gained a `compare_side_filters` row.
  pytest all services 759 passed (exit 0); with no exported env vars 689 passed / 70 skipped (exit 0). Gate A details in
  `tasks/ANALYTICS-003.md`. Pending for Matheus: approval of the §4(b) oracle literals, then acceptance.
- v0.6 phase 2 (backend UC wiring) delegated to langgraph-engineer (`analytics-004-backend-phase2.md`). Next: integrate →
  restart :8030 + rebuild :3030 → evaluator Gate B → reviewer → set the ANALYTICS-004 state (expected PARTIAL because of B09).
- v0.6 phase 2 done (langgraph-engineer): config C1, computed source status C2, UC routing in intent/review/graph C4,
  UC catalog API C5, C6 events, deps + `uc_live` marker. pytest all services 765 passed (exit 0); no env 695 / 70 skipped.
  Lead integration: :8030 restarted, :3030 rebuilt (exit 0). Live UC run "receita de novembro de 2026" → APPROVED,
  1570594.54 (= oracle), current_user datalab-runtime@datalab.local, per-table decisions; UC governance rows real
  (storage_enforcement=not_enforced). After phase 2: semantic smoke 23/23, v0.4 smoke 10/10, npm test 166, lint 0.
- Gate B evaluator in progress (`.claude/handoffs/analytics-004-evaluator.md` → `workspace/evidence/analytics-004/evaluator/VERDICT.md`).
  UC tokens minted ~16:17 on 05/12 (8 h); re-mint with `python infra/unity-catalog/uc_admin.py tokens` if 401.
- Gate B evaluator (05/12): **PARTIAL**, with 2 HIGH, 2 MEDIUM and 4 LOW (`workspace/evidence/analytics-004/evaluator/VERDICT.md`). Lead confirmed and fixed:
  - H1: UC answers claimed the PG profile → `ANSWERED_UC` + `scope_uc` (snapshot NOT synchronized); the review requires them.
  - H2: the UC admin token / IdP key are readable by the API's OS user → disclosed in a governance row
    `admin_credential_isolation`=not_enforced (mitigation = disclosure only).
  - M1: the review checks per-table decisions and the snapshot.
  - M2: disclosed with a `snapshot` row (observed), fingerprints not recomputed.
  - L1: denial rows are verified only on the exact expected code.
  - L2: docs corrected.
  - L3: null-safe sha.
  - L4: partially fixed (UC-unavailable copy). Not fixed: sidebar source label, Explorer subtitle, SQL shown before DuckDB translation.
  - Results: pytest 775 passed (exit 0); vitest 167, lint 0, tsc 0, build 0; :8030/:3030 restarted; live UC top-5 APPROVED with the UC texts.
- Next: v0.6 reviewer (in progress) → set the ANALYTICS-004 state → final report for both versions.
- v0.6 reviewer (05/12, resumed after a usage limit): **APPROVE_WITH_NOTES**, agrees PARTIAL. Fixed:
  - Fail-closed principal check (`unsafe_role`): the no-access live test now asserts it, plus UC's own 403.
  - Two-sided source wording guard in the review.
  - `snapshot` row changed to `configured`.

  pytest 777 passed, exit 0. A live UC series came back APPROVED, and the semantic smoke passed.
- **States: ANALYTICS-003 = READY_FOR_REVIEW; ANALYTICS-004 = PARTIAL** (B03 deviation, B09 disclosed gaps). README unchanged.
- Next action (Matheus): validate with the scripts in the final report, approve the §4(b) literals, commit (v0.5 and v0.6
  can be separate commits). Next technical step: object storage with UC-vended credentials (MinIO/S3) to close B09
  storage; a separate OS user or secret store for the admin credentials; the L4 copy.

## ANALYTICS-005 — v0.6.1 governed storage, runtime isolation, local LLM (started 05/12/2026 22:40)

Contract: `tasks/ANALYTICS-005.md` (G01–G12, E01, T01, A01, U01, L01, R01, R02; frozen before implementation).
Base commit `913c6a5`. README.md must not change.

- Architecture now (all in compose project `datalab-uc`, `infra/unity-catalog/`):
  - `rustfs` (S3, volume `datalab_uc_objects`, no host port, uc-internal only) + `sts-shim` (copied from the UC 0.7.0
    docs env) + `sts-gateway` (Envoy TLS for sts.*.amazonaws.com, uc-internal) + `s3-gateway` (Envoy TLS for the s3
    hostnames, **GET/HEAD only**, the runtime's only path to storage). Local CA in `.state/certs` (re-issued once with
    keyUsage; old sets kept in `.state/certs-backup/`).
  - `uc-server` vends AssumeRole credentials scoped per table + operation (authorization enabled).
  - `uc-token-minter`: holds the IdP key, renews ONLY the runtime UC token (4 h) into volume `datalab_uc_runtime_token`.
  - `uc-runtime` (image `datalab-uc-tools:0.1`, uid 10001, read-only, cap_drop ALL, **uc-data only: no egress, no host
    route**) published on 127.0.0.1:18090 by `runtime-gateway` (Envoy, no secret). The only DataLab process with a UC
    token. Rebuilds SQL from a re-validated intent; DuckDB `unity_catalog`+`delta` ATTACH (native).
  - The API holds no UC token: root `.env` has only `DATALAB_UC_RUNTIME_URL`. Test tokens: `infra/unity-catalog/.env`.
  - Snapshot copied byte-for-byte into `s3://datalab-lake/` (`uc_admin.py storage`); tables re-registered at s3://.
- State (06/12/2026 03:20): G01–G12, E01, T01, A01, R02 PASS live (table + evidence in `tasks/ANALYTICS-005.md`
  Results). Evaluator: no CRITICAL/HIGH; F1 egress, F2 PG text while UC catalog loads, F3 nested JSON 500, F4
  `auth_expired`, Note 2 sidebar on deep-linked UC run → all fixed and re-verified. L01 PARTIAL (no live model run:
  free RAM < 4 GB guard; eval set + harness ready: `scripts/llm_intent_eval.py`).
- Checks after fixes: pytest with services 984 passed / without 914 passed + 70 skipped (15 uc_live + 55 DB-marked),
  vitest 183, lint 0, tsc 0, build 0, browser UC 19/19 + v0.5 23/23 + v0.4 10/10 (all exit 0).
- Reviewer: APPROVE_WITH_NOTES (no blocking finding); notes fixed (engine_native measured via real ATTACH,
  storage_write_denied wording, task Results, FEATURE_MAP token config, uc_admin formatting); GET AssumeRole via the
  gateway probed → 403. Final re-runs: UC unit 165, uc_live 15/15, UC browser 19/19.
- STATE (06/12/2026 03:45): ANALYTICS-005 **READY_FOR_REVIEW** (L01 PARTIAL). ANALYTICS-004 B03/B09 resolved as written
  → may leave PARTIAL on Matheus's acceptance. Commerce oracle literals still pending his approval. Nothing committed.
- Session test services (API :8030, UI :3030) stopped. `datalab-uc` stack left running (dedicated to this project).
- Next action: Matheus's acceptance script (final report) → commit. Then, with ≥ 4 GB RAM free (e.g. other projects'
  containers stopped by Matheus): `.venv\Scripts\python.exe -X utf8 scripts\llm_intent_eval.py` to close L01;
  promote an alternative prompt config only if it gains with wrongly-accepted ≤ current.

## ANALYTICS-006 — v0.7 Governed MCP & DataLab AI Gateway (started 06/12/2026 06:40)

Contract: `tasks/ANALYTICS-006.md` (research, architecture, C1–C7, threat model, acceptance frozen first).
Branch `feat/ai-gateway-mcp` @ `f21dddc` (clean at start) + uncommitted diff. README.md unchanged.

- Architecture: MCP client → stdio → `python -m datalab.gateway.mcp_server` (holds one principal token file) → API
  `/api/gateway/{tools,call}` = DataLab AI Gateway (`src/datalab/gateway/`: token SHA-256 auth, `configs/gateway/policy.yaml`
  deny-by-default, jsonschema, rate/concurrency/runs-per-hour limits, per-tool timeout, output guard, JSONL audit) →
  existing RunService / `sql_analytics` graph (review unchanged). Every `/api/*` needs a principal; legacy routes operator
  only; UI signs in once (HttpOnly SameSite=Strict cookie; open the UI at 127.0.0.1). `uc-runtime /v1/*` requires the API's
  service credential (`uc_admin.py runtime-client`; runtime holds only its SHA-256).
- Tokens: `scripts/gateway_admin.py issue` → `infra/gateway/.state/` (git-ignored). UC test tokens expire in 8 h: re-mint with
  `uc_admin.py tokens` if `uc_live` 401s (done once this session).
- Live (06/12 ~07:30–07:50, API :8030 / UI :3030): `mcp_verify.py` 27/27; smokes v0.4 10/10, v0.5 23/23, UC 19/19,
  AI Gateway 17/17 (screenshots `workspace/evidence/analytics-006/ui/`); Claude Code 2.1.337 and Codex 0.159.2 used the
  server for real (`claude_code_demo.txt`, `codex_demo.txt`).
- Frente C (Unity Gateway oficial): BLOCKED (no workspace) — `docs/analytics/UNITY_GATEWAY.md`.
- Model registry: real states (configured/available/unavailable, verified=false, parser experimental); inference through the
  gateway NOT implemented: host free RAM ~1.3 GB < 4 GB L01 guard (L01 still PARTIAL).
- Baseline note: the old "no services" count (914 + 70 skipped) was inflated: `tests/test_api.py` imported the app at module
  level, which loaded the root `.env` into `os.environ` during collection. Now lazy; a true no-env run skips the DB/UC tests.
- Fixes after evaluation/review: session bound to token, describe_resource pattern, unauthenticated-audit throttle, empty
  MCP token, 1 MiB body cap, docs closed, `playground` channel, agent-token sign-in message, start-local safeguards.
  Flaky test fixed (test-only): `test_g07_*` matched "42" inside random call ids.
- STATE (06/12/2026 ~08:20): ANALYTICS-006 **READY_FOR_REVIEW** (Unity Gateway BLOCKED; Model Gateway PARTIAL). Final:
  pytest 1032 with services / 823 + 209 skipped without; vitest 199; lint/tsc/build 0; mcp_verify 27/27; browser 17 + 10 +
  23 + 19. Results table in `tasks/ANALYTICS-006.md`. Session services :8030/:3030 stopped; Docker stacks left running.
- Next action (Matheus): acceptance script in the final report → commit. Then: free ≥ 4 GB RAM for L01 / gateway inference;
  Streamable HTTP + workspace only if Unity Gateway integration is authorized.
