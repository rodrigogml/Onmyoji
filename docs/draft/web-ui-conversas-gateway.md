# Conversas da Web UI pelo Gateway de execução

## Decisão proposta

A Web UI entra como canal nativo do Gateway de execução do Shikigami. O Gateway recebe a mensagem e os anexos, autoriza a operação, resolve a conversa e sua thread, agenda o turno no Codex App Server e publica as saídas para a Web UI. O PHP apresenta o chat e intermedeia as chamadas do navegador. A fila, o orçamento de turnos, o vínculo com o App Server e a recuperação pertencem ao Gateway.

O MVP cria conversas Web próprias de cada operador. Compartilhar o mecanismo de threads permite continuar a conversa Web após recarga ou reinício. Vincular um chat ou tópico Telegram a uma conversa Web existente exige autorização e regras de roteamento próprias. O MVP mantém as associações dos dois canais independentes.

## O que já existe

| Componente | Reutilização e trabalho necessário |
| --- | --- |
| Serviço `telegram` e Gateway de execução | O serviço reúne o polling Telegram, o ingresso de eventos e o motor de execução. O `GatewayStore.enqueue` e o escalonador já persistem itens, limitam a fila, reservam turnos por conversa e compartilham o App Server. O adaptador Web usa o mesmo store, escalonador e limites, com `origin=web`. [Registro de serviços](../../onmyoji-daemon/src/onmyoji_daemon/registry.py) · [Store](../../onmyoji-daemon/src/onmyoji_daemon/telegram_persistence.py) · [Escalonador](../../onmyoji-daemon/src/onmyoji_daemon/execution_gateway/scheduler.py) |
| Execução e recuperação | A execução correlaciona as operações com conversa, geração, thread, turno e época do processo. A preparação, a serialização e a recuperação de saídas ainda assumem Telegram em vários pontos. Separar resolução de destino, contexto, ferramentas e entrega por canal antes de despachar entradas Web. Preservar a reserva e a correlação. Validar o serviço do App Server com o receptor Telegram desligado. [Execução](../../onmyoji-daemon/src/onmyoji_daemon/execution_gateway/execution.py) · [Thread e contexto](../../onmyoji-daemon/src/onmyoji_daemon/telegram.py) · [Recuperação](../../onmyoji-daemon/src/onmyoji_daemon/execution_gateway/recovery.py) |
| Eventos do agente | O ingresso local `POST /v1/events` já entrega a Telegram ou e-mail usando a fila comum. O contrato v1 aceita nova execução quando repete um UUID e oferece acompanhamento sem consulta posterior por UUID nem histórico de mensagens. A implementação inspira o novo adaptador. O contrato de chat tem identidade, idempotência e consulta por conversa próprias. [Eventos e agendamentos](../eventos-agendamentos.md) |
| Publicação HTTP | O serviço `gateway` faz a publicação HTTP da instância. O backend de conversas fica no processo do Gateway de execução. Uma publicação HTTPS futura pode encaminhar as rotas públicas da Web UI ao PHP. [Publicação](../../onmyoji-daemon/docs/publicacao-externa.md) |

```mermaid
flowchart LR
    B[Navegador] -->|HTTPS ou loopback no piloto| P[Web UI em PHP]
    P -->|API privada autenticada| W[Adaptador Web]
    T[Telegram] --> Q[Inbox e escalonador comuns]
    E[Eventos do agente] --> Q
    W --> Q
    Q --> C[Codex App Server]
    C --> O[Saída do canal de destino]
    O --> H[Histórico e estados Web]
    H --> W
```

## Contrato do canal Web

