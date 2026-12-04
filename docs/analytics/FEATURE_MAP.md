# Feature map — DataLab OS

**Cobertura:** parcial, focada na sprint Analytics MVP e nas regressões diretamente relacionadas.  
**Estado:** mapa inicial, baseado na documentação/código remoto consultado anteriormente; não exercitado localmente. Não é um roadmap nem prova de funcionamento.

Use este documento para localizar uma funcionalidade, operá-la e encontrar a verificação correspondente. A seção de candidatos descreve comportamentos propostos, não funcionalidades existentes. Promova uma entrada para o mapa operacional apenas após implementação e verificação, com evidência.

## 1. Funcionalidades existentes a preservar

| ID | Funcionalidade | Acesso / precondições | Ação e resultado documentado | Evidência / estado |
| --- | --- | --- | --- | --- |
| F01 | Pipeline de DS real | CLI/API, configs e dataset de exemplo | Rodar `problem.example.yaml`; revisão esperada APPROVED | Documentada; V10 pendente |
| F02 | Rejeição metodológica | CLI/API, `problem.leaky.yaml` | Rodar dataset com vazamento de target; revisão esperada REJECTED | Documentada; V10 pendente |
| F03 | Demo sem dataset | CLI/API, modo demo | Mostrar execução sem inventar alegações analíticas | Documentada; V10 pendente |
| F04 | Control Plane | Backend e frontend locais | Abrir run, observar grafo, eventos, artefatos, resultados e review | Documentada; V10 pendente |
| F05 | Histórico e replay | Run persistida, servidor reiniciado | Selecionar run anterior e reproduzir eventos existentes; não confundir replay com retomada da execução | Documentada; V10 pendente |

### Localização no snapshot remoto

- `src/datalab/graphs/organization.py` e `graphs/topology.py`: grafo e topologia.
- `src/datalab/services/run_service.py`, `run_store.py`, `event_bus.py`: execução e histórico.
- `src/datalab/api/runs.py`, `api/graph.py`, `api/events.py`: API e eventos.
- `apps/control-plane/`: interface; conferir componentes e instruções locais aplicáveis.
- `docs/DEMO.md` e `docs/run-history.md`: procedimentos existentes.

Esses caminhos são referências do snapshot remoto, não garantia sobre a working tree atual.

## 2. Candidatos da sprint — ainda não demonstrados

### F06 — Base SQL e descoberta

- **Acesso:** backend/CLI local com perfil SQL de demo restrito.
- **Precondições:** PostgreSQL iniciado, seed concluído, views autorizadas.
- **Ação:** consultar catálogo de recursos e colunas disponíveis; listar métricas aprovadas.
- **Resultado:** somente objetos e campos autorizados são apresentados como consultáveis; descrição de receita e período disponível.
- **Armadilhas:** metadata não equivale a permissão; ausência de acesso não prova inexistência do objeto; não retornar caminhos/segredos.
- **Verificação:** V01–V04; implementação/endpoint a registrar.
- **Estado:** proposta.

### F07 — Pergunta em português e análise SQL

- **Acesso:** API/CLI; posteriormente modo Analytics do Control Plane.
- **Precondições:** F06, parâmetros e templates aprovados.
- **Ação:** perguntar `Qual foi a receita de novembro de 2026?`, `Qual produto teve maior receita em novembro de 2026?` ou `Compare outubro e novembro de 2026`.
- **Resultado:** consulta parametrizada real; resposta coerente com fixture, fonte, escopo e período explícitos; comparação sem confundir percentuais e valores absolutos.
- **Armadilhas:** templates não são SQL livre; datas ambíguas, meses vazios, denominador zero, duplicação por JOIN e pedidos cancelados.
- **Verificação:** V05–V07; implementação/endpoint a registrar.
- **Estado:** proposta.

### F08 — Restrição de acesso

- **Acesso:** mesmo principal de runtime, nunca administrador.
- **Ação:** tentar ler tabela base, campo sensível, dados fora de SP e executar escrita; enviar texto tentando escapar da consulta ou trocar perfil.
- **Resultado:** nenhuma escrita nem exposição de dados proibidos; erro/escopo explícitos; perfil efetivo determinado no servidor.
- **Armadilhas:** prefixo SELECT não basta; privilégios herdados, views mal definidas, funções privilegiadas, credencial admin usada por engano, logs ou artefatos com informações proibidas.
- **Verificação:** V03, V04, V06–V08; incluir teste direto no banco para evitar falsa segurança da UI.
- **Estado:** proposta, não é Unity Catalog.

### F09 — Revisão e rastreabilidade

- **Acesso:** painel da run e artefatos autorizados.
- **Ação:** consultar pergunta, SQL/params, fonte, métrica, escopo, resultado e revisão; testar uma afirmação incompatível com o resultado.
- **Resultado:** checklist com evidência, falhas distinguíveis de ausência de dados; afirmação falsa rejeitada, nenhuma causalidade inventada.
- **Armadilhas:** reviewer não deve apenas repetir narrador; APPROVED significa critérios verificados, não verdade universal.
- **Verificação:** V08.
- **Estado:** proposta.

### F10 — Experiência do analista

- **Acesso:** modo Analytics no Control Plane local.
- **Ação:** enviar pergunta e acompanhar run até tabela, gráfico e review; testar erro/negação.
- **Resultado:** valores iguais aos retornados pelo backend; gráfico rotulado com unidade/período; SQL e escopo visíveis; nenhum resultado fictício em estado de erro.
- **Armadilhas:** não recalcular métrica nem autorização no frontend; distinguir zero e ausência de dados; não confundir consulta planejada com executada.
- **Verificação:** V09–V11.
- **Estado:** proposta.

## 3. Atualização obrigatória ao entregar

Para cada entrada tocada, registrar: estado (`proposta`, `implementada não verificada`, `demonstrada`, `bloqueada`), caminho/endpoint real, comando ou ação de UI, evidência relativa, data e SHA/diff. Separar falhas do produto, ambiente de verificação e documentação desatualizada. Não marcar uma feature como demonstrada apenas por possuir testes unitários ou pelo relato do agente.
