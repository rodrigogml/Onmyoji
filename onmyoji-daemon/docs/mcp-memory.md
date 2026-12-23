# Memória e aprendizado de conversas

O Onmyōji mantém instruções reutilizáveis globais e de projeto. O agente consulta regras ativas. O Gateway analisa as entradas autorizadas em uma execução independente, sem ferramentas e com uma saída estruturada de propostas. Esse processo atualiza um catálogo de regras. Os pesos do modelo permanecem iguais.

## Atualização e armazenamento

Após uma atualização manual do código, abra **Configurações → MCP → Memória** no painel Web. Se o banco for antigo, todas as abas dão acesso a **Revisar migração**. Confira a contagem das instruções e o estado do daemon. Cancele com **Esc** ou **Cancelar** para manter tudo como está.

Se o daemon estiver ativo, termine as tarefas, garanta o acesso ao painel local e confirme **Parar, migrar e retomar**. A parada pode suspender o acesso remoto. A retomada exige que a migração tenha sido validada. Se o daemon já estiver parado ou ausente, **Migrar memória** mantém essa condição. Se o banco ou o processo mudar depois da prévia, atualize a página antes de confirmar novamente.

O assistente continua trabalhando se você sair da página. Volte a **Memória** para ver o resultado. Em caso de falha após a parada, confira o aviso e o estado em **Serviços → Daemon**. Resolva a pendência e valide o banco antes de iniciar o daemon. Se a migração já foi validada e só a retomada falhou, basta verificar a partida do daemon.

A [migração](../../docs/state-layout.md) verifica a base, cria um backup do formato anterior e preserva os identificadores e textos. As instruções antigas ficam disponíveis como regras globais de origem legada.

A aba **Configurações** de **MCP → Memória** controla a habilitação e o limite padrão de 1 a 50 resultados. Desativar a memória geral invalida a geração de captura. A reativação começa com novas entradas. A política de aprendizado, a fila, as métricas e as sugestões ficam na base do Gateway. As regras, versões e recibos de aplicação ficam em `state/mcp/memory/instructions.sqlite3`.

A interface de consulta preserva `id`, `applies_when`, `instruction` e `keywords`. O serviço mantém origem, evidência, versão, datas e estado. Condições normalizadas são únicas por escopo. A exceção de um projeto prevalece sobre a condição global idêntica. O índice textual, a invalidação do vetor anterior, o histórico e a instrução mudam na mesma transação. A revogação é reversível e a exclusão administrativa definitiva remove também o histórico da regra.

## Modos e disparos

Em **Memória → Aprendizado**, selecione o padrão da instância e, se necessário, uma exceção por projeto. A escolha da conversa prevalece sobre ambos. Na Web o controle fica no menu da conversa e, por padrão, junto ao seletor do modelo. É possível escolher o modo antes do primeiro envio. No Telegram o proprietário usa **/config → Aprendizado** na conversa privada.

| Modo | Quando a conversa entra na análise | Consulta de regras |
| --- | --- | --- |
| Automático | Após 30 minutos de pausa, dez turnos concluídos ou arquivamento com o gatilho ativo. A pausa também pode ser de 10 ou 60 minutos. | Sim |
| Manual | Somente a pedido do operador. Arquivar preserva a escolha. | Sim |
| Desligado | Descarta a fila e as propostas pendentes da conversa. | Sim |
| Isolado | Descarta pendências e começa um contexto limpo ao entrar e sair. Aguarde o término de uma atividade em curso. | Não |

A configuração inicial usa o modo Automático com revisão obrigatória. Em Automático ou Manual é possível antecipar a análise e selecionar mensagens elegíveis anteriores à atualização. As escolhas antigas aparecem por data, com até 100 opções na Web e oito no Telegram. Uma mensagem enviada com o aprendizado desligado ou isolado fica fora da seleção, inclusive após reativação. Uma ramificação herda o modo sem repetir o aprendizado do histórico copiado.

## Processamento e revisão

O Gateway exige aceite e término bem-sucedido. Usa o texto do operador Web ou proprietário no Telegram privado, a resposta final como contexto e uma seleção de regras aplicáveis. A análise automática pode usar duas entradas anteriores da última hora apenas como contexto. Uma evidência precisa ser um trecho literal de entrada nova. Grupos, notificações, eventos, contexto de terceiros, ferramentas e arquivos enviados ficam fora da coleta.

