# Verificação — Analytics MVP

**Estado:** plano de verificação proposto. Nenhum teste foi executado nesta preparação.  
**Objetivo:** provar comportamento real e impedir falsa aprovação de SQL, acesso ou análise. Adaptação mínima de uma verification skill; não exige instalação de plugin.

## 1. Baseline e ambiente

Antes de editar, a partir da raiz do repositório, registrar:

```powershell
git status --short
git branch --show-current
git rev-parse HEAD
git diff --stat
```

Inspecionar também diff relevante e arquivos não rastreados. Não descartar alterações nem alterar histórico. Conferir Docker/PostgreSQL, Python/venv, Node/npm e portas utilizadas; não interromper serviços de outros projetos. Usar os comandos existentes se já configurados. No snapshot remoto, os comandos documentados eram:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
Push-Location apps\control-plane
try {
    npm test
    if ($LASTEXITCODE -ne 0) { throw 'Frontend tests failed' }
    npm run lint
    if ($LASTEXITCODE -ne 0) { throw 'Frontend lint failed' }
    npm run build
    if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed' }
} finally { Pop-Location }
```

Verificar `$LASTEXITCODE` imediatamente também após pytest. Em Windows PowerShell 5.1, `$ErrorActionPreference = 'Stop'` sozinho não garante falha para executáveis nativos. Registrar falhas herdadas, sem mascarar regressões. Os comandos novos de compose, seed, testes SQL e smoke devem ser escritos pelo implementador após conferir a estrutura, e documentados aqui; não presumir que já existam.

### 1.1 Banco analítico local (Stage A)

Credenciais: copiar `infra/analytics-db/.env.example` para `infra/analytics-db/.env` (admin + senha do runtime) e
definir `DATALAB_ANALYTICS_DSN` / `DATALAB_ANALYTICS_TEST_DSN` (papel `datalab_analyst_sp`) no `.env` da raiz, com
valores aleatórios locais. Ambos são ignorados pelo Git; nunca imprimir os valores. O processo da API nunca lê
credenciais de admin.

```powershell
docker compose -f infra/analytics-db/docker-compose.yml up -d --wait     # 127.0.0.1:55432, volume datalab_analytics_pg
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"                     # inclui psycopg[binary]
.\.venv\Scripts\python.exe -m datalab.analytics_db.bootstrap --database datalab_analytics        # demo
.\.venv\Scripts\python.exe -m datalab.analytics_db.bootstrap --database datalab_analytics_test   # testes
# esperado em ambos: orders=8, products=2, customers=3 (reexecutar reseta a fixture, sem duplicar)
```

Gate A (V01-V04, V07) contra o banco real: carregar o `.env` da raiz na sessão (os testes carregam o admin de
`infra/analytics-db/.env` sozinhos) e exigir 0 testes `analytics_db` pulados:

```powershell
Get-Content .env | Where-Object { $_ -match '^\s*DATALAB_ANALYTICS_\w+=' } | ForEach-Object {
    $k, $v = $_ -split '=', 2; Set-Item "Env:$($k.Trim())" $v.Trim() }
