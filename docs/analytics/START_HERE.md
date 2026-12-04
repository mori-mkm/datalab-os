# DataLab OS — início da sprint Analytics MVP

**Versão:** 1.0 · 04/12/2026  
**Situação:** proposta para aprovação humana; nenhuma implementação ou validação local realizada.

## Objetivo
Entregar uma primeira experiência útil para um analista: perguntas de negócio sobre uma base SQL local, consultas somente leitura, resultados verificáveis, gráfico simples e evidência de acesso. Reaproveitar o DataLab OS existente, sem substituir seu pipeline de Data Science.

## Leitura sob demanda

| Arquivo | Quando ler |
| --- | --- |
| `docs/analytics/PRODUCT_SCOPE.md` | Antes de decidir escopo ou arquitetura |
| `tasks/ANALYTICS-001.md` | Contrato da sprint e ordem de execução |
| `docs/analytics/FEATURE_MAP.md` | Para localizar e exercitar funcionalidades |
| `docs/analytics/VERIFICATION.md` | Antes de implementar critérios críticos e antes de entregar |
| `docs/analytics/HANDOFF.md` | Na abertura, encerramento ou retomada de uma sessão |

Leia também as instruções existentes do repositório (`CLAUDE.md`, regras aplicáveis e `docs/agents/TEAM_ORCHESTRATION.md` quando pertinente). Se usar Codex, confira as instruções `AGENTS.md` aplicáveis. Não sobrescreva esses arquivos nem crie regras duplicadas. Não confunda agentes de desenvolvimento com agentes que executam análises no produto.

## Execução rápida (Fast Lane)

1. Inspecionar somente arquivos, Git e testes relevantes. Confirmar o ambiente real e registrar baseline. Se houver trabalho local de outra sessão, preservar e identificar antes de editar.
2. Confirmar o contrato da tarefa. Planejar em até seis passos; não fazer uma auditoria de todas as estratégias do guia geral.
3. Executar a etapa A, verificar e atualizar o handoff. Depois B e C, se os gates anteriores passarem.
4. Usar subagentes apenas para frentes independentes. Um responsável integra contratos compartilhados; não editar o mesmo módulo simultaneamente. Reutilizar a estrutura de especialistas existente quando útil.
5. Verificar código, banco real e experiência do usuário. Uma resposta da IA ou uma suíte verde isoladamente não comprova o produto. Revisar os casos adversariais sem modificar os critérios para fazê-los passar.
6. Entregar alterações revisáveis, evidências, pendências e próximo passo. O humano decide aceite, commit e push.

Pode prosseguir de A para B para C sem pedir aprovação a cada comando, se houver autorização explícita para a sprint e os limites forem respeitados. Pare ao encontrar mudança de escopo, conflito com invariantes, gastos, credenciais externas, ação destrutiva ou bloqueio de segurança não resolvido. Se o dia acabar, entregue a última etapa comprovada; não declare o milestone completo se faltar um gate obrigatório.

## Prompt inicial para Claude Code ou Codex

> Leia `docs/analytics/START_HERE.md` e siga as instruções aplicáveis do repositório. Autorizo a implementação local da tarefa `tasks/ANALYTICS-001.md`, dentro do escopo e dos limites nela descritos. Antes de editar, confira o estado real e estabeleça o baseline. Execute as etapas A, B e C sequencialmente, com os gates de `docs/analytics/VERIFICATION.md`, e mantenha `docs/analytics/HANDOFF.md` atualizado. Reaproveite a arquitetura atual. Não instale ferramentas de orquestração de agentes, não migre o RunStore e não integre cloud, Unity Catalog ou Unity Gateway nesta rodada. Pode usar dependências locais necessárias e Docker para a base sintética, sem gastos adicionais e sem expor serviços externamente. Não use dados reais ou segredos no código. Não faça operações que alterem o histórico do Git, commit, push, PR ou deploy. Ao terminar, entregue evidências reais, riscos e próximos passos. Se algum gate falhar, registre a falha; não a mascare.

O texto acima é uma proposta de autorização: só passa a valer quando o usuário efetivamente o enviar. A simples presença destes documentos não autoriza executar comandos nem ampliar permissões.

## Origem e manutenção

Adaptado do *Guia de avaliação de engenharia com agentes*, v1.0 (02/12/2026): contexto seletivo, feature map, verificação real, recall/checkpoint, revisão proporcional e piloto. Não exige instalação de pstack, Benny, Cursor Team Kit ou Noodle. Não executa a matriz completa de avaliação. Atualize os mapas e o procedimento apenas quando a funcionalidade ou sua forma de verificação mudar.
