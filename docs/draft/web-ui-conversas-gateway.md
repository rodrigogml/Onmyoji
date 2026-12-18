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

- **Transporte e identidade.** O navegador acessa rotas JSON e de transferência binária do PHP na mesma origem. O PHP autentica o operador, valida sessão, origem e CSRF nas mutações, e chama uma API HTTP privada no Gateway de execução, restrita ao loopback e com credencial dedicada ao canal Web. Restringir leitura dessa credencial aos processos autorizados. O PHP encaminha a identidade autenticada e seu escopo por esse vínculo. O Gateway verifica a autorização em toda leitura ou mutação. O navegador recebe apenas identificadores públicos opacos. A prévia com senha HTTP Basic compartilhada serve ao protótipo. O piloto funcional usa operador autenticado em loopback. Acesso remoto requer HTTPS e sessão individual revogável.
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
| Anexar e consultar arquivos | `POST /api/conversations/{id}/attachments` prepara um arquivo. `GET` na coleção lista os arquivos enviados e `GET` no recurso individual inicia o download autenticado. |
| Transcrever uma gravação | `POST /api/conversations/transcribe` recebe a gravação em `application/octet-stream` e devolve o texto pelo STT do perfil EccoVox da Web. A operação usa o mesmo acesso autenticado, com CSRF, e funciona antes da criação de uma conversa. |

O navegador envia a gravação por `POST /api/conversations/draft-transcription/attachments`. O PHP encaminha esse endereço à rota de transcrição do Gateway para que lançadores HTTPS já em execução aceitem o corpo binário pela rota de upload existente.

## Histórico e saídas

O Gateway mantém uma projeção persistente das conversas Web com mensagens públicas, IDs de anexos, estados e um cursor ordenado. Relacionar o turno do App Server e a saída registrada à mensagem de entrada. Gravar a saída final de modo idempotente e recuperável mesmo quando o navegador estiver fora. O histórico visível tem política de retenção própria da instância. O store atual limpa texto operacional terminal após sete dias. A Web UI consulta a projeção e o Gateway usa a leitura do App Server internamente para reconciliação. [Retenção no store](../../onmyoji-daemon/src/onmyoji_daemon/telegram_persistence.py) · [Notificações do App Server](../../onmyoji-daemon/src/onmyoji_daemon/execution_gateway/execution.py)