> [!IMPORTANT]
> Tanto o diálogo quanto a fila de aprendizado enviam ao modelo auxiliar o texto elegível sem mascarar valores nem rejeitar mensagens pelo conteúdo. E-mails, caminhos, identificadores e credenciais podem constar nas propostas, nas evidências e nas versões gravadas. O acesso continua limitado ao operador e aos escopos autorizados. Use o modo **Isolado** para excluir uma conversa do aprendizado e da consulta de regras.

Somente notas de voz com transcrição disponível podem contribuir. Elas exigem revisão. A fila mantém o texto da transcrição até a conclusão, o descarte ou a limpeza de retenção de sete dias. A mesma retenção limita o conteúdo disponível no Telegram. O histórico Web continua sujeito à política do próprio canal. Uma proposta conserva um trecho de evidência até a decisão. A aprovação inclui o trecho no histórico da instrução. O descarte elimina o corpo da proposta.

A chamada usa o modelo auxiliar disponível do catálogo do Codex e depende do App Server. O trabalho é dividido em lotes de até 24 entradas e 64 mil caracteres de mensagens novas. A fila recupera reservas interrompidas, tenta até três vezes em caso de erro e revalida a autorização antes de publicar. Recibos impedem duplicar uma aplicação após queda entre os dois bancos.

Em **Memória → Aprendizado** confira evidência, justificativa, escopo e conteúdo. Aprove, ajuste o conteúdo ou rejeite. A publicação automática opcional exige uma criação explícita de projeto, sem conflito detectado, com a orientação completa na fala do operador. Alterações, revogações, regras globais, análises manuais e casos duvidosos exigem revisão. Uma edição concorrente invalida uma proposta sobre a versão substituída. Desligar a captura preserva as regras já aprovadas.

## Consulta e administração

O [workflow de consulta](../resources/workflows/memory-decision.md) orienta o uso de `memory.search_instructions`, `memory.get_instruction` e `memory.list_instructions`. O agente recebe somente os campos de consulta. O Gateway valida o turno e o escopo antes e depois da leitura. Clientes nativos sem vínculo de projeto veem as globais. Reabra sessões nativas após atualizar o catálogo de ferramentas.

A busca textual combina os termos por OU no índice FTS5 e tolera diferenças de caixa e acentuação. A comparação de condições normaliza caixa e espaços. Uma paráfrase pode precisar de revisão humana.

A aba **Memórias** permite consultar, criar, editar, mudar o escopo, desativar, restaurar e excluir instruções mesmo com o MCP desativado. O catálogo mostra 20 registros por página. A busca mostra as ativas. Limpe o filtro para incluir as desativadas. O histórico mostra dez versões por página. Cada restauração repõe conteúdo, estado e escopo em uma nova versão. A exclusão definitiva requer confirmação e remove o histórico associado.

## Ensino por diálogo

No menu **Aprendizado** da Web, **Aprender com esta conversa** leva o histórico ao agente de memória. **Ensinar uma nova orientação** inicia um diálogo privado sem importar o histórico. Ambos funcionam mesmo durante uma tarefa do agente principal. Para começar fora de uma conversa, abra **Configurações → MCP: Ferramentas → Memória → Assistente** e confira o escopo. Na aba **Aprendizado** também é possível levar uma sugestão pendente ao assistente, revisar a redação e tomar a decisão ali.

| Intenção | O que acontece |
| --- | --- |
| Ensinar, corrigir ou esquecer | O assistente consulta regras pertinentes e prepara uma proposta. Esquecer significa desativar. |
| Analisar conversa completa ou desde a última análise | O agente lê os textos elegíveis, compara com regras existentes e discute possíveis aprendizados. O operador decide o que gravar. |
| Selecionar mensagens | O ícone de memória de uma mensagem inicia a seleção. O operador pode combinar mensagens e pedir uma análise ou orientar o agente. |
| Fila de aprendizado → Analisar pendências agora | A fila recebe prioridade sobre o aprendizado automático. Aguarda a conversa ficar livre. A proposta exige revisão e a análise pode terminar sem sugestões. |
| Testar memória | A simulação discute quais regras se aplicariam. O pedido simulado não é executado. |
| Revisar o catálogo | O diagnóstico percorre regras ativas em lotes, informa a cobertura e aponta possíveis conflitos. Uma nova mensagem pode pedir uma correção. |

