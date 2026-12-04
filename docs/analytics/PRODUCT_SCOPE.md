# DataLab OS — produto e limites do Analytics MVP

**Estado:** especificação proposta; não descreve funcionalidades já implementadas.

## Problema e público

Um analista de dados precisa obter respostas rápidas a perguntas de negócio sobre bancos SQL sem escrever cada consulta do zero ou conceder acesso irrestrito a agentes. A primeira entrega deve ser útil para análise descritiva e comparações simples, não uma plataforma de MLOps.

## Experiência desejada

1. O analista abre o Control Plane, escolhe o modo Analytics e faz uma pergunta em português.
2. O backend identifica a intenção, resolve tabelas/métricas permitidas e prepara uma consulta parametrizada.
3. A consulta roda com identidade SQL de leitura restrita. A infraestrutura, e não o prompt, impõe os limites.
4. O sistema apresenta tabela, gráfico simples, cálculo e interpretação baseada em dados; mostra fontes, SQL, parâmetros não sensíveis, perfil efetivo e evidências de revisão.
5. Perguntas não suportadas, ausência de dados, falhas ou acessos proibidos são explicitados; o sistema não inventa respostas.

### Experiência de produto (ANALYTICS-002, aprovada pelo proprietário)

O Control Plane passa a ter duas experiências: **Analytics Workspace** (Ask Data, Data Explorer, Analyses, History)
como página inicial do analista, e **Operations Console** (Agent Execution, Governance, Diagnostics) preservando a
observabilidade do grafo LangGraph, eventos, artefatos e revisão. O workspace apresenta resultados como análise de
negócio (KPIs, gráfico, tabela, interpretação, limites, revisão, fontes e SQL em seções expansíveis); o console
continua servindo a demonstrações técnicas, auditoria e debugging. O frontend formata e organiza, mas não recalcula
métricas nem decide permissões; o perfil `demo_sp` continua fixo no servidor. Contrato: `tasks/ANALYTICS-002.md`.

## Base existente e restrições

Referência remota inspecionada anteriormente: `mori-mkm/datalab-os`, `main`, commit `c7610ecdb7260a83af34abc44bd4e69fb8666b73` (README/arquivos consultados). O estado local deve ser confirmado; não foi executado nesta preparação.

- Backend Python/FastAPI e LangGraph, Control Plane Next.js/React Flow e eventos SSE; `RunStore` em `run.json` + `events.jsonl`; execução atual síncrona ou em thread de background.
- Pipeline determinístico de Data Engineering, Analytics, Data Science e revisão metodológica. Ollama opcional, atualmente apenas para narração; modo demo sem alegações analíticas.
- README informa 118 testes backend e 97 frontend naquele snapshot. Não usar esses números como baseline atual sem executar.
- Preservar grafo como fonte de verdade, eventos tipados, artefatos e replay. Frontend observa e solicita operações pela API; não decide autorização nem recalcula a análise.
- Preservar os modos existentes e o estado de grafo pequeno, JSON-like; não trafegar credenciais, DataFrames ou objetos pesados no estado.

## Arquitetura da rodada 1

```text
Control Plane / pergunta
        ↓
FastAPI / modo Analytics
        ↓
LangGraph: resolver intenção → descobrir dados permitidos
        ↓
selecionar template SQL e parâmetros → executar com perfil restrito
        ↓
PostgreSQL local / views autorizadas
        ↓
análise determinística → revisão → resultado + eventos + artefatos
```

Preferir poucos nós e funções reutilizáveis; não criar um novo framework multiagente. O mapa indica responsabilidades lógicas, não uma obrigação de criar um processo/LLM para cada responsabilidade.

### Decisão: SQL local primeiro

PostgreSQL local, idealmente via Docker Compose com porta vinculada a loopback e volume dedicado, contém **dados de negócio sintéticos**. Não é o banco operacional de runs do DataLab. Conexões e credenciais ficam no backend; nenhuma credencial de proprietário/admin é entregue ao runtime. Configuração de demo sem login corporativo: perfil efetivo determinado no servidor, nunca confiando em um papel enviado pelo navegador ou pelo modelo.