- **Transporte e identidade.** O navegador acessa rotas JSON ou multipart do PHP na mesma origem. O PHP autentica o operador, valida sessão, origem e CSRF nas mutações, e chama uma API HTTP privada no Gateway de execução, restrita ao loopback e com credencial dedicada ao canal Web. Restringir leitura dessa credencial aos processos autorizados. O PHP encaminha a identidade autenticada e seu escopo por esse vínculo. O Gateway verifica a autorização em toda leitura ou mutação. O navegador recebe apenas identificadores públicos opacos. A prévia com senha HTTP Basic compartilhada serve ao protótipo. O piloto funcional usa operador autenticado em loopback. Acesso remoto requer HTTPS e sessão individual revogável.
- **Conversas e threads.** O Gateway cria um identificador Web opaco e registra o operador autorizado, a geração e o vínculo interno com a thread do App Server. Criar uma conversa e enviar o primeiro turno são operações distintas. As mensagens seguintes retomam o mesmo vínculo. Distinguir thread comprovadamente ausente de indisponibilidade transitória, com as regras de recuperação existentes. O cliente nunca escolhe o `threadId`, `cwd`, o processo ou o sandbox do App Server. Um eventual vínculo multicanal exige uma única reserva para a thread compartilhada e regra explícita sobre o canal de entrega de cada turno.
- **Preferências.** Título e fixação pertencem ao catálogo Web do operador. O Gateway valida o modelo e o esforço da conversa com o catálogo do Codex. O aceite de cada mensagem registra a configuração efetiva para o turno. Configuração administrativa do Shikigami permanece nas operações próprias da instância. Composição de instruções e ferramentas considera o canal e a autoridade do operador. Ferramentas de entrega Telegram continuam no contrato Telegram.
- **Aceite e reenvio.** Ao enviar, o cliente informa `client_message_id`, texto e IDs dos anexos preparados. O Gateway persiste a admissão e a chave de idempotência junto à mensagem antes de responder `202`, com o ID público e o estado. Repetir a chave com o mesmo conteúdo devolve o recibo original. Alterar o conteúdo sob a mesma chave retorna conflito. Fila cheia retorna `429` antes do aceite. Após perda de conexão, a Web UI consulta o recibo ou repete a mesma chave. Isso preserva a distinção entre operação comprovadamente pendente e execução incerta.
- **Fila e estados.** Mensagens Web seguem a fila por conversa, compartilhando a capacidade global. Telegram e Web são entradas interativas, com precedência sobre eventos e sem preempção. Validar essa política no escalonador, que hoje dá precedência ao Telegram. Começar com envio em fila. A Web UI distingue `pending`, `running`, `completed`, `failed` e `uncertain`, além de carga da fila. Fechar a aba não cancela o turno. Cancelamento explícito e complementos de turno ativo ficam para uma etapa própria.

### Superfície inicial

| Operação | Contrato Web proposto |
| --- | --- |
| Listar e abrir conversas | `GET /api/conversations` lista e busca conversas autorizadas. `POST /api/conversations` cria uma conversa. `GET /api/conversations/{id}/messages` consulta o histórico paginado por cursor. |
| Enviar e acompanhar | `POST /api/conversations/{id}/messages` aceita a mensagem. `GET /api/conversations/{id}/messages/{message_id}` consulta o estado. A leitura incremental do histórico retorna mudanças após o último cursor confirmado. |
| Atualizar preferências | `PATCH /api/conversations/{id}` altera campos permitidos usando revisão. Se a revisão divergir, devolver conflito com os dados atuais para revisão do operador. |
| Anexar e consultar arquivos | `POST /api/conversations/{id}/uploads` prepara os arquivos. Confirmar o uso no envio da mensagem. `GET /api/conversations/{id}/attachments` lista os metadados e uma rota por ID entrega a prévia ou o download autorizado. |

## Histórico e saídas

O Gateway mantém uma projeção persistente das conversas Web com mensagens públicas, IDs de anexos, estados e um cursor ordenado. Relacionar o turno do App Server e a saída registrada à mensagem de entrada. Gravar a saída final de modo idempotente e recuperável mesmo quando o navegador estiver fora. O histórico visível tem política de retenção própria da instância. O store atual limpa texto operacional terminal após sete dias. A Web UI consulta a projeção e o Gateway usa a leitura do App Server internamente para reconciliação. [Retenção no store](../../onmyoji-daemon/src/onmyoji_daemon/telegram_persistence.py) · [Notificações do App Server](../../onmyoji-daemon/src/onmyoji_daemon/execution_gateway/execution.py)

