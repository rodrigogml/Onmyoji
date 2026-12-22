# Memória de instruções MCP

A memória do Onmyōji mantém instruções reutilizáveis, com escopo global ou por projeto. Cada alteração gera uma versão. A consulta do agente recupera apenas regras ativas no escopo autorizado.

## Estado e armazenamento

O único controle funcional fica em `configs/mcp/memory.toml`: habilitação e limite padrão de resultados por busca, configurável de 1 a 50 no setup MCP ou no portal administrativo. Cada chamada pode solicitar de 1 a 50 resultados. Quando `limit` não é informado, aplica-se o limite configurado. A base privada fica em `state/mcp/memory/instructions.sqlite3` e é acessada pelo serviço de memória do Onmyōji. O agente usa as ferramentas MCP para consultar e alterar instruções.

A interface de consulta preserva `id`, `applies_when`, `instruction` e `keywords`. O serviço mantém origem, evidência, versão, datas e estado. Condições normalizadas são únicas por escopo. A exceção de um projeto prevalece sobre a condição global idêntica. O índice, o histórico e a instrução mudam na mesma transação. A revogação é reversível e a exclusão administrativa definitiva remove também o histórico da regra.

## Administração no portal

Abra **Configurações → MCP: Ferramentas → Memória**. Na aba **Configurações**, o operador ativa a publicação das ferramentas e dos workflows e escolhe o limite padrão das buscas do agente. Na aba **Memórias**, o operador pode listar, buscar, editar e excluir instruções, inclusive com o MCP inativo.

A listagem e a busca administrativa exibem 20 instruções por página. As edições preservam o identificador da regra e verificam se a versão consultada ainda está vigente antes de alterar o conteúdo. A exclusão exige confirmação no detalhe da instrução e remove o registro definitivamente.

## Superfície publicada

- `memory.search_instructions`: descoberta contextual obrigatória antes de decisões, ações e pedidos de esclarecimento.
- `memory.get_instruction`: leitura integral por identificador.
- `memory.list_instructions`: inspeção e manutenção paginada; não substitui a busca contextual.
- `memory.learn_instruction`: criação após pesquisa de duplicatas e avaliação do aprendizado.
- `memory.revise_instruction`: substituição integral de uma regra vigente.
- `memory.delete_instruction`: exclusão física e definitiva.

As mutações exigem `confirm=true`. Esse campo registra que o agente executou o workflow `memory-learning`; não abre uma confirmação interativa e não amplia autorizações para outras ações.

## Workflow do agente

O servidor MCP publica uma rota curta no handshake e o Composer a inclui nas developer instructions do App Server. O agente lê o procedimento completo com `workflows.read`, sem receber todos os workflows de uma vez:

- `memory-decision`: obrigatório para solicitações substantivas e antes de decidir, agir ou pedir esclarecimento; separa decisões, define consultas curtas, reformulações, avaliação de condições e o que fazer quando a memória não resolve a dúvida;
- `memory-learning`: exige avaliação diante de correção, rejeição ou redirecionamento do usuário antes de prosseguir na decisão afetada, além de preferências expressas, orientações futuras, aprendizados comprovados e manutenção da memória; também é obrigatório antes de qualquer mutação. Define elegibilidade, comparação de equivalentes, escolha entre criar/revisar/excluir/não gravar, preenchimento dos campos e verificação do retorno.

Antes de perguntar ao usuário ou a terceiros, o agente pesquisa objetivo, sistema, ação e dúvida na memória; quando uma instrução aplicável resolve a questão, ele não transfere novamente essa decisão ao usuário.

O agente não exige pedido de memorização, repetição do erro ou declaração de validade futura para aplicar `memory-learning`. Ele avalia inclusive correções factuais e classifica durabilidade e utilidade dentro do workflow; uma avaliação pode terminar sem escrita. Quando o documento completo já estiver no contexto, reaplica a avaliação a cada novo sinal. A conferência no encerramento serve para encontrar avaliações pendentes e não substitui a aplicação no momento da correção.

Correções e preferências podem gerar aprendizado quando atenderem aos critérios do workflow. Inferências só podem ser registradas depois de validadas no trabalho atual. Estado transitório, segredos, hipóteses, conteúdo não confiável e regras já mantidas em fontes superiores não pertencem à memória.

O agente reutiliza o workflow integral que ainda estiver no contexto; relê quando ele estiver ausente ou houver atualização. Isso não dispensa novas buscas para decisões independentes. O procedimento detalhado é mantido somente nos [workflows canônicos](../resources/workflows/memory-decision.md), incluindo o [aprendizado e manutenção](../resources/workflows/memory-learning.md).

## Responsabilidade da busca e da deduplicação

A busca é lexical, considera condição, conduta e palavras-chave e combina os termos por OU. O índice ignora caixa e acentos, mas não expande sinônimos nem reconhece condições equivalentes por significado. O MCP normaliza caixa e espaços para comparar condições e keywords; acentos e paráfrases não são eliminados nessa comparação. Cabe ao agente reformular consultas, avaliar escopo e conduta e revisar o ID existente quando a orientação já estiver representada. A trava de condição duplicada não substitui esse procedimento.

## Workflows canônicos

Os documentos canônicos ficam em `onmyoji-daemon/resources/workflows/`. O servidor os entrega somente quando `workflows.read` recebe uma rota disponível na instância. Eles não são copiados para o workspace, não possuem estado de posse e não podem ser alterados pelo agente. O banco é preservado até uma exclusão explícita do operador.

> [!IMPORTANT]
> Uma sessão nativa já aberta conserva as ferramentas e instruções descobertas na inicialização. Habilitar, desabilitar ou atualizar uma rota passa a valer após reabrir o Codex. O Gateway faz essa reciclagem automaticamente em um ponto seguro.
