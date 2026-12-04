# ANALYTICS-001 — Governed SQL Analyst MVP (local)

**Status:** PROPOSTA / aguardando autorização de execução  
**Meta:** uma rodada de desenvolvimento, com entrega incremental. O dia é uma meta de escopo, não garantia de conclusão.  
**Referências:** `docs/analytics/PRODUCT_SCOPE.md`, `FEATURE_MAP.md`, `VERIFICATION.md` e `HANDOFF.md` (estes três últimos em `docs/analytics/`).

## Contrato

Entregar uma pergunta em português → consulta SQL local segura → resultado verificável → interpretação e revisão → exibição no Control Plane. Priorizar utilidade analítica simples. O MVP usa templates parametrizados, não SQL livre gerado por LLM. Não alterar o funcionamento do pipeline de DS existente.

**Limites:** dados sintéticos, serviços locais, zero API paga, sem publicação externa. Dependências locais estritamente necessárias podem ser propostas/utilizadas conforme a autorização da sessão; não alterar configurações globais, infraestrutura compartilhada nem apagar volumes existentes. Não fazer commit, push, PR ou alterações no histórico. Se Docker não estiver disponível, verificar se há PostgreSQL local autorizado; não substituir silenciosamente por SQLite nem usar banco externo.

## Etapa A — Banco e proteção (primeiro incremento)

Responsável lógico: backend/infra. Investigue antes de escolher paths; prefira `infra/` para compose/bootstrap e módulos existentes onde apropriado.

- Criar banco sintético dedicado com `sales.orders`, `sales.products`, `crm.customers` (ou nomes equivalentes documentados). Seed determinístico e fixture de aceitação de `VERIFICATION.md`.
- Criar schema de leitura autorizado com views de pedidos/produtos; restringir região SP e excluir campo sensível sintético do acesso do runtime. Não conceder acesso às tabelas base. Perfil de demo fixo no servidor. Não incluir segredo real em seed, logs ou Git; credenciais de bootstrap e runtime distintas.
- Implementar descoberta de objetos e colunas permitidos e definição mínima da métrica (receita de pedidos concluídos). Executar consulta de prova por API de serviço ou CLI, usando papel restrito.
- Criar testes de acesso positivo e negativo contra banco real. Configurar read-only, timeout (proposta: 5 s, ajustável com justificativa) e limite de linhas retornadas (proposta: 200), sem esconder truncamento.

**Gate A:** V01–V04 e V07 de `VERIFICATION.md` passam; consultas autorizadas funcionam e tentativas proibidas falham no banco. Se falhar, não avançar para exposição analítica. Entrega parcial útil: banco + conector + testes reais, sem alegar produto completo.

## Etapa B — Análise e revisão

Responsável lógico: backend/LangGraph. Reutilizar estrutura de grafos, serviços, schemas e eventos; verificar contratos antes de editar.

- Adicionar modo Analytics separado, com entrada de pergunta em português e validação dos parâmetros. Três intenções: receita mensal, receita por produto em um mês e comparação de receita entre dois meses. Sem data ou métrica ambígua: pedir esclarecimento ou rejeitar de forma explícita. Não assumir automaticamente o período atual.
- Resolver intenção por regras/templates; opcionalmente classificador Ollama apenas se não comprometer a entrega. Executar apenas templates conhecidos, com parâmetros vinculados e IDs permitidos. Consultas realizadas pelo backend, não pelo navegador.
- Registrar a consulta efetivamente executada, escopo, fontes, metadados, resultado e estado de revisão. Não gerar narrativa ou resultados em caso de erro, falta de autorização ou verificação inconclusiva.
- Calcular comparação percentual com denominador do mês anterior; quando zero, não dividir, sinalizar comparação percentual indisponível. Distinguir zero, ausência de dados e acesso restrito, sem revelar existência de registros fora do escopo.
- Revisor separado do cálculo/narração: verificar intenção/template, métrica/período, identidade efetiva, consistência aritmética e afirmações numéricas. Não declarar causalidade a partir de agregados. Não alegar que revisão garante correção universal.
- Emitir eventos tipados ou estender os existentes com decisão e evidência reais; nunca sintetizar aprovação de acesso. Sem dados sensíveis no estado, eventos, artefatos, erros ou logs.

**Gate B:** V05–V08 passam, além dos gates anteriores. Demo por API/CLI é aceitável como checkpoint, mas ainda não é a entrega final.

## Etapa C — Control Plane e entrega

Responsável lógico: frontend após definição do contrato backend; pode preparar UI em paralelo com trabalho independente desde que o contrato esteja fixado.

- Adicionar entrada Analytics sem remover os modos existentes. Exibir status, pergunta, escopo/perfil efetivo, fontes, SQL e parâmetros seguros, resultado tabular, gráfico (série temporal ou barras), revisão e erro/limitações.
- Exibir somente informações recebidas e autorizadas pelo backend; não simular resultado e não implementar autorização no cliente.
- Manter histórico/replay compatíveis com contrato existente; se persistência de novos artefatos exigir ajuste pequeno, fazê-lo sem migrar RunStore. Mostrar explicitamente o que não está disponível em runs anteriores.
- Percorrer a feature na UI real e verificar os fluxos antigos. Atualizar feature map com status e evidência, registrar handoff e sugerir commit (sem executar).

**Gate C:** V09–V11 passam e nenhum gate anterior regrediu. Se UI estiver bloqueada, registrar entrega parcial de backend, não concluir a task.

## Critérios de aceitação congelados

| ID | Critério | Prova |
| --- | --- | --- |
| AC01 | Base de demo reproduzível e acesso runtime de privilégio mínimo | V01–V04 |
| AC02 | Três intenções suportadas retornam valores esperados da fixture real | V05 |
| AC03 | Intenções inválidas/ambíguas, falta de dados e falhas não geram números inventados | V06–V07 |
| AC04 | Acesso proibido e tentativas de escrita bloqueados fora do prompt | V03–V04 |
| AC05 | Resultados e revisão rastreáveis, sem alegações causais e sem vazamento | V08 |
| AC06 | Fluxo real acessível no Control Plane com gráfico/tabela | V09 |
| AC07 | Fluxos anteriores e histórico/replay compatíveis | V10 |
| AC08 | Entrega reproduzível, evidências e handoff disponíveis | V11 |

Critérios críticos devem ser materializados em testes antes da implementação correspondente, usando a fixture de referência. O implementador não pode alterar expectativas para acomodar o próprio código. Se houver conflito real, parar, registrar e solicitar decisão humana sobre o contrato.

## Fora de escopo

Unity Catalog/Unity Gateway, Databricks/Federation, Genie/MCP, Text-to-SQL aberto, migração de RunStore, auth corporativa, multi-tenancy, MLflow, treinamento de ML, checkpointing LangGraph, novos orquestradores e automações genéricas. Não antecipar essas integrações com abstrações extensas; basta isolar o acesso a dados de modo que possa ser substituído posteriormente.

## Definition of Done

AC01–AC08 comprovados, evidências vinculadas ao estado de código, testes reais de permissão e smoke test da UI, revisão adversarial sem findings críticos/altos não resolvidos, ausência de regressões bloqueantes e aprovação humana. `READY_FOR_REVIEW` é o máximo que o agente pode declarar sozinho. `DONE` só depois do aceite humano. Uma sessão independente (Claude/Codex ou reviewer existente) pode revisar o diff e os testes, sem herdar o parecer do implementador como prova; se indisponível, registrar revisão pendente.
