# Memória e aprendizado de conversas

O Onmyōji mantém instruções reutilizáveis globais e de projeto. O agente consulta regras ativas. O Gateway analisa as entradas autorizadas em uma execução independente, sem ferramentas e com uma saída estruturada de propostas. Esse processo atualiza um catálogo de regras. Os pesos do modelo permanecem iguais.

## Atualização e armazenamento

Com o daemon parado, execute o setup da versão publicada. A [migração](../../docs/state-layout.md) verifica a base, cria um backup do formato anterior e preserva os identificadores e textos. As instruções antigas ficam disponíveis como regras globais de origem legada.

O setup e a aba **Configurações** de **MCP → Memória** controlam a habilitação e o limite padrão de 1 a 50 resultados. Desativar a memória geral invalida a geração de captura. A reativação começa com novas entradas. A política de aprendizado, a fila, as métricas e as sugestões ficam na base do Gateway. As regras, versões e recibos de aplicação ficam em `state/mcp/memory/instructions.sqlite3`.

A interface de consulta preserva `id`, `applies_when`, `instruction` e `keywords`. O serviço mantém origem, evidência, versão, datas e estado. Condições normalizadas são únicas por escopo. A exceção de um projeto prevalece sobre a condição global idêntica. O índice, o histórico e a instrução mudam na mesma transação. A revogação é reversível e a exclusão administrativa definitiva remove também o histórico da regra.

## Modos e disparos

Em **Memória → Aprendizado**, selecione o padrão da instância e, se necessário, uma exceção por projeto. A escolha da conversa prevalece sobre ambos. Na Web o controle fica no menu da conversa e, por padrão, junto ao seletor do modelo. É possível escolher o modo antes do primeiro envio. No Telegram o proprietário usa **/config → Aprendizado** na conversa privada.

| Modo | Quando a conversa entra na análise | Consulta de regras |
| --- | --- | --- |
| Automático | Após 30 minutos de pausa, dez turnos concluídos ou arquivamento com o gatilho ativo. A pausa também pode ser de 10 ou 60 minutos. | Sim |
| Manual | Somente por **Analisar agora**. Arquivar preserva a escolha. | Sim |
| Desligado | Descarta a fila e as propostas pendentes da conversa. | Sim |
| Isolado | Descarta pendências e começa um contexto limpo ao entrar e sair. Aguarde o término de uma atividade em curso. | Não |

A configuração inicial usa o modo Automático com revisão obrigatória. Em Automático ou Manual é possível antecipar a análise e selecionar mensagens elegíveis anteriores à atualização. As escolhas antigas aparecem por data, com até 100 opções na Web e oito no Telegram. Uma mensagem enviada com o aprendizado desligado ou isolado fica fora da seleção, inclusive após reativação. Uma ramificação herda o modo sem repetir o aprendizado do histórico copiado.

## Processamento e revisão

O Gateway exige aceite e término bem-sucedido. Usa o texto do operador Web ou proprietário no Telegram privado, a resposta final como contexto e uma seleção de regras aplicáveis. A análise automática pode usar duas entradas anteriores da última hora apenas como contexto. Uma evidência precisa ser um trecho literal de entrada nova. Grupos, notificações, eventos, contexto de terceiros, ferramentas e arquivos enviados ficam fora da coleta. Os filtros de padrões sensíveis reduzem o risco, mas não identificam todo dado confidencial. Use Isolado para conversas privadas.

Somente notas de voz com transcrição disponível podem contribuir. Elas exigem revisão. A fila mantém o texto da transcrição até a conclusão, o descarte ou a limpeza de retenção de sete dias. A mesma retenção limita o conteúdo disponível no Telegram. O histórico Web continua sujeito à política do próprio canal. Uma proposta conserva um trecho de evidência até a decisão. A aprovação inclui o trecho no histórico da instrução. O descarte elimina o corpo da proposta.

A chamada usa o modelo auxiliar disponível do catálogo do Codex e depende do App Server. O trabalho é dividido em lotes de até 24 entradas e 64 mil caracteres de mensagens novas. A fila recupera reservas interrompidas, tenta até três vezes em caso de erro e revalida a autorização antes de publicar. Recibos impedem duplicar uma aplicação após queda entre os dois bancos.

Em **Memória → Aprendizado** confira evidência, justificativa, escopo e conteúdo. Aprove, ajuste o conteúdo ou rejeite. A publicação automática opcional exige uma criação explícita de projeto, sem conflito detectado, com a orientação completa na fala do operador. Alterações, revogações, regras globais, análises manuais e casos duvidosos exigem revisão. Uma edição concorrente invalida uma proposta sobre a versão substituída. Desligar a captura preserva as regras já aprovadas.

## Consulta e administração

O [workflow de consulta](../resources/workflows/memory-decision.md) orienta o uso de `memory.search_instructions`, `memory.get_instruction` e `memory.list_instructions`. O agente recebe somente os campos de consulta. O Gateway valida o turno e o escopo antes e depois da leitura. Clientes nativos sem vínculo de projeto veem as globais. Reabra sessões nativas após atualizar o catálogo de ferramentas.

A busca textual combina os termos por OU no índice FTS5 e tolera diferenças de caixa e acentuação. A comparação de condições normaliza caixa e espaços. Uma paráfrase pode precisar de revisão humana.

A aba **Memórias** permite consultar, criar, editar, mudar o escopo, desativar, restaurar e excluir instruções mesmo com o MCP desativado. O catálogo mostra 20 registros por página. A busca mostra as ativas. Limpe o filtro para incluir as desativadas. O histórico mostra dez versões por página. Cada restauração repõe conteúdo, estado e escopo em uma nova versão. A exclusão definitiva requer confirmação e remove o histórico associado.

## Consolidação e acompanhamento

O Gateway verifica novas regras aprovadas no primeiro ciclo diário a partir das 3h locais. Compara somente instruções ativas do mesmo escopo, sem reler conversas ou fazer uma nova chamada ao modelo. Propõe uma união quando condição e conduta coincidem após normalizar caixa, espaços e pontos finais e as palavras-chave combinadas cabem no limite de oito. A revisão é obrigatória. Ao aprovar, o serviço mantém o identificador mais antigo, preserva os termos e desativa a duplicata na mesma transação. Uma alteração em qualquer versão bloqueia a operação.

Em **Aprendizado → Atividade e falhas** consulte análises, sugestões aprovadas e rejeitadas, gravações automáticas, falhas, tempo médio e estimativa de tokens dos últimos 30 dias. A estimativa divide os caracteres de entrada, instruções e saída por quatro. Não inclui as chamadas que falharam antes de devolver uma resposta nem representa faturamento. A fila atual mostra entradas pendentes, em análise, expiradas e com três tentativas esgotadas. Use **Tentar análise novamente** para reenviar o lote em modo de revisão.
