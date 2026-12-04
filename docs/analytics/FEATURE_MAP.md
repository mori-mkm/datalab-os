# Feature map — DataLab OS

**Cobertura:** parcial, focada na sprint Analytics MVP e nas regressões diretamente relacionadas.  
**Estado:** atualizado em 04/12/2026 com execução local real (ANALYTICS-001, base `c7610ec` + diff não commitado). Não é um roadmap.

Use este documento para localizar uma funcionalidade, operá-la e encontrar a verificação correspondente. A seção de candidatos descreve comportamentos propostos, não funcionalidades existentes. Promova uma entrada para o mapa operacional apenas após implementação e verificação, com evidência.

## 1. Funcionalidades existentes a preservar

| ID | Funcionalidade | Acesso / precondições | Ação e resultado documentado | Evidência / estado |
| --- | --- | --- | --- | --- |
| F01 | Pipeline de DS real | CLI/API, configs e dataset de exemplo | Rodar `problem.example.yaml`; revisão esperada APPROVED | demonstrada 04/12/2026 (API + browser após reinício; `workspace/evidence/analytics-001/v10_*`; base c7610ec + diff local): run `real` → APPROVED |
| F02 | Rejeição metodológica | CLI/API, `problem.leaky.yaml` | Rodar dataset com vazamento de target; revisão esperada REJECTED | demonstrada 04/12/2026 (API + browser após reinício; `workspace/evidence/analytics-001/v10_*`; base c7610ec + diff local): leaky → REJECTED (aba Review mostra REJECTED) |
| F03 | Demo sem dataset | CLI/API, modo demo | Mostrar execução sem inventar alegações analíticas | demonstrada 04/12/2026 (API + browser após reinício; `workspace/evidence/analytics-001/v10_*`; base c7610ec + diff local): demo → completed, sem veredito |
| F04 | Control Plane | Backend e frontend locais | Abrir run, observar grafo, eventos, artefatos, resultados e review | demonstrada 04/12/2026 (API + browser após reinício; `workspace/evidence/analytics-001/v10_*`; base c7610ec + diff local): grafo por modo (`/api/graph` default inalterado, snapshot em `tests/graph_ds_snapshot.json`) |
| F05 | Histórico e replay | Run persistida, servidor reiniciado | Selecionar run anterior e reproduzir eventos existentes; não confundir replay com retomada da execução | demonstrada 04/12/2026 (API + browser após reinício; `workspace/evidence/analytics-001/v10_*`; base c7610ec + diff local): run pré-sprint (22/09) e runs analytics reabertas do disco; artefatos agora servidos também durante a run (eventos `artifact_created`) |

### Localização no snapshot remoto

- `src/datalab/graphs/organization.py` e `graphs/topology.py`: grafo e topologia.
- `src/datalab/services/run_service.py`, `run_store.py`, `event_bus.py`: execução e histórico.
- `src/datalab/api/runs.py`, `api/graph.py`, `api/events.py`: API e eventos.
- `apps/control-plane/`: interface; conferir componentes e instruções locais aplicáveis.
- `docs/DEMO.md` e `docs/run-history.md`: procedimentos existentes.

Esses caminhos são referências do snapshot remoto, não garantia sobre a working tree atual.

## 2. Funcionalidades da sprint ANALYTICS-001

Precondições comuns: Docker; `infra/analytics-db/.env` e `.env` locais (git-ignored; ver `VERIFICATION.md` §1.1);
`docker compose -f infra/analytics-db/docker-compose.yml up -d`; bootstrap dos dois bancos; API
(`uvicorn datalab.api.app:app`) e Control Plane. Proteção local PostgreSQL — **não é Unity Catalog** nem
autenticação de usuários: o perfil `demo_sp` é fixo no servidor.

### F06 — Base SQL e descoberta
- **Estado:** demonstrada (Gate A, 04/12/2026).
- **Onde:** `infra/analytics-db/{docker-compose.yml,init.sql}`, `src/datalab/analytics_db/{bootstrap,executor}.py`,
  `GET /api/analytics/catalog`, aba Analytics → "Profile".
- **Operar:** `python -m datalab.analytics_db.bootstrap --database datalab_analytics`; abrir aba Analytics.
- **Esperado/observado:** 8 pedidos, 2 produtos, 3 clientes, sem duplicar ao reexecutar; catálogo lista só
  `analytics_sp.{orders_sp,products,customers_sp}`, perfil, escopo `region = 'SP'`, `tax_id` como excluído,
  métrica receita; com banco parado → "Database unavailable".