O MCP e o App Server precisam estar habilitados para o diálogo. Em **Configurações**, o modelo auxiliar vazio usa a seleção automática do catálogo do Codex. Um identificador explícito indisponível gera aviso antes da execução. O vínculo opcional com um proprietário do Telegram permite que ele selecione um projeto no privado. Veja [Telegram](Telegram.md). O modo **Desligado** admite uma orientação digitada diretamente, sem importar mensagens. **Isolado** bloqueia o diálogo na conversa e invalida o vínculo anterior. Mensagens capturadas fora da política permitida não ficam disponíveis ao reativar o aprendizado.

> [!IMPORTANT]
> Uma única proposta pode ser aprovada com “pode salvar assim”. Para várias, confira todas e use o botão ou peça para manter somente as desejadas. Áudio transcrito pode compor o pedido, mas a confirmação precisa ser escrita diretamente ou feita pelo botão. O usuário pode descartar a proposta, desfazer uma gravação por uma nova versão ou excluir apenas o diálogo. A exclusão definitiva de uma regra continua no catálogo administrativo.

### Contrato e recuperação

Na Web, a ação `options` de `/api/conversations/learning` inclui a contagem e a última análise da conversa. A ação `messages` pagina prévias em grupos de 50, usando `before` para consultar as anteriores. A abertura de uma sessão aceita `analysis` com `full`, `since` ou `selection`. A seleção exige `message_ids`. Enviar apenas os IDs permite conversar sobre o trecho antes de pedir uma análise.

O Gateway fixa a seleção por referência e confere novamente a autorização ao ler os textos. Inclui turnos concluídos e elegíveis mesmo se já passaram pela fila. O histórico fornece contexto para a análise. Em históricos extensos, o modelo lê lotes em ordem e reutiliza uma síntese orientada a manter os valores exatos de cada instrução. Ao retomar um diálogo antigo com referências às mensagens, o Gateway descarta a síntese gerada com filtros e relê a origem na próxima interação. Se o único registro disponível contiver `[oculto]`, o operador precisa informar novamente o valor.

Somente uma leitura completa ou incremental bem-sucedida avança a posição em `gateway_checkpoints`, inclusive quando não há sugestões. A posição pertence ao proprietário, projeto, geração da conversa e período de captura. Seleções, falhas e cancelamentos preservam a posição. O processamento interativo é independente da fila de extração.

O portal autentica o principal e protege as alterações com CSRF em `/api/conversations/memory-sessions`. GET lista as sessões ou consulta uma por `id`. POST admite abertura, envio, decisão e controle do diálogo. `client_id` identifica uma tentativa e `revision` vincula a ação ao estado exibido. O cliente acompanha os estados `queued` e `processing` até a resposta, proposta, cancelamento ou falha. Atualize o diálogo se outra sessão já tiver modificado a regra. Uma aprovação válida grava imediatamente na base de instruções. A regra estará disponível na próxima consulta compatível com o escopo.

O Gateway mantém o texto e os rascunhos no próprio banco operacional, separados da inbox, sem alimentar o aprendizado automático. A sessão expira após 30 dias sem interação. As regras gravadas, versões e evidências seguem a retenção do catálogo. O modelo auxiliar recebe um histórico limitado, contexto selecionado e candidatas autorizadas. É uma execução efêmera sem ferramentas. Só o Gateway processa a confirmação e valida novamente escopo e versões. A decisão registra um recibo junto com todas as alterações, inclusive em divisões e unificações. Se a confirmação se perder, repetir o mesmo pedido recupera o resultado. A inicialização retoma interpretações interrompidas sem conceder permissão de gravação.

Na atualização, reinicie o Gateway de Conversas e o servidor Web para registrar a rota e iniciar o processamento. Os indicadores do assistente cobrem as sessões do operador e as execuções dos últimos 30 dias. O acompanhamento da fila de extração permanece em **Aprendizado → Atividade e falhas**.

> [!NOTE]
> A migração 39 do banco do Gateway cria as tabelas de diálogo antes de iniciar o assistente. Ela preserva o histórico, a fila e os diálogos que já existirem. Se uma atualização anterior registrou `no such table: memory_dialogs`, instale a versão corrigida e confira **Daemon → Serviços internos → Gateway de Conversas**. A recuperação é automática e dispensa alterações manuais no SQLite.