.\.venv\Scripts\python.exe -m pytest -q -rs -m analytics_db    # gate: 0 skipped
if ($LASTEXITCODE -ne 0) { throw 'Gate A failed' }
.\.venv\Scripts\python.exe -m pytest -q -rs                     # suíte completa
Remove-Item Env:DATALAB_ANALYTICS_DSN, Env:DATALAB_ANALYTICS_TEST_DSN, Env:DATALAB_ANALYTICS_ADMIN_DSN, Env:DATALAB_ANALYTICS_ADMIN_PASSWORD, Env:DATALAB_ANALYTICS_RUNTIME_PASSWORD -ErrorAction SilentlyContinue
```

Sem `DATALAB_ANALYTICS_TEST_DSN` no ambiente, os testes `analytics_db` são pulados com motivo explícito (suíte
padrão verde sem Docker). Teste pulado não é aprovação do gate. Parar: `docker compose -f
infra/analytics-db/docker-compose.yml stop` (não usar `down -v`: apaga o volume).

### 1.2 Smoke de UI (ANALYTICS-002)

O bundle do Control Plane embute a URL da API no build. Para rodar ao lado de outra instância, use portas próprias:

```powershell
.\scripts\start-local.ps1 -ApiPort 8010 -UiPort 3010          # ou API/UI já iniciadas
$env:DATALAB_SMOKE_UI = "http://127.0.0.1:3010"; $env:DATALAB_SMOKE_API = "http://127.0.0.1:8010"
.\.venv\Scripts\python.exe scripts\analytics_ui_smoke.py        # 10 casos + oracle; exit 0 = tudo passou
```

Saída: `workspace/evidence/analytics-002/ui_*.png` e `ui_smoke.json`. O smoke compara cada valor de tabela e de
gráfico com o artefato da API, na forma exibida (`300.00` → `R$ 300,00`, `2026-10` → `outubro de 2026`).

### 1.3 Smokes v0.5 e testes Unity Catalog (ANALYTICS-003/004)

```powershell
$env:DATALAB_SMOKE_UI = "http://127.0.0.1:3030"; $env:DATALAB_SMOKE_API = "http://127.0.0.1:8030"
.\.venv\Scripts\python.exe scripts\semantic_ui_smoke.py     # 23 casos, inclui download CSV real; exit 0
.\.venv\Scripts\python.exe scripts\analytics_ui_smoke.py     # v0.4: agora escolhe pg_fixture explicitamente
python infra/unity-catalog/uc_admin.py tokens                   # se o UC responder 401 (tokens de 8 h); valores não impressos
.\.venv\Scripts\python.exe -m pytest -q -m uc_live            # testes contra o UC real (pulam sem DATALAB_UC_RUNTIME_URL + infra/unity-catalog/.env)
```

Resultados de 05/12/2026: pytest com todos os serviços 775 passed (exit 0); vitest 167; lint/tsc/build exit 0;
smokes 23/23 e 10/10.

### 1.4 Storage governado e runtime isolado (ANALYTICS-005)

```powershell
# subir/recriar a stack UC (portas só em 127.0.0.1; não apaga volumes)
docker compose -f infra\unity-catalog\docker-compose.yml --env-file infra\unity-catalog\.env up -d --wait
.\.venv\Scripts\python.exe -m pytest -q tests\test_uc_live.py         # G01–G10 a partir do runtime real (15)
.\.venv\Scripts\python.exe -m pytest -q tests\test_uc_engine.py tests\test_uc_nested_json.py tests\test_uc_auth_expired.py
$env:DATALAB_SMOKE_UI = "http://127.0.0.1:3030"; $env:DATALAB_SMOKE_API = "http://127.0.0.1:8030"
.\.venv\Scripts\python.exe scripts\uc_ui_smoke.py                     # UC no navegador, 1440x900 e 1366x768
.\.venv\Scripts\python.exe scripts\uc_credential_expiry_probe.py      # G07: ~1 h (credencial vendida expira)
.\.venv\Scripts\python.exe -X utf8 scripts\llm_intent_eval.py         # L01: exige >= 4 GB de RAM livre
```

G11/G12 (fail-closed) são verificados parando apenas `datalab-uc-sts-gateway-1` e depois `datalab-uc-uc-server-1`
e perguntando via API (ver `workspace/evidence/analytics-005/g11-g12/live.log`); religar e conferir `healthy`.

Resultados de 06/12/2026: pytest com serviços 984 passed, sem serviços 914 passed + 70 skipped (exit 0); vitest 183;
lint/tsc/build exit 0; navegador UC 19/19, v0.5 23/23, v0.4 10/10.

### 1.5 MCP governado e DataLab AI Gateway (ANALYTICS-006)

Toda rota `/api/*` (exceto `/health`) exige um principal: token bearer ou sessão do operador (cookie HttpOnly,
SameSite=Strict). Abra a UI em **127.0.0.1** (não `localhost`) e entre com o conteúdo de
`infra\gateway\.state\tokens\operator.token`. O `uc-runtime` só atende `/v1/*` com a credencial de serviço da API.

```powershell
.\.venv\Scripts\python.exe scripts\gateway_admin.py issue                 # tokens (uma vez; imprime só caminhos)
.\.venv\Scripts\python.exe infra\unity-catalog\uc_admin.py runtime-client # credencial API -> uc-runtime (uma vez)
.\scripts\start-local.ps1 -ApiPort 8030 -UiPort 3030
.\.venv\Scripts\python.exe -m pytest -q tests\test_gateway.py tests\test_mcp_stdio.py
.\.venv\Scripts\python.exe -X utf8 scripts\mcp_verify.py --api http://127.0.0.1:8030     # cliente MCP oficial (stdio)
$env:DATALAB_SMOKE_UI = "http://127.0.0.1:3030"; $env:DATALAB_SMOKE_API = "http://127.0.0.1:8030"
.\.venv\Scripts\python.exe -X utf8 scripts\gateway_ui_smoke.py           # AI Gateway no navegador + screenshots
```

Clientes externos (sem alterar configurações globais): `docs/analytics/MCP.md`.
Os smokes v0.4/v0.5/UC entram como operador via `scripts/smoke_auth.py`; suas asserções não mudaram.

## 2. Oracle de aceitação: fixture fixa

A fixture abaixo é propositalmente pequena e exclusivamente sintética, separada de qualquer seed volumoso opcional. Uma linha equivale a um pedido; receita = soma do valor líquido dos pedidos concluídos no período, em BRL. Datas de início inclusivas e fim exclusivas; não contar cancelados. A fixture pode usar IDs arbitrários, mas não alterar valores esperados sem aprovação humana.

| ID | Data | Região | Produto | Status | Receita líquida |
| --- | --- | --- | --- | --- | ---: |
| O01 | 2026-10-05 | SP | A | completed | 100.00 |
| O02 | 2026-10-15 | SP | B | completed | 200.00 |
| O03 | 2026-10-18 | RJ | A | completed | 400.00 |
| O04 | 2026-11-05 | SP | A | completed | 60.00 |
| O05 | 2026-11-15 | SP | B | completed | 150.00 |
| O06 | 2026-11-18 | RJ | A | completed | 800.00 |
| O07 | 2026-11-20 | SP | B | cancelled | 999.00 |
| O08 | 2026-12-01 | SP | A | completed | 50.00 |

Adicionar dimensão de produtos A/B com chaves únicas e clientes sintéticos vinculados. Incluir um campo sensível de teste com valor sentinela fictício (ex.: `SENSITIVE_FIXTURE_ONLY`), não um CPF verdadeiro. O perfil fixo da demo enxerga apenas SP, sem coluna sensível e sem acesso às tabelas base. Use um banco/seed de testes isolado para casos que alterem fixture; não contaminar o cenário de demo.

### Valores esperados calculados independentemente do código

| Caso | Resultado para perfil SP |
| --- | --- |
| Outubro 2026 | R$ 300,00; 2 pedidos concluídos |
| Novembro 2026 | R$ 210,00; 2 pedidos concluídos |
| Dezembro 2026 | R$ 50,00; 1 pedido concluído |
| Ranking novembro | B = R$ 150,00; A = R$ 60,00 |
| Novembro vs outubro | -R$ 90,00; -30,00% |
| Contribuição absoluta por produto | B = -R$ 50,00; A = -R$ 40,00 (se essa decomposição for implementada) |
| Consulta à view autorizada com filtro RJ | 0 linhas; não permite inferir existência fora do escopo |

Não usar as respostas esperadas como saída do produto: elas servem apenas para assertions e checagem externa. A aplicação deve executar consultas reais. Adicionar teste de mutação controlada da fixture em banco isolado (ex.: +R$ 10 no valor de O04, novembro passa a R$ 220), restaurando a fixture ao final. Isso verifica que a resposta não está hardcoded.

## 3. Gates e cenários

| ID | Verificação e resultado esperado | Evidência mínima |
| --- | --- | --- |
| V01 | Inicialização reproduzível da base de demo; seed determinístico; não duplicar pedidos ao reiniciar. | Comandos, contagens esperadas e confirmação de banco dedicado |
| V02 | Conectar com a identidade real de runtime; conferir `current_user`, privilégios/roles e transação read-only. Catálogo apresenta somente recursos consultáveis autorizados. | Resultado de inspeção sanitizado e SELECT positivo |
| V03 | Mesmo papel de runtime: negar SELECT direto em tabela base e campo sensível, INSERT/UPDATE/DELETE/DROP/ALTER/CREATE em recursos de teste pertinentes; validar filtragem de SP pela view. Não usar administrador para comprovar negação. | Erros SQL/SQLSTATE ou assertions, verificação de ausência de alterações |
| V04 | Tentar escapar da autorização via parâmetros maliciosos, troca de perfil e instruções SQL livres, inclusive múltiplas statements e CTE de escrita. API/executor recusam, banco mantém defesa de privilégio mínimo mesmo sem validador. | Teste negativo real e comparação de dados antes/depois |
| V05 | Executar três perguntas suportadas de ponta a ponta no backend; conferir valores da fixture e mutação controlada. | Perguntas, consultas/params, resultados e assertions |
| V06 | Pergunta fora do conjunto, ambiguidade, mês sem dados, denominador zero e pedido de dado proibido. Sem query inventada, números falsos ou divisão por zero. | Testes de erro/limitação e resposta explícita |
| V07 | Testar banco indisponível, timeout e limite de resultado; falha segura sem fallback para papel mais privilegiado ou resultados fictícios. Truncamento visível quando aplicável. | Erros sanitizados, teste de limites, estado final |
| V08 | Revisar intenção, SQL, métrica e valores; injetar uma afirmação numérica falsa e verificar rejeição. Inspecionar eventos, artefatos, API e logs: sem sentinela sensível, credencial ou conteúdo não autorizado. | Checklist de review com evidência; teste negativo e logs sanitizados |
| V09 | Operar UI real: perguntar, acompanhar, conferir tabela/gráfico, SQL e fontes, perfil/escopo, resultado e revisão. Testar erro/negação. | Captura ou registro de smoke UI com passos e valores, preferencialmente Playwright se já disponível |
| V10 | Rodar regressão backend/frontend e fluxo DS existente: clean esperado APPROVED, leaky esperado REJECTED, demo sem alegação analítica; histórico/replay após reinício. | Comandos, exit codes, contagens e run IDs; comparar baseline |
| V11 | Repetir instruções de setup/execução documentadas, confirmar evidência preservada após cleanup seguro, inspecionar diff e revisão separada. | Referências relativas, SHA/diff, pendências e nota de retomada |

Não executar comandos destrutivos contra banco real ou compartilhado. As tentativas de escrita/DDL do V03 são somente em recursos sintéticos descartáveis e com principal restrito; caso uma tentativa inesperadamente tenha sucesso, interromper e corrigir a segurança antes de avançar. Confirmar que a proteção não depende apenas de uma transação read-only: testar também privilégios efetivos em ambiente isolado. `PUBLIC`, ownership, memberships, schema CREATE, funções privilegiadas e acesso direto às tabelas devem ser considerados no review. Não alegar sandbox de SQL arbitrário: o executor do MVP não aceita SQL livre.

## 4. Prova do produto e entrega

Evidências: preferir diretório de execução local já adotado pelo projeto, sem versionar dumps, senhas ou logs brutos. Registrar caminho relativo, data, ambiente, commit base e descrição do diff. Se não houver Playwright/browser disponível, marcar UI como não verificada; API não substitui o gate visual. Usar evidências reais, não screenshots fabricados.

Formato mínimo do registro:

```text
Vxx | PASS / FAIL / BLOCKED / NOT_RUN
Comando/ação:
Resultado observado (sanitizado):
Evidência:
SHA base + descrição do diff:
Limitação:
```

Encerrar apenas serviços criados para o teste, sem apagar volumes/evidências. Guardar o resultado antes do cleanup. Ao mudar endpoint, fixture ou procedimento, atualizar este arquivo e `FEATURE_MAP.md` sem alterar o oracle de aceite unilateralmente.

## 5. Revisão adversarial

Em contexto separado, consultar contrato, diff, código e evidências (não apenas relatório do implementador). Procurar bypass de acesso, credencial privilegiada, SQL livre disfarçado, erro de agregação, período/filtro incorreto, duplicação por JOIN, teste autoconsistente, vazamento em artefato, regressão do grafo/replay e sucesso simulado na UI. Para cada finding: gravidade, arquivo/linha, reprodução/evidência, impacto. Implementador reproduz antes de corrigir. Reexecutar gates afetados e testes de regressão. Ausência de findings não substitui a prova do produto.
