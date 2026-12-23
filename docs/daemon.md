# Daemon Onmyōji

O `onmyoji-daemon` é o único processo residente de uma instância Shikigami. Ele atende somente o workspace configurado localmente em `configs/onmyoji-system.toml`.

Os serviços são registrados pelo código, iniciados como subprocessos locais e administrados por RPC autenticado em loopback. A configuração declarativa — inclusive habilitação desejada — fica em `configs/daemon/`. Endpoint, token efêmero, locks, logs, bancos SQLite, checkpoints e contatos operacionais ficam em `state/daemon/`. O setup versiona esse layout e move o estado legado de modo conservador, sem sobrescrever destinos. Arquivos de atividade do agente nunca ficam no `CODEX_HOME`: o gateway usa `<workspace>/.onmyoji/telegram/`, as saídas de processos agendados usam `<workspace>/.onmyoji/task-scheduler/` e os anexos da checagem automática ficam em `<workspace>/.onmyoji/email-monitor/`.

O [layout de armazenamento](state-layout.md) lista os destinos atuais e a migração de dependências, bancos e registros legados.

O **Gateway de Conversas** mantém o histórico, a fila e a execução de turnos da WebUI e do Telegram. Consulte o estado em **Daemon → Serviços internos**. Desabilitar o serviço interrompe os dois canais. Para suspender apenas a entrada pelo bot, desligue o recebimento na tela **Telegram** e reinicie o daemon. O **Gateway HTTP** cuida da publicação de rotas e tem estado próprio.

> [!NOTE]
> O identificador técnico `telegram` foi mantido para preservar configurações, comandos RPC e dados das instalações existentes. Se o painel abrir sem carregar conversas, verifique o serviço compartilhado e o log `state/daemon/runtime/logs/telegram.log`.

