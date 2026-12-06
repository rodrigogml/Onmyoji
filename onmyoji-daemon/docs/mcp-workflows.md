# Workflows no MCP interno

O módulo `workflows` entrega procedimentos operacionais dos serviços MCP. As instruções de roteamento indicam quando ler cada documento. O agente obtém seu conteúdo com `workflows.read` diretamente do servidor MCP.

## Configuração e publicação

O módulo usa a configuração dos serviços MCP. O roteiro de MiniApps está sempre no catálogo, inclusive quando a memória está desabilitada. O diagnóstico do módulo `mini_apps` indica se a instância consegue executar a publicação.

Os documentos canônicos ficam em `onmyoji-daemon/resources/workflows/`. O catálogo interno associa cada identificador ao documento e ao gatilho de uso; a chamada aceita somente os identificadores publicados, sem permitir caminhos arbitrários.

| Identificador | Quando fica disponível | Quando ler |
| --- | --- | --- |
| `miniapps-operations` | Disponível no MCP interno. | Ao receber um pedido para criar, alterar ou publicar um MiniApp do Shikigami. |
| `memory-decision` | Memória habilitada. | Antes de responder a uma solicitação substantiva, decidir, planejar, agir ou perguntar ao usuário ou a terceiros. |
| `memory-learning` | Memória habilitada. | Diante de correção, rejeição ou redirecionamento do usuário, antes de prosseguir na decisão afetada; também diante de preferência expressa, orientação futura, aprendizado comprovado ou pedido de manutenção, e antes de qualquer mutação de memória. |
| `data-tables-schema-authoring` | Autoria de schemas Data Tables habilitada no setup. | Antes de criar ou alterar schemas destinados especificamente ao serviço MCP `data_tables`. |
| `email-operations` | Há conta de E-mail habilitada e elegível para publicação. | Antes de consultar, organizar ou enviar mensagens com `email.*`. |

## Ferramenta e uso

`workflows.read` recebe `id` e retorna `id`, `module` e `content`. Para ler o roteiro de MiniApps, envie o identificador abaixo.

```json
{"id":"miniapps-operations"}
```

O schema da ferramenta enumera os identificadores disponíveis na instância. Ao ocorrer um gatilho, o agente deve ler o documento completo, caso ainda não esteja no contexto atual, e seguir suas etapas antes de continuar.

Para `memory-learning`, a decisão sobre gravar pertence à avaliação do workflow. O agente não pode dispensar sua aplicação por julgar antecipadamente uma correção pontual, nem exigir pedido de memorização ou repetição do erro. Cada novo sinal exige uma nova avaliação, reutilizando o documento completo que ainda estiver no contexto; a avaliação pode concluir sem escrita.

As rotas são publicadas nas instruções do servidor MCP e incorporadas à composição centralizada de developer instructions. O procedimento completo permanece no servidor e é lido somente quando necessário. Veja [Developer instructions](../../docs/developer-instructions.md) para a composição compartilhada entre CLI, console e Gateway.