O MVP usa consulta curta por cursor, com redução de frequência quando ocioso. Liberar o bloqueio da sessão PHP antes de consultar o Gateway. O servidor de desenvolvimento do PHP atende uma requisição por vez na configuração padrão. SSE com retomada pode reaproveitar o cursor quando a implantação atender conexões concorrentes e o Gateway publicar parciais verificadas. Conteúdo final passa pelo renderizador da Web UI, com escape de HTML e blocos de código. A projeção inclui apenas dados visíveis ao operador. Pensamento interno, mensagens de controle, ferramentas brutas e credenciais ficam fora do contrato. [Servidor de desenvolvimento do PHP](https://www.php.net/manual/en/features.commandline.webserver.php)

Eventos do processo podem ser apresentados como mudanças de estado do turno. O monitor de e-mail pode publicar numa conversa Web existente ou abrir um chat de evento com a primeira resposta do agente. O Gateway grava o tipo `email.received` e a origem `mcp.email` na criação. A Web UI mostra o mesmo envelope do MCP de E-mail, o rótulo **E-mail** e o indicador de resposta não lida. O tipo acompanha o evento que abriu o chat. Entregas em conversas existentes acrescentam a mensagem ao histórico da conversa. Ao responder, o usuário retoma a thread vinculada ou inicia uma thread com o contexto visível, conforme a configuração da checagem. [Contrato dos eventos](../eventos-agendamentos.md)

## Anexos e voz

1. No computador, arraste os arquivos para a conversa ou use o clipe. No celular, o clipe abre o seletor do sistema. Revise a lista e remova arquivos antes de enviar. A seleção fica no rascunho daquela conversa enquanto a página estiver aberta. É possível enviar somente anexos.
2. Ao enviar, a Web UI prepara cada arquivo com um ID de upload estável. O Gateway aceita o conjunto inteiro em uma única mensagem e preserva a ordem dos arquivos. A mensagem admite até dez anexos e respeita as cotas de arquivo, lote e retenção configuradas para o Gateway. Os padrões são 20 MiB por arquivo e 50 MiB por mensagem. Preparações sem envio expiram após 24 horas.
3. Selecione **Arquivos da conversa** no menu de três pontos da lista ou no menu ao lado do título. O painel reúne os anexos enviados e recebidos, inclusive em conversas arquivadas. Se você abrir os arquivos pela lista no celular, fechar o painel retorna à lista. O Gateway verifica a conta, a conversa e os IDs, guarda os arquivos fora do diretório público e materializa cópias no workspace para o turno do agente. A exclusão da conversa agenda a remoção dos arquivos retidos pelo canal.

O agente recebe imagens PNG, JPEG, GIF e WebP reconhecidas pelo conteúdo como entradas visuais. Para documentos e outros formatos, recebe o nome original e o caminho da cópia de trabalho. O Gateway verifica a integridade dessa cópia e a mantém enquanto houver dúvida sobre a conclusão do turno.

No histórico e em **Arquivos da conversa**, toque na miniatura para abrir a imagem original. O visualizador ajusta a imagem ao espaço da tela e oferece download. O Gateway usa o primeiro quadro e a orientação da câmera para gerar uma miniatura de até 320 pixels no maior lado. Miniaturas e originais exigem a mesma sessão e o mesmo acesso à conversa.

Para gravar, abra o chat por HTTPS ou em loopback e toque no microfone. As barras acompanham o volume captado. Use **Parar gravação** para manter o áudio no rascunho ou a lixeira para descartá-lo. O áudio do rascunho pode ser ouvido, removido ou enviado junto de texto e outros arquivos.

Use **Transcrever áudio** durante a gravação ou no cartão da gravação já parada. O Gateway usa o perfil EccoVox configurado em **Áudio** para converter a fala em texto. Quando o texto é salvo no rascunho, a transcrição entra ao final da mensagem, em uma nova linha se já houver conteúdo, e o anexo é removido. Se a transcrição falhar, o áudio fica disponível para ouvir ou tentar novamente. O fluxo funciona antes de criar uma conversa e deixa o envio a cargo do operador.

Uma nota enviada pelo microfone pode conter o pedido inteiro do operador. Áudios escolhidos pelo clipe entram como material de referência. Ao enviar esses áudios, o Gateway reconhece o formato pelo conteúdo e aplica as opções de transcrição automática do canal. O áudio enviado fica disponível no histórico e em **Arquivos da conversa**, inclusive se a transcrição automática falhar.

Com a síntese habilitada na instância, abra o menu da conversa e marque **Receber respostas em áudio**. A escolha acompanha a próxima mensagem e os envios seguintes dessa conversa na aba. A resposta em texto aparece primeiro. O Gateway prepara o áudio em segundo plano usando a voz e o limite de texto configurados no perfil de resposta. O operador pode ouvir, pausar e avançar no player do chat. [Serviço EccoVox](../../onmyoji-daemon/src/onmyoji_daemon/mcp/eccovox/service.py)

## Etapas de entrega e aceite

| Etapa | Entrega | Aceite |
| --- | --- | --- |
| 1. Base comum e texto | Separar preparação, contexto e saída por canal. Ligar conversa Web autenticada, envio persistido e retorno final no Akuma de teste. | Duas mensagens da mesma conversa retomam a mesma thread. Uma nova conversa recebe sua própria associação. Telegram e eventos continuam rodando com a mesma capacidade. Reenvio e reinício não duplicam turno. |
| 2. Histórico e navegação | Ligar busca, fixação, preferências, histórico paginado e estados do protótipo ao Gateway. | Recarga e reinício preservam histórico e posição de acompanhamento. Outra conta não lê nem altera a conversa por ID. Incerteza e indisponibilidade aparecem na Web UI com a ação cabível. |
| 3. Arquivos e áudio | Upload múltiplo, painel por conversa, prévias, gravação, transcrição e resposta falada por mensagem. | Confirmar ou descartar a gravação no rascunho, reproduzir o original e ouvir a resposta no chat. Repetir um envio interrompido preserva o turno e seus anexos. |
| 4. Eventos e saída contínua | Introduzir SSE por cursor e, em entrega própria, destino Web para eventos e agendamentos. Avaliar vínculo multicanal após o piloto. | Retomada do stream sem duplicatas. Evento para destino Web autorizado encontra a thread conforme a política e entrega o resultado no chat certo. Telegram e e-mail mantêm seus contratos. |

Começar com App Server simulado nos testes de fila e transporte. Cobrir autorização de uploads e leitura, limite de concorrência, confirmação perdida, reinício antes e depois de `turn/start`, retomada de thread e falha de entrega. Depois validar ponta a ponta no Akuma em loopback, incluindo navegador desktop e celular. Ativar o canal por configuração após validar as migrações aditivas do store e a possibilidade de desabilitar o ingresso sem perder turnos já aceitos.

<a id="piloto-de-mensagens-de-texto"></a>

## Canal Web de conversas

Crie o arquivo local `configs/web-ui/conversations.toml` da instância com o conteúdo abaixo. Reinicie o serviço do Gateway de execução que o supervisor registra como `telegram` e reabra o painel pelo lançador `webui/start.py`, que encaminha a API também no HTTPS da rede local. O piloto usa a conta administrativa já criada no assistente e o App Server configurado na instância. [Painel administrativo](../setup.md#painel-administrativo)

```toml
enabled = true
```

O processo do Gateway anuncia seu endpoint autenticado em loopback por um arquivo transitório sob `tmp/web-ui/`. O PHP chama a API com a identidade da conta em sessão e verifica CSRF nas operações de escrita. O Gateway usa a fila e o SQLite existentes. A Web UI apresenta a resposta final da mesma thread e acompanha o estado por consultas curtas. As ferramentas dinâmicas de entrega do Telegram se restringem ao canal Telegram. O App Server continua aplicando as políticas e integrações MCP configuradas na instância.

O arquivo ausente ou com `enabled = false` mantém a interface em demonstração. Se o canal está habilitado e o Gateway fica indisponível, a tela indica a indisponibilidade e preserva o rascunho na página. Desabilitar o ingresso interrompe novos envios Web. Mensagens aceitas permanecem na fila e no histórico. As saídas de eventos seguem o plano da etapa 4.

### Catálogo e histórico do operador

Em **Conversas**, a primeira mensagem dá nome à nova thread. O menu de três pontos ao lado do título permite renomear a conversa, ajustar modelo e atividade, arquivar ou excluir. Arquivamento e exclusão exigem confirmação. O campo de escrita começa com uma linha e cresce até 35% da altura do chat. A partir daí, o texto rola dentro do campo.

No computador, clique duas vezes no item da conversa na lista ou no título da conversa aberta para abrir o diálogo de renomeação. O menu de três pontos da linha permite renomear, consultar arquivos, arquivar ou restaurar e excluir a conversa daquela linha. Também pode ser aberto pelo clique direito ou por Shift+F10. Ao voltar para a lista no celular, as linhas aparecem sem destaque de seleção.

No celular, o atalho **Conversas** do menu do portal abre a lista, e navegar para uma seção de configurações fecha a conversa visível. Ao selecionar uma conversa novamente na mesma aba, o compositor recupera seu rascunho.

As conversas herdam o modelo e o esforço definidos na instância. Ao abrir **Modelo**, o Gateway renova o catálogo com `model/list` no App Server do executável configurado para a instância. O seletor percorre todas as páginas de modelos visíveis para a conta e segue a ordem dos esforços anunciados para cada modelo. O conjunto depende da versão do Codex CLI e da conta em uso. É possível voltar ao padrão da instância. Cada mensagem leva para a fila as preferências vigentes no envio, inclusive quando o operador altera a conversa antes de o turno começar.

**Log do Trabalho** reúne em ordem os comentários públicos, os resumos de raciocínio e os registros de execução antes da resposta. Cada registro mostra o tipo e seu ícone. A execução informa o tipo de operação e seu estado. Ao chegar a resposta final, o bloco é recolhido e pode ser reaberto, inclusive após recarregar a página.

Quando o Gateway é interrompido durante um turno, o aviso pode oferecer **↻ Retomar**. O Gateway consulta o histórico do Codex pelo vínculo com a execução anterior. Ele recupera a resposta se o turno já tiver concluído ou inicia uma continuação na mesma conversa após confirmar a interrupção. O pedido e os anexos continuam associados à mensagem original. Se o turno ainda estiver em execução ou o histórico não confirmar o desfecho, o painel informa o estado e preserva a execução anterior.

Em **Padrões para novas conversas**, configure **Comentários**, **Raciocínio** e **Execução** junto com modelo, esforço e velocidade. Os três controles são independentes. **Raciocínio** permite solicitar um resumo automático, conciso ou detalhado ao Codex, além de desativá-lo. Novas conversas recebem os padrões da instância. Use **Personalizar conversa** no menu de opções para ajustar esses controles apenas naquela conversa. Desativar um tipo oculta seus registros e suspende a captura de novos registros desse tipo. Reativá-lo permite reler os itens já salvos. As conversas existentes conservam a preferência de comentários.

A busca localiza títulos e trechos de mensagens mesmo com diferenças de acentuação ou maiúsculas e alcança as threads fora da página atual. O alfinete mantém a conversa no grupo **Fixadas**. Em cada grupo, a atividade mais recente aparece primeiro. O Gateway armazena as preferências por conta e verifica a revisão ao salvar. Se duas abas editarem a mesma conversa, a segunda recebe o estado vigente e pode rever sua edição.

**Conversas arquivadas** abre um catálogo pesquisável. A conversa arquivada conserva seu histórico e o Gateway termina o trabalho já aceito. **Restaurar** devolve a conversa à lista ativa. Se houver uma thread Codex vinculada, o compositor aguarda a confirmação da restauração antes de aceitar novos envios.

O botão **Enviar mensagem** fica disponível sempre que o compositor é exibido. Quando o Gateway não admite um envio, o portal informa o motivo em uma notificação e preserva o texto e os anexos do rascunho. Uma falha registrada após o envio aparece como uma mensagem de erro no histórico do turno, com a causa identificada e a orientação correspondente. Por exemplo, créditos esgotados pedem a reposição do saldo, e um resultado ainda incerto pede que o operador aguarde a confirmação antes de reenviar. O histórico usa uma explicação genérica quando a causa específica é desconhecida. O cancelamento pedido pelo operador aparece como **Cancelada**.

**Excluir** remove o histórico do painel e as cópias de mensagens do canal no Gateway. A exclusão exige que o trabalho pendente tenha terminado. O Gateway registra em SQLite a operação para a thread exclusiva do Codex e a retoma após uma interrupção. Uma thread compartilhada com outro destino é preservada.

**Ramificar conversa** abre uma thread independente a partir de uma resposta concluída. A ramificação inclui o histórico até a resposta escolhida e preserva o vínculo com os turnos herdados para permitir novas ramificações. A conversa original mantém todo o histórico.

Ao selecionar uma conversa, o painel busca até 20 mensagens recentes e abre no fim. Ao rolar perto de uma extremidade, o painel consulta a página vizinha no Gateway e conserva a posição da mensagem em leitura. A janela mantém até 60 mensagens renderizadas. Quando uma página entra, o excedente sai pelo lado oposto e pode ser consultado novamente ao voltar. Os botões **Ver mensagens anteriores** e **Ver mensagens seguintes** também carregam páginas sob demanda. **Ir para mensagens recentes** volta diretamente ao fim. Recarregar a aba durante a leitura restaura a conversa e a posição salva. O histórico apresenta as mensagens em ordem de envio, com separadores de data e cópia de código a partir da projeção pública do turno.

O carregamento aparece no catálogo ou no histórico que está sendo consultado. Ao voltar a uma conversa com envio ou preparação de anexos em andamento, o compositor mostra o estado daquela conversa.

O painel formata as mensagens novas e o histórico salvo a partir do texto original. Títulos, ênfase, listas aninhadas, citações e tabelas aceitam Markdown ou HTML de apresentação. Tabelas largas têm rolagem horizontal própria. Blocos de código delimitados por cercas ou por `<pre>` preservam o texto para cópia. Links HTTP e HTTPS abrem em outra aba.

A distribuição inclui os módulos Marked 18.4.0 e DOMPurify 3.5.0 para funcionar também na rede local sem CDN. O renderizador sanitiza a saída antes de colocá-la na tela e admite apenas elementos e atributos de apresentação. As licenças estão em `webui/licenses/`. [Marked](https://marked.js.org/) · [DOMPurify](https://github.com/cure53/DOMPurify)

| Operação autenticada | Paginação e concorrência |
| --- | --- |
| `GET /api/conversations` | O catálogo abre nas conversas ativas. Use `archived=true` para as arquivadas. `q` filtra título e conteúdo. `event_type=all` limita a chats de evento e `event_type=email.received` a chats abertos pelo recebimento de e-mail. Use `cursor=next_cursor` com os mesmos filtros para obter a próxima página. |
| `GET /api/conversations/options` | Entrega os padrões da instância, os modelos selecionáveis e os esforços de cada modelo. Use `refresh=1` para iniciar uma nova consulta ao abrir o seletor. Requisições simultâneas compartilham o carregamento. Enquanto o Codex prepara a lista, `loading: true` orienta o painel a consultar a mesma rota sem o parâmetro. `available` informa se o catálogo pôde ser confirmado. |
| `PATCH /api/conversations/{id}` | Envie a revisão apresentada e os campos a alterar. O Log do Trabalho usa `show_activity` para comentários, `reasoning_summary` para o modo de resumo e `show_execution` para operações. Use `null` em modelo, esforço ou velocidade para restaurar a opção correspondente ao padrão. O conflito de revisão HTTP 409 traz o registro atual em `conversation`. |
| `DELETE /api/conversations/{id}` | Envie `{"revision": N}`. A exclusão confirmada retorna `{"deleted": true}`. Uma conversa com trabalho pendente retorna HTTP 409 com `conversation_busy`. |
| `GET /api/conversations/{id}/messages` | Sem cursor, entrega até 20 mensagens recentes em ordem crescente. Use `before=previous_cursor` para ler as anteriores e `after=next_cursor` para ler as seguintes. Os cursores são exclusivos e `has_older` e `has_newer` indicam a existência de mensagens fora da página entregue. A página respeita também o orçamento de bytes do Gateway. Os recibos individuais permitem consultar mudanças de estado de mensagens já entregues. |
| `GET /api/conversations/{id}/messages/{message}` | A propriedade `activity` contém os registros disponíveis em ordem, com `kind` igual a `commentary`, `reasoning_summary` ou `execution`. Quando houver `activity_before`, use `?activity_before=N` para consultar os anteriores. |
| `POST /api/conversations/{id}/messages/{message}/resume` | Envie o `resume_token` do aviso de interrupção. O mesmo token identifica a execução anterior e permite repetir a solicitação sem criar outra continuação. |
| `POST /api/conversations/{id}/attachments?name=...&upload_id=...` | Envie os bytes de um arquivo com `Content-Type: application/octet-stream`. Reuse o `upload_id` da preparação em caso de falha de conexão. A resposta contém `attachment.id`. |
| `POST /api/conversations/{id}/messages` | Envie `client_message_id`, `text` opcional e `attachment_ids` na ordem escolhida. `voice_note_ids` identifica, entre os anexos, as notas gravadas que compõem a fala do operador. A mensagem precisa de texto ou de ao menos um anexo. Inclua `reply_mode: "audio"` para solicitar a versão falada da resposta. |
| `GET /api/conversations/{id}/attachments` | Lista os arquivos da conversa. `next_cursor` dá acesso à próxima página usando `cursor`. O campo `limits` informa os limites efetivos de envio e `voice_replies` indica disponibilidade de síntese. |
| `GET` e `DELETE /api/conversations/{id}/attachments/{file_id}` | A leitura transfere o arquivo enviado como download. A exclusão individual descarta um arquivo em preparação. |
| `GET /api/conversations/{id}/attachments/{file_id}?view=thumbnail` ou `?view=image` | Retorna uma miniatura PNG ou o raster original para exibição no painel. Documentos de outros formatos mantêm o download habitual. |
| `GET /api/conversations/{id}/attachments/{file_id}?view=audio` | Serve o áudio autenticado ao player e aceita uma faixa HTTP por pedido. A mensagem do assistente informa em `voice_state` se a síntese está pendente (`pending`), disponível (`ready`) ou indisponível (`unavailable`). |