Web e Telegram compartilham o armazenamento nativo do Codex em `state/sessions/codex/`. Ao arquivar uma conversa, o App Server move o arquivo da thread de `sessions/` para `archived_sessions/` dentro dessa mesma área de estado. Consulte a [configuração do Codex no setup](setup.md#configuração-e-manutenção) para o layout e a recuperação das definições.

Na inicialização, o supervisor verifica as exclusões do `.gitignore` e procura arquivos operacionais rastreados pelo Git. As pendências aparecem em `state/daemon/runtime/logs/supervisor.log` e a inicialização prossegue normalmente. A sincronização do bloco é responsabilidade do [atualizador](setup.md#configuração-e-manutenção).

O menu **Daemon → Gateway HTTP** administra a porta HTTPS e os listeners locais.
Gerencie túneis da Cloudflare em **Túneis** no portal. Consulte a documentação de
[publicação externa e migração](../onmyoji-daemon/docs/publicacao-externa.md).

## Administração da instância

O menu `D. Daemon` distingue explicitamente três estados: daemon instalado na instância, processo local em segundo plano e serviço do sistema operacional. Instalar o daemon cria somente `configs/daemon/` e não inicia processos. O processo local e o serviço de SO são mutuamente exclusivos.

O runtime do daemon inclui `jsonschema` para validar contratos de notificações do agente. A instalação ou reparação verifica essa dependência antes de considerar o runtime pronto.

No wizard, a reparação verifica e instala os componentes mesmo quando o runtime já parecia válido. Se o teste controlado informar um módulo Python ausente, o wizard oferece reparar os componentes e repetir o teste uma vez; outras falhas são apresentadas para diagnóstico.

O teste controlado usa o Python do runtime da instância e, com isolamento Linux, executa sob a conta dedicada do Shikigami.
O teste de conexão Telegram usa o mesmo runtime e a mesma conta, tanto no wizard quanto no menu de credenciais.

Ao iniciar ou reiniciar um serviço systemd de sistema pelos assistentes, o setup solicita a confirmação para usar `sudo`; a autenticação é feita pelo próprio sistema.

O processo manual é iniciado desacoplado do configurador e responde pelo endpoint RPC antes de o menu informar sucesso. Um lock e um registro com PID, raiz da instância e identificador efêmero em `state/daemon/runtime/` impedem supervisores duplicados. A remoção da instância exige a confirmação literal `desinstalar`, para o processo, remove o serviço eventualmente administrado e então apaga a configuração e o estado locais daquela instância.

No Windows, a instalação do serviço requer privilégios administrativos e `pywin32` no Python que executará o daemon. No Linux, o mesmo menu gera e habilita uma unit `systemd`, também exigindo privilégios administrativos. O nome padrão é derivado da instância como `Shikigami-<IdentificadorCamelCase>`; a descrição padrão é `Shikigami <Identificador> Daemon`. Os recursos de serviço ficam registrados localmente para que outra instância nunca seja removida por engano.

## Eventos do agente e agendamentos

`D. Daemon → N. Eventos do agente` configura habilitação, porta do listener loopback, incidente opcional e diagnóstico. Conta e assunto SMTP pertencem ao evento ou ao destino de incidente. Eventos usam a fila e o App Server do Gateway de Conversas. O canal de retorno determina instruções, ferramentas e associação de thread: retorno Telegram segue o fluxo daquele chat/tópico, com `reuse` ou `new`. O ingresso pode funcionar com a recepção Telegram desligada e não é publicado externamente.

`D. Daemon → A. Agendamentos` consulta e ordena definições existentes. O serviço independente `task-scheduler` observa arquivos TOML em `configs/daemon/services/task-scheduler/schedules` e executa data única, cron ou intervalo ancorado, com ações de evento HTTP, script Python relativo ao workspace ou checagem interna de e-mail. O setup é somente leitura para definições comuns; os agendamentos reservados de e-mail são administrados pela própria conta em `MCP > E-mail`. Novos recursos começam desabilitados.

Consulte [contratos, diagrama, comandos e recuperação](eventos-agendamentos.md).

## Telegram

Abra `D. Daemon → T. Telegram` para criar a configuração local em `configs/daemon/services/telegram/config.toml` e selecionar um perfil KeePass existente. O token não é solicitado nem armazenado pelo Onmyōji: o menu guarda somente uma referência, sugerida como `APIs/Telegram:<IdentificadorCamelCase>`. O teste de conexão obtém o token pelo KeePass e chama `getMe`, sem exibir o segredo.

O submenu `Telegram → Contexto e compactação` apresenta e permite alterar individualmente o número e a idade das mensagens do histórico, o orçamento UTF-8 enviado ao Codex e o intervalo de compactação da thread. As alterações exigem reinicialização do Gateway.

Ao definir a referência, o setup tenta ler a entrada. Quando já há token, permite mantê-lo, substituí-lo ou corrigir o caminho. Quando a entrada não existe, permite corrigir o caminho, criar a entrada com token informado por prompt oculto e enviado ao KeePass somente via stdin, ou salvar a referência para preenchimento posterior. A validação também informa a quantidade de owners pareados.

A validação mostra cada dependência separadamente: instalação do daemon, TOML do gateway, perfil KeePass, referência do token, owners pareados, workspace do Shikigami, Codex-CLI, teste de conexão e execução controlada do agente. O gateway só pode ser habilitado após os testes Telegram e Codex; falhas recentes do gateway também são exibidas sem incluir segredos.

Os comandos privados de cada owner incluem `/new`, `/config`, `/channel`, `/usage`, `/fila`, `/direcionar`, `/cancel` e `/resolver`, além de `/totp` quando habilitado. O Gateway publica um catálogo central, verifica nomes, descrições, ordem e botão do menu e reconcilia as variantes de idioma conhecidas. A verificação ocorre ao iniciar, reconectar, parear ou observar novo idioma, além de ser repetida a cada cinco minutos, com nova tentativa após falhas. O setup valida a revisão do catálogo e as pendências antes de confirmar sucesso. Consulte o [menu de comandos do bot](../onmyoji-daemon/docs/Telegram.md#menu-de-comandos-do-bot).

`/usage` consulta `account/rateLimits/read` pelo App Server configurado da instância e devolve uma resposta protegida com percentuais consumidos e disponíveis, duração e renovação de cada janela, além de plano e créditos quando informados pelo Codex. A consulta não inicia um turno do agente, não estima franquia a partir de tokens e pode ser feita durante uma conversa em andamento. Exige App Server habilitado e uma conta com suporte à consulta de franquia ChatGPT; autenticação por chave de API ou Amazon Bedrock recebe uma orientação específica. Os horários de renovação usam o fuso local do host do daemon, com deslocamento UTC explícito. Consulte os detalhes em [Canal Telegram](../onmyoji-daemon/docs/Telegram.md#consumo-e-franquia-do-codex).

Quando TOTP é configurado e habilitado, o setup usa o mesmo perfil KeePass do bot para conferir as entradas das senhas real e falsa e também publica `/totp`. Para cada uma, permite reutilizar uma senha existente, informar outra e substituí-la, ou criar a entrada; o gateway só inicia se ambas continuarem existentes e com senha utilizável. O fluxo TOTP pede uma senha real ou falsa mantida no KeePass, lista entradas paginadas, devolve o código em mensagem copiável e agenda a exclusão das mensagens auxiliares.

`/config` abre um menu efêmero e privado por conversa para controlar `Compartilha Pensamentos` e `Excluir Pensamentos`; ambas começam habilitadas e são persistidas no SQLite do gateway. Durante um turno App Server, comentários e resumos disponibilizados pelo Codex são enviados como mensagens protegidas iniciadas por `💭`, com deduplicação por item e execução. Isso não promete acesso ao raciocínio interno completo. Quando a exclusão está habilitada, a limpeza pertence ao turno concluído e aguarda a confirmação da resposta final ou do aviso terminal. Nova mensagem, fila ou steering não apaga essas atualizações; entrega incerta preserva os pensamentos até resolução. Comandos desconhecidos, TOTP desabilitado, sessões expiradas e configurações TOTP incompletas recebem uma resposta descritiva em vez de descarte silencioso.

O gateway aceita inicialmente uma identidade Telegram. Pairing, owners e conversas ficam isolados na instância; mensagens de remetentes que não sejam owners em DM são ignoradas.

## Anexos Telegram

Fotos, documentos e mensagens de voz são baixados de forma limitada e autenticada, com máximo de 20 MiB por arquivo, 50 MiB por mensagem e 250 MiB retidos por conversa, valores ajustáveis em `configs/daemon/services/telegram/config.toml`. A entrada é registrada e deduplicada no SQLite antes de avançar o checkpoint do polling. A ordem é preservada por conversa; com política `steer` e capacidade certificada, novas entradas elegíveis podem direcionar o turno ativo. Reiniciar o Gateway não recoloca cegamente solicitações em execução na fila: operações que podem ter sido aceitas ficam incertas até reconciliação ou decisão.

Os arquivos retidos ficam em `<workspace>/.onmyoji/telegram/attachments/<identificador-local>/<geração>/`. O App Server recebe fotos como `localImage`; documentos e vozes recebem um caminho temporário. Quando o perfil MCP EccoVox autoriza essa área de staging, mensagens de voz também recebem transcrição local. O agente pode listar os metadados da conversa e materializar um anexo de forma explícita pela ferramenta dinâmica `telegram_gateway`, sempre restrita ao owner, à conversa e à geração atuais. O staging é liberado ao fechar o turno e seus consumidores. `/new` isola a geração seguinte imediatamente, invalida trabalho antigo e adia a remoção de anexos ainda usados até confirmar encerramento ou perda do processo.

O Gateway exige App Server, inclusive para mensagens somente textuais; não há execução alternativa por `codex exec`. CLI nativo e Console são entradas locais independentes e usam o mesmo contrato central de configuração.

As políticas editadas no painel ficam em `configs/daemon/services/gateway/media.json` e são carregadas ao iniciar o Gateway. Cada seção usa os valores legados de `[limits]` e `[voice_reply]` até ser salva. O Gateway publica os limites Web para o proxy, o compositor e o gravador. A política de áudio se aplica à transferência, enquanto o perfil EccoVox aplica seus limites ao processamento. O envio externo pelo MCP Telegram usa a política de saída do Telegram. Consulte o [guia de configuração](../webui/docs/ui-guide.md#anexos-áudio-e-canais-de-comunicação).

## Respostas em áudio e mídia de saída

O perfil MCP EccoVox define a voz padrão usada pelas ferramentas MCP de síntese. O menu `Telegram → Respostas em áudio` seleciona esse perfil, permite uma voz específica para o Telegram (vazia para herdar a voz do perfil MCP), configura o desligamento automático por inatividade e, separadamente, a permissão de mídia enviada pelo agente. O modo texto/áudio é persistido por conversa e volta para texto após o tempo configurado sem nova mensagem do owner. O menu `/config` alterna esse modo; o agente também pode consultar e alterá-lo pela ferramenta dinâmica `telegram_gateway.set_reply_mode` na conversa ativa.

Quando o modo é áudio, o gateway inclui uma orientação transitória para resposta falável no turno e sintetiza a resposta final localmente pelo EccoVox. A falha de síntese é informada e, por padrão, entrega a resposta em texto. O áudio e qualquer arquivo de saída vivem somente no staging/outbox do turno, dentro do workspace, e são apagados ao fim.

Se `agent_outbound_media` estiver habilitado, o agente pode solicitar `get_outbox` e `send_file`; o gateway aceita exclusivamente arquivos regulares do outbox daquele turno, limita tamanho e envia somente à DM ativa. O modelo nunca informa chat, owner ou um caminho arbitrário ao gateway.

## Execução assíncrona e recuperação do Gateway

`[agent].busy_input_policy = "queue"` mantém o padrão compatível. A opção `"steer"`
permite novas entradas ao turno ativo somente quando o runtime, o tipo de input e
a origem forem elegíveis. `/fila <texto>` pede processamento posterior;
`/direcionar <texto>` pede direcionamento, com fallback informado para fila.
`/cancel` solicita interrupção do turno e preserva a fila. `/resolver` consulta e
tenta reconciliar incertezas; `/resolver descartar` libera solicitações incertas
localmente, sem reenviar nem desfazer efeitos externos. Esses controles são do
owner na conversa privada.

Processo, thread e turno têm ciclos diferentes: um item de resposta final não
encerra o turno, `turn/completed` não encerra necessariamente o processo, e
`thread/resume` não inicia geração. Nova mensagem com processo parado exige
handshake, retomada da thread e `turn/start`. `/new` abre nova geração, mas seu
primeiro despacho aguarda a execução antiga deixar de estar não terminal.

O transporte do App Server aceita mensagens recebidas de até 16 MiB para
comportar notificações de ferramentas e respostas de histórico com artefatos
gerados. Mensagens enviadas pelo Gateway têm limite de 4 MiB. Se uma mensagem
recebida ultrapassar o limite, o Gateway encerra o transporte e reconcilia os
turnos cuja conclusão não foi confirmada.

Antes da geração, o Gateway salva uma identidade nativa do processo em estado
privado. Após crash, confere PID, criação, executável e instância antes de
encerrar um órfão conhecido ou abrir outro App Server. PID reutilizado é
preservado; identidade inacessível mantém a abertura bloqueada para não deixar
duas execuções sem coordenação. O mecanismo não reconecta stdio perdido.

## Execução das conversas

Em **Configurações → Geral → Execução das conversas**, o administrador ajusta o
Gateway que coordena a Web, o Telegram e os eventos enviados ao agente. As
alterações salvas na tela entram em vigor sem reinício. A API administrativa
`/api/conversations/execution-settings` entrega a revisão junto com os valores
e exige essa revisão ao salvar. Se outra aba já salvou, recarregue antes de editar.

O arquivo `configs/daemon/services/gateway/execution.toml` tem as opções abaixo.
O transporte HTTP usa o arquivo separado `gateway/config.toml`. O tempo ocioso
do App Server e os prazos das chamadas de transporte continuam independentes.

| Opção | Padrão | Efeito |
| --- | --- | --- |
| `max_parallel_conversations` | 1 | De 1 a 16 conversas distintas. Cada conversa executa um turno de cada vez. |
| `turn_timeout_enabled` | `true` | **Sem limite** desativa o encerramento automático e conserva a duração configurada. |
| `turn_timeout_seconds` | 900 | Duração positiva contada desde o início do turno, inclusive ao aguardar uma resposta no planejamento. |
| `interrupt_grace_seconds` | 15 | De 1 a 60 segundos de espera pela confirmação da interrupção. |
| `max_pending_items` | 50 | Capacidade por destino, somando todas as origens. |
| `max_global_pending_items` | 1024 | Capacidade de toda a instância. |
| `post_turn_results` | `false` | Permite entregar resultados tardios de subagentes nos fluxos compatíveis fora da Web. |

Ampliar ou remover o prazo favorece os turnos em andamento sem reiniciar o
relógio. Reduções, inclusive reativar um prazo finito, valem a partir do próximo
turno. Reduzir vagas preserva execuções atuais. Os dois limites de fila contam
itens pendentes, em execução, aceitos e incertos. Ao reduzir esses limites, os
itens admitidos permanecem e o Gateway recusa novas entradas até haver espaço.

> [!WARNING]
> Com uma única vaga e **Sem limite**, um turno pode bloquear todas as outras
> conversas até concluir ou ser interrompido. Mesmo nesse modo, a espera pela
> confirmação da parada é finita. Em caso de dúvida, a vaga continua ocupada
> até o Gateway confirmar o desfecho ou a perda do processo.

Consulte [os controles da Web](../webui/docs/ui-guide.md#acompanhar-uma-resposta-em-conversas)
para interromper um turno e retomar a fila ou a meta separadamente.

Quando habilitada e certificada, a
continuidade pós-turno acompanha somente filhos ligados ao principal pelo
runtime e entrega resultados como dados para uma continuação coordenada. O
runtime validado permite filho terminar depois do turno enquanto o processo
vive, mas perde a execução ativa do filho ao encerrar o App Server. Não há
promessa de worker durável ou retomada automática depois dessa perda.

Uma outbox local registra tentativas e confirmações; não cria garantia de
entrega única em Telegram ou serviços externos. Timeout após possível envio
permanece incerto e não causa reenvio automático. Consulte os
[contratos detalhados e controles](../onmyoji-daemon/docs/Telegram.md) e o
[relatório de compatibilidade](../onmyoji-daemon/docs/validation/delegacao-app-server.md).

### Migração das opções de execução

Com o serviço parado, a atualização prioriza cada valor válido de
`execution.toml` (esquema 1), depois o valor compatível em `[agent]` ou
`[limits]` do Telegram e, por fim, o padrão da tabela. A publicação do arquivo
do Gateway precede a limpeza do Telegram (esquema 2). Uma nova execução após
falha entre as duas etapas completa a limpeza.

> [!IMPORTANT]
> A migração é automática e definitiva. Remove as chaves transferidas e as
> cópias antigas `config-before-delegation-v1.toml`, sem confirmação nem backup
> de configuração. Valores incompatíveis podem ser perdidos. A proteção dos
> bancos operacionais por snapshot permanece independente.

O banco integrado preserva a localização estruturada na fila durável e no
redirecionamento desde o esquema 3. A pausa da fila Web também fica nesse banco.
O [registro de integração](../onmyoji-daemon/docs/implementation/integracao-delegacao-gateway.md)
distingue a validação do projeto da aplicação posterior à instância.