Para acelerar e reduzir risco, use catálogo local mínimo das métricas e recursos aprovados, reconciliado com metadados visíveis ao papel SQL. Use templates parametrizados para três intenções em português. Não construir Text-to-SQL arbitrário nesta rodada. Um LLM local opcional pode classificar intenção e parâmetros em schema fechado; sem LLM, o modo suportado por regras continua funcional e corretamente rotulado. Não fingir que perguntas arbitrárias são suportadas.

### Segurança e fronteira de confiança

O papel de execução é não proprietário, não superuser, sem `BYPASSRLS`, sem poderes de criação/admin e sem herança/membership privilegiada. Conceder somente `CONNECT`, `USAGE` e `SELECT` no conjunto necessário de views aprovadas; sem acesso direto às tabelas base. Revisar privilégios herdados e `PUBLIC` relevantes. As views podem restringir região e remover colunas sensíveis; isso é proteção local PostgreSQL, **não Unity Catalog, nem RLS nativo se forem apenas views**. Usar transação read-only e timeout como defesa adicional. Não permitir SQL fornecido pelo usuário ou modelo no executor desta rodada; somente IDs de templates autorizados e parâmetros validados. Não confiar apenas no prefixo `SELECT`.

A configuração local com um perfil de demo não é autenticação de usuários nem isolamento entre tenants. Se o processo for compartilhado ou exposto à rede, reavaliar autenticação/identidade e fronteira de acesso antes de usar dados reais. O agente não recebe shell nem acesso a credenciais. Eventos, respostas, previews, arquivos e logs devem manter as mesmas restrições.

## Entrega mínima

- Três perguntas suportadas: receita mensal, ranking por produto e comparação entre dois meses; somente escopo autorizado.
- Catálogo de recursos/métricas, SQL e parâmetros visíveis sem segredos; tabela e pelo menos um gráfico adequado; revisão de consistência e rastreabilidade, com limites explícitos.
- Acesso restrito a uma região e exclusão de um campo sensível sintético; testes negativos conectados ao banco com o papel real de runtime.
- Compatibilidade dos fluxos atuais e documentação de execução/reprodução.

## Próximas etapas (fora do aceite da rodada 1)

| Rodada | Entrega | Pré-condição |
| --- | --- | --- |
| 2 | Mais perguntas, métricas, filtros, comparação/cohort e/ou Text-to-SQL restrito com parser, allowlist, avaliação de consultas e semântica | MVP comprovado e demanda real por consultas livres |
| 3 | Spike Unity Catalog OSS, se fizer sentido localmente; validar engine, formatos, identidade e enforcement efetivo | Definir o que será catalogado e como o acesso aos dados será realmente governado |
| 4 | Integração Databricks Unity Catalog + Unity Gateway, opcionalmente SQL MCP/Genie e Lakehouse Federation | Workspace compatível, credenciais, conectividade, recursos disponíveis e autorização de custo |
| Futuro | Auth/OIDC, múltiplos usuários, controles por identidade real, durabilidade e estatística avançada/ML | Necessidade comprovada e novo contrato |

Unity Catalog não é o banco SQL de negócio; OSS não protege automaticamente um PostgreSQL acessado diretamente. Unity Gateway é uma capacidade do ambiente Databricks, não uma peça local OSS presumida. Antes de afirmar governança UC, comprovar caminho de consulta, identidade propagada, enforcement e ausência de bypass; não expor o banco local à internet para uma demo. O custo e a disponibilidade de cada recurso precisam ser confirmados quando a integração for planejada.

## Indicadores do piloto de desenvolvimento

Registrar, sem inventar baseline, tempo decorrido por etapa, número de intervenções humanas, bloqueios, retrabalho, falhas detectadas e consumo de recursos quando observável. Não confundir velocidade de implementação com qualidade das respostas do produto.