## Busca híbrida local

Em **MCP → Memória → Configurações**, escolha **Preparar e ativar busca híbrida**. Confirme o download de aproximadamente 135 MB de modelo e tokenizador, além das bibliotecas de CPU. A preparação valida tamanho e SHA-256 dos arquivos, executa um teste isolado de inferência e consulta e constrói os vetores das regras ativas. O estado de habilitação do MCP permanece como estava. A operação requer Python e SQLite compatíveis com extensões nativas e pacotes binários para a plataforma.

O painel mostra quantas instruções ativas têm vetor. O controle **Busca híbrida local** alterna entre busca híbrida e textual. Desativar a busca híbrida preserva os arquivos locais. **Reconstruir índice** usa o modelo instalado e mantém as configurações. **Reinstalar e ativar modelo** solicita uma nova confirmação de download. O painel só grava a ativação depois do teste do modelo e da conferência do índice.

O codificador [multilingual-e5-small](https://huggingface.co/intfloat/multilingual-e5-small) usa a [versão ONNX quantizada](https://huggingface.co/Xenova/multilingual-e5-small/tree/main/onnx) com 384 componentes. A consulta usa o prefixo `query:` e a regra recebe `passage:` com condição, instrução e termos. O modelo recebe até 512 tokens. O armazenamento e a comparação dos vetores ocorrem localmente. A extração de aprendizado continua sendo uma chamada independente ao modelo auxiliar do Codex.

A ferramenta aceita `query` para os termos e `intent` opcional para uma descrição da ação de até 240 caracteres. Na ausência de `intent`, os próprios termos alimentam o codificador. A [consulta exata por cosseno do sqlite-vec](https://alexgarcia.xyz/sqlite-vec/features/knn.html) compara vetores de regras ativas do escopo autorizado. A classificação soma `1 / (60 + posição)` nas cinco primeiras posições de cada lista (Reciprocal Rank Fusion). Empates seguem a ordem textual. Os demais resultados de texto completam o limite. Uma busca administrativa no painel continua usando FTS5 para manter a paginação determinística.

Na busca híbrida, `retrieval` retorna `hybrid` ou `lexical_fallback` quando o componente opcional falha. O catálogo textual funciona mesmo sem o modelo. Após uma edição, a próxima consulta e o ciclo de manutenção do Gateway recompõem os vetores ausentes em lotes de até 32. A gravação confere a versão vigente depois da inferência. A reconstrução integral valida o novo conjunto antes da substituição.

O [ensaio em português](../tests/test_memory_benchmark.py) inclui 20 instruções, 40 pedidos com regra e dez sem regra aplicável. A primeira consulta textual encontrou a regra correta entre as três primeiras em 37 dos 40 pedidos. A híbrida alcançou 39. Nos dez negativos, ambas devolveram candidatos. **Semelhança não indica que uma regra se aplica.** O ensaio mede recuperação em uma amostra sintética. Para repetir a validação com download em uma instância descartável, defina `ONMYOJI_TEST_VECTORS=1` no processo de teste e execute `python -B -m pytest -s onmyoji-daemon/tests/test_memory_benchmark.py` na raiz. Sem a variável, o teste de recuperação textual continua disponível.

## Consolidação e acompanhamento

O Gateway verifica novas regras aprovadas no primeiro ciclo diário a partir das 3h locais. Compara somente instruções ativas do mesmo escopo, sem reler conversas ou fazer uma nova chamada ao modelo. Propõe uma união quando condição e conduta coincidem após normalizar caixa, espaços e pontos finais e as palavras-chave combinadas cabem no limite de oito. A revisão é obrigatória. Ao aprovar, o serviço mantém o identificador mais antigo, preserva os termos e desativa a duplicata na mesma transação. Uma alteração em qualquer versão bloqueia a operação.

Em **Aprendizado → Atividade e falhas** consulte análises, sugestões aprovadas e rejeitadas, gravações automáticas, falhas, tempo médio e estimativa de tokens dos últimos 30 dias. A estimativa divide os caracteres de entrada, instruções e saída por quatro. Não inclui as chamadas que falharam antes de devolver uma resposta nem representa faturamento. A fila atual mostra entradas pendentes, em análise, expiradas e com três tentativas esgotadas. Use **Tentar análise novamente** para reenviar o lote em modo de revisão.