O MVP usa consulta curta por cursor, com redução de frequência quando ocioso. Liberar o bloqueio da sessão PHP antes de consultar o Gateway. O servidor de desenvolvimento do PHP atende uma requisição por vez na configuração padrão. SSE com retomada pode reaproveitar o cursor quando a implantação atender conexões concorrentes e o Gateway publicar parciais verificadas. Conteúdo final passa pelo renderizador da Web UI, com escape de HTML e blocos de código. A projeção inclui apenas dados visíveis ao operador. Pensamento interno, mensagens de controle, ferramentas brutas e credenciais ficam fora do contrato. [Servidor de desenvolvimento do PHP](https://www.php.net/manual/en/features.commandline.webserver.php)

Eventos do processo podem ser apresentados como mudanças de estado do turno. Eventos do agente, como os emitidos pelo agendador, chegam por seu contrato próprio. Em fase posterior, acrescentar um destino `web` autorizado com a conversa-alvo e publicar sua saída na mesma projeção. Manter o contrato v1 para Telegram e e-mail. Validar os efeitos de `new`, `reuse` e conclusão silenciosa nesse destino antes de expô-lo. [Contrato dos eventos](../eventos-agendamentos.md)

## Anexos e voz

1. O navegador usa o mesmo seletor múltiplo e o arrastar e soltar do protótipo. O PHP recebe o multipart, aplica limites e encaminha os bytes em fluxo à API privada de upload. O Gateway gera os IDs e mantém o estágio temporário fora do diretório público, com expiração, quotas e propriedade por operador, conversa e geração. Um anexo removido do rascunho pode ser descartado ou expirar sem iniciar turno.
2. A confirmação referencia os IDs preparados. O Gateway verifica todos, publica os metadados necessários e os vincula à admissão da mensagem. A admissão é integral. Arquivo ausente, expirado, fora do escopo ou acima do limite recusa a mensagem antes de enfileirar. Uma falha entre gravação de bytes e confirmação deve permitir recuperação e limpeza de órfãos.
3. Reutilizar a política de armazenamento controlado, validação do escopo, materialização para o App Server e referências de recursos em uso. Usar nomes internos gerados, limites por arquivo/lote/conversa e tipos aceitos inspecionados no servidor. Apresentar o nome original apenas como metadado, sempre escapado. O Gateway resolve downloads e prévias por ID, revalida dono e geração, e entrega texto/código sem interpretar HTML. Arquivos enviados são conteúdo não confiável. [Coleta Telegram](../../onmyoji-daemon/src/onmyoji_daemon/telegram.py) · [Materialização no turno](../../onmyoji-daemon/src/onmyoji_daemon/execution_gateway/execution.py)
4. Acrescentar gravação real em contexto seguro com consentimento do dispositivo, pré-conferência e cancelamento. A gravação confirmada segue o mesmo upload. Quando a transcrição estiver habilitada, o Gateway verifica formato e duração, usa o serviço EccoVox configurado e registra o resultado para o turno. O seletor de áudio permanece disponível onde a captura não estiver disponível. [Captura de mídia](https://w3c.github.io/mediacapture-main/) · [Serviço EccoVox](../../onmyoji-daemon/src/onmyoji_daemon/mcp/eccovox/service.py)

## Etapas de entrega e aceite

| Etapa | Entrega | Aceite |
| --- | --- | --- |
| 1. Base comum e texto | Separar preparação, contexto e saída por canal. Ligar conversa Web autenticada, envio persistido e retorno final no Akuma de teste. | Duas mensagens da mesma conversa retomam a mesma thread. Uma nova conversa recebe sua própria associação. Telegram e eventos continuam rodando com a mesma capacidade. Reenvio e reinício não duplicam turno. |
| 2. Histórico e navegação | Ligar busca, fixação, preferências, histórico paginado e estados do protótipo ao Gateway. | Recarga e reinício preservam histórico e posição de acompanhamento. Outra conta não lê nem altera a conversa por ID. Incerteza e indisponibilidade aparecem na Web UI com a ação cabível. |
| 3. Arquivos e áudio | Entregar upload múltiplo, painel por conversa, prévia e download autorizado. Adicionar gravação e transcrição depois de provar upload e limpeza. | Selecionar vários arquivos, remover um e confirmar. A thread recebe somente os restantes. Testar lote inválido, upload interrompido, expiração, concorrência e recuperação sem deixar recursos em uso inacessíveis. |
| 4. Eventos e saída contínua | Introduzir SSE por cursor e, em entrega própria, destino Web para eventos e agendamentos. Avaliar vínculo multicanal após o piloto. | Retomada do stream sem duplicatas. Evento para destino Web autorizado encontra a thread conforme a política e entrega o resultado no chat certo. Telegram e e-mail mantêm seus contratos. |

Começar com App Server simulado nos testes de fila e transporte. Cobrir autorização de uploads e leitura, limite de concorrência, confirmação perdida, reinício antes e depois de `turn/start`, retomada de thread e falha de entrega. Depois validar ponta a ponta no Akuma em loopback, incluindo navegador desktop e celular. Ativar o canal por configuração após validar as migrações aditivas do store e a possibilidade de desabilitar o ingresso sem perder turnos já aceitos.

## Piloto de mensagens de texto

Crie o arquivo local `configs/web-ui/conversations.toml` da instância com o conteúdo abaixo. Reinicie o serviço do Gateway de execução que o supervisor registra como `telegram` e reabra o painel pelo lançador `webui/start.py`, que encaminha a API também no HTTPS da rede local. O piloto usa a conta administrativa já criada no assistente e o App Server configurado na instância. [Painel administrativo](../setup.md#painel-administrativo)

```toml
enabled = true
```

O processo do Gateway anuncia seu endpoint autenticado em loopback por um arquivo transitório sob `tmp/web-ui/`. O PHP chama a API com a identidade da conta em sessão e verifica CSRF nas operações de escrita. O Gateway usa a fila e o SQLite existentes. A Web UI apresenta a resposta final da mesma thread e acompanha o estado por consultas curtas. As ferramentas dinâmicas de entrega do Telegram se restringem ao canal Telegram. O App Server continua aplicando as políticas e integrações MCP configuradas na instância.

O arquivo ausente ou com `enabled = false` mantém a interface em demonstração. Se o piloto está habilitado e o Gateway fica indisponível, a tela indica a indisponibilidade e preserva o rascunho. Desabilitar o ingresso interrompe novos envios Web. Mensagens aceitas permanecem na fila e no histórico. Anexos, gravação e saídas de eventos seguem as etapas 3 e 4.

### Catálogo e histórico do operador

Em **Conversas**, a primeira mensagem dá nome à nova thread. O menu de três pontos ao lado do título permite renomear a conversa, ajustar modelo e atividade, arquivar ou excluir. Arquivamento e exclusão exigem confirmação. O campo de escrita começa com uma linha e cresce até 35% da altura do chat. A partir daí, o texto rola dentro do campo.

As conversas herdam o modelo e o esforço definidos na instância. Ao abrir **Modelo e raciocínio**, o Gateway consulta o catálogo do App Server do Codex. A escolha do modelo determina os esforços disponíveis. É possível voltar ao padrão da instância. Cada mensagem leva para a fila as preferências vigentes no envio, inclusive quando o operador altera a conversa antes de o turno começar.

**Mostrar atividade do agente** vem desativado. Uma notificação temporária no topo confirma a alteração. Quando habilitado, o painel pode exibir o comentário ou o resumo público mais recente que o Codex emitir durante o turno. A atividade desaparece ao desativar a opção ou ao encerrar o turno.

A busca localiza títulos e trechos de mensagens mesmo com diferenças de acentuação ou maiúsculas e alcança as threads fora da página atual. O alfinete mantém a conversa no grupo **Fixadas**. Em cada grupo, a atividade mais recente aparece primeiro. O Gateway armazena as preferências por conta e verifica a revisão ao salvar. Se duas abas editarem a mesma conversa, a segunda recebe o estado vigente e pode rever sua edição.

**Conversas arquivadas** abre um catálogo pesquisável. A conversa arquivada conserva seu histórico e o Gateway termina o trabalho já aceito. **Restaurar** devolve a conversa à lista ativa. Se houver uma thread Codex vinculada, o compositor aguarda a confirmação da restauração antes de aceitar novos envios.

**Excluir** remove o histórico do painel e as cópias de mensagens do canal no Gateway. A exclusão exige que o trabalho pendente tenha terminado. O Gateway registra em SQLite a operação para a thread exclusiva do Codex e a retoma após uma interrupção. Uma thread compartilhada com outro destino é preservada.

Ao abrir uma thread, o painel busca as mensagens recentes. **Ver mensagens anteriores** carrega a página precedente na mesma tela. Ao recarregar a aba durante a leitura, o navegador retoma a conversa e a posição da leitura. **Ir para mensagens recentes** volta ao acompanhamento do turno. O histórico apresenta as mensagens em ordem de envio, com separadores de data e cópia de blocos de código. O texto exibido e o conteúdo copiado vêm da projeção pública do turno.

O painel formata as mensagens novas e o histórico salvo a partir do texto original. Títulos, ênfase, listas aninhadas, citações e tabelas aceitam Markdown ou HTML de apresentação. Tabelas largas têm rolagem horizontal própria. Blocos de código delimitados por cercas ou por `<pre>` preservam o texto para cópia. Links HTTP e HTTPS abrem em outra aba.

A distribuição inclui os módulos Marked 18.4.0 e DOMPurify 3.5.0 para funcionar também na rede local sem CDN. O renderizador sanitiza a saída antes de colocá-la na tela e admite apenas elementos e atributos de apresentação. As licenças estão em `webui/licenses/`. [Marked](https://marked.js.org/) · [DOMPurify](https://github.com/cure53/DOMPurify)

| Operação autenticada | Paginação e concorrência |
| --- | --- |
| `GET /api/conversations` | O catálogo abre nas conversas ativas. Use `archived=true` para as arquivadas. `q` filtra título e conteúdo. Use `cursor=next_cursor` com os mesmos filtros para obter a próxima página. |
| `GET /api/conversations/options` | Entrega os padrões da instância, os modelos selecionáveis e os esforços de cada modelo. `available` informa se o catálogo pôde ser consultado. Enquanto o Codex prepara a lista, `loading: true` orienta o painel a consultar novamente. |
| `PATCH /api/conversations/{id}` | Envie a revisão apresentada e os campos a alterar entre `title`, `pinned`, `archived`, `model`, `reasoning_effort` e `show_activity`. Envie os dois campos de execução como `null` para restaurar o padrão. O conflito de revisão HTTP 409 traz o registro atual em `conversation`. |
| `DELETE /api/conversations/{id}` | Envie `{"revision": N}`. A exclusão confirmada retorna `{"deleted": true}`. Uma conversa com trabalho pendente retorna HTTP 409 com `conversation_busy`. |
| `GET /api/conversations/{id}/messages` | Sem cursor, entrega até 20 mensagens recentes. Use `before=previous_cursor` para ler as anteriores e `after=next_cursor` para acompanhar novas mensagens. Os recibos individuais permitem consultar mudanças de estado de mensagens já entregues. |