- **Evidência:** `tests/test_analytics_db.py` (marker `analytics_db`), sonda psql do lead (HANDOFF, Gate A).
- **Limitações:** metadata ≠ permissão; catálogo local mínimo (uma métrica).

### F07 — Pergunta em português e análise SQL
- **Estado:** demonstrada (Gate B + smoke UI).
- **Onde:** `src/datalab/analytics_db/analysis.py` (parser `rules-v1` de vocabulário fechado), grafo
  `src/datalab/graphs/sql_analytics.py`, `POST /api/runs {"mode":"analytics","question":...}`,
  CLI `python -m datalab.main --analytics "<pergunta>"`.
- **Operar:** perguntar `Qual foi a receita de novembro de 2026?`, `Qual produto teve maior receita em novembro
  de 2026?` ou `Compare a receita de outubro e novembro de 2026` (sem métrica explícita, a pergunta pede
  esclarecimento — ver HANDOFF, decisão D1).
- **Observado:** nov R$ 210,00 / 2; ranking B 150,00 > A 60,00; nov vs out −R$ 90,00 / −30,00%; mutação O04 +10 →
  220,00 (teste). Fora do vocabulário, sem ano, sem métrica, mês repetido, faixa de meses → recusa explícita sem
  consulta; mês sem pedidos → `no_data` sem números.
- **Limitações:** só 3 intenções; frases legítimas fora do vocabulário são recusadas (direção segura).

### F08 — Restrição de acesso
- **Estado:** demonstrada (V03/V04 contra o banco real, papel `datalab_analyst_sp`).
- **Observado:** SELECT em `sales.*`/`crm.*`/`tax_id`, escrita/DDL via view, CREATE (schemas, temp, função),
  `lo_create`, `SET ROLE`, conexão aos bancos `postgres`/`template1` → negados por privilégio mesmo em transação
  read-write; filtro RJ na view → 0 linhas; perguntas sobre RJ/CPF/SQL → `forbidden` sem consulta.
- **Limitações:** o papel pode alterar os próprios defaults (`ALTER ROLE ... SET`) — o executor força READ ONLY e
  timeout por transação (testado); funções built-in de PUBLIC (ex. `pg_sleep`) limitadas pelo timeout. Não é
  Unity Catalog nem RLS nativo; perfil fixo de demo não é autenticação.

### F09 — Revisão e rastreabilidade
- **Estado:** demonstrada.
- **Onde:** `review()` em `analysis.py` (nó `sql_review`); artefatos `analytics_{intent,query,answer,review}.json`.
- **Observado:** 8 checks (intent_template, metric_period, identity, cross_check_total, arithmetic, claims,
  no_causal_language, truncation); recomputação independente do cálculo; afirmações falsas, linguagem causal e
  bugs de cálculo injetados → REJECTED (testes). APPROVED = checks verificados, não verdade universal.

### F10 — Experiência do analista
- **Estado:** demonstrada em browser real (Playwright + Edge), 04/12/2026.
- **Onde:** aba **Analytics** do Control Plane (`apps/control-plane/components/tabs/AnalyticsTab.tsx`).
- **Operar:** `scripts/analytics_ui_smoke.py` ou manualmente: aba Analytics → pergunta → Ask.
- **Observado:** status, perfil/escopo, SQL executado + parâmetros, fontes, tabela e gráfico de barras iguais aos
  artefatos da API, narrativa e checks; RJ → recusa; banco parado → erro sanitizado; runs não-analytics →
  "Not available for this run"; grafo de execução troca por modo. Evidência `workspace/evidence/analytics-001/`.
- **Limitações:** narrativa só é exibida com veredito APPROVED; sem exportação; textos da UI em inglês.

## 3. Atualização obrigatória ao entregar

Para cada entrada tocada, registrar: estado (`proposta`, `implementada não verificada`, `demonstrada`, `bloqueada`), caminho/endpoint real, comando ou ação de UI, evidência relativa, data e SHA/diff. Separar falhas do produto, ambiente de verificação e documentação desatualizada. Não marcar uma feature como demonstrada apenas por possuir testes unitários ou pelo relato do agente.
