# Canal Telegram

O canal Telegram recebe mensagens e anexos e encaminha cada turno ao
[Gateway de Conversas](../../docs/daemon.md), compartilhado com a WebUI.
O serviço inicia o Codex App Server quando necessário e aplica o contexto
de execução da instância.

## Inicialização e pareamento

O pareamento depende do daemon, do Gateway de Conversas e do recebimento
de mensagens pelo bot.

| Verificação | O que confirma |
| --- | --- |
| Serviço ativo no sistema operacional | O processo principal foi iniciado pelo gerenciador de serviços. |
| Controle local do supervisor respondendo | O daemon desta instância aceita consultas e comandos. |
| Gateway de Conversas em execução e bot conectado | O canal Telegram pode receber o PIN de pareamento. |
| Teste controlado do Codex App Server aprovado | O agente executou um turno no contexto configurado. |

O supervisor atende o controle local enquanto inicia os serviços habilitados.
Assim, um módulo ainda inicializando não impede consultar os demais estados.
O setup aguarda a prontidão do Telegram antes de solicitar o PIN; gateway
desabilitado, falha do módulo e erro de acesso ao controle têm diagnósticos
próprios, sem serem resumidos como daemon desligado.

Um conflito na porta HTTP de eventos do agente fica restrito a esse listener e
não impede o Telegram de responder ao pareamento. Consulte **Daemon > Eventos
do agente > Diagnóstico** para identificar o endereço e corrigir a porta; veja
a [disponibilidade do ingresso HTTP](../../docs/eventos-agendamentos.md#eventos-do-agente).

Use **Daemon → Telegram → Gateway de Conversas** para preparar a ativação e
**Owners e comandos > Parear owner** para solicitar o código. As consultas
precisam usar a mesma instância (`CODEX_HOME`) e conta operacional que executa
o Shikigami. Um teste do App Server aprovado, isoladamente, não confirma o
estado do gateway nem explica uma falha de pareamento.

## Localização fixa

O Gateway recebe pontos fixos nativos do Telegram mesmo sem texto e entrega
ao agente latitude, longitude e, quando informada, precisão horizontal como
raio de incerteza em metros. Um venue é normalizado como ponto fixo único,
preservando título/endereço disponíveis como dados do remetente. Isso não
comprova GPS ou presença atual nem autoriza retransmitir o ponto.

Na DM, os dados seguem em `telegram_turn.location`; em grupos, no campo
`location` da mensagem no histórico estruturado. Coordenadas permanecem no
conteúdo de entrada, fora das developer instructions. Valem os mesmos owners,
disparos por menção/reply, tópicos, janela de contexto e isolamento da conversa.

Quando o pedido autorizado exigir devolver um ponto, o agente usa
`telegram_gateway.send_location`, sem arquivo/outbox, com mídia de saída
habilitada. A ferramenta envia um cartão nativo somente à conversa ativa.
Threads antigas preservam seu histórico e podem usar a capacidade temporária
de resposta obtida por `get_channel_state`, através de `telegram.send_location`.
Envios a outros destinos continuam sujeitos ao catálogo e à autorização externa.

Localização ao vivo, tracking e geocodificação ficam fora de escopo. Uma edição
recebida entra como nova revisão identificada da mensagem; não altera uma
entrada já aceita nem desfaz efeitos anteriores.
Um compartilhamento live recebe aviso de tipo não suportado nos contextos de
atendimento autorizados, sem acompanhamento. Veja os contratos, exemplos e
registro de desenvolvimento em [Localização Telegram](telegram-location.md).

## Anexos no workspace

Anexos recebidos pelo Telegram são arquivos de trabalho do agente. Por isso,
o Gateway os mantém obrigatoriamente no workspace configurado do Shikigami, em
`<workspace>/.onmyoji/telegram/attachments/`, com staging transitório em
`<workspace>/.onmyoji/telegram/staging/`.

Eles não devem ser migrados para `configs/`: o agente precisa poder ler,
interpretar, criar, editar, substituir e excluir esses arquivos durante a
conversa, inclusive para devolver uma versão alterada ao usuário. O workspace
continua sujeito às permissões de execução do Codex; o Gateway não concede
acesso adicional fora dele.

Em contraste, o estado privado do serviço — configuração, credenciais,
sessões, logs e metadados operacionais — pertence a
`configs/daemon/services/telegram/` e não é versionado.

## Contexto e procedência

O Gateway separa o contexto confiável do conteúdo enviado ao agente. Para cada
turno, as developer instructions recebem apenas metadados locais: tipo de
conversa, rótulo de confiança da origem, presença de anexos e se o histórico
inclui conteúdo de terceiros não confiável. Esses metadados ficam na fila do
Gateway para sobreviver à execução assíncrona do turno.

Texto, legendas, nomes de arquivos e transcrições não são inseridos nas
developer instructions. Eles seguem como conteúdo de entrada, identificado
por procedência. Uma transcrição de voz informa que é automática e pode conter
erros de reconhecimento; nomes próprios, siglas e termos incomuns exigem
confirmação antes de orientar uma ação relevante.

## Pensamentos

O menu `Canal Telegram` permite definir o padrão de pensamentos aplicado a
novas conversas e a conversas reiniciadas com `/new`: compartilhar ou não os
pensamentos do agente durante o turno e, quando compartilhados, excluí-los ou
mantê-los após a resposta. A configuração individual em `/config` continua
restrita à conversa atual e não é alterada ao modificar o padrão global.

## Cópia e encaminhamento

Mensagens, pensamentos, notificações, menus e arquivos enviados pelo Gateway
permitem cópia, salvamento e encaminhamento por padrão. O Gateway não aplica
`protect_content` automaticamente, nem a códigos temporários de login ou TOTP.
Esses códigos continuam restritos à DM autorizada, com prazo e limpeza próprios.

O agente pode solicitar proteção explicitamente com `protect_content=true` nas
ferramentas `telegram_gateway.send_message` e `telegram_gateway.ask_menu`.
Sem essa solicitação, o parâmetro não é enviado à API do Telegram.

## Configuração na conversa

`/config` confirma o clique antes de processar a alteração; a atualização do
controle não bloqueia o recebimento de novas mensagens do Telegram. A seção
**Execução** permite escolher o modelo e o esforço para a conversa atual.
O Gateway consulta o App Server do Codex instalado e apresenta os modelos
disponíveis para a conta. A lista de esforços acompanha o modelo escolhido.
O setup define os valores padrão da instância. O operador pode restaurá-los
pelo mesmo menu. Instalações anteriores que tinham listas locais de modelos
ou esforços passam a usar o catálogo do Codex.

Enquanto essa consulta ocorre, o controle mostra que está atualizando o
catálogo. Se a API do Telegram, o App Server ou a configuração não puderem
concluir uma ação, o Gateway fecha aquele controle e envia o motivo
operacional sanitizado, junto com a orientação para abrir `/config` novamente.
O diagnóstico também registra as etapas de confirmação, renderização e falha.

## Consumo e franquia do Codex

O owner pode enviar `/usage` na conversa privada, inclusive em um tópico privado,
para consultar a franquia da conta usada pelo Codex da instância. O comando
permanece disponível durante um turno em andamento e não cria uma thread nem
inicia geração. A resposta pode ser copiada ou encaminhada pelo owner.

O Gateway consulta a autenticação com `account/read` e os limites com
`account/rateLimits/read`, usando o App Server da instância. Exibe percentuais
consumidos e disponíveis, duração e próxima renovação das janelas retornadas,
além de plano, créditos adicionais e renovações extras quando esses dados forem
informados. O horário de renovação usa o fuso local do host do daemon e inclui
o deslocamento UTC. Limites de modelos diferentes permanecem separados.

Campos ausentes são apresentados como não informados. O comando não estima
quantidades de tokens, valores monetários ou acesso liberado a partir do
percentual restante, nem consome créditos de renovação. Limites de gastos ou de
uso indicados pelo servidor continuam visíveis mesmo com percentual restante.

Quando o Codex fornece `rateLimitResetCredits.credits`, a consulta apresenta
até 20 cupons individualizados com posição na lista, título seguro, tipo,
estado, data de concessão e vencimento no fuso local do host, inclusive quando
a data é hoje ou o backend declara que o cupom não expira. Uma descrição
sanitizada também é mostrada quando fornecida. IDs opacos não são exibidos.
`availableCount` continua sendo a contagem de referência: o servidor pode
retornar menos detalhes que a quantidade disponível, ou somente a quantidade.
Nesses casos, os vencimentos desconhecidos não são estimados.

App Server desabilitado, falta de login, autenticação por chave de API ou
Amazon Bedrock e versão do Codex sem suporte recebem orientações próprias.
Falhas de comunicação não expõem respostas brutas, e-mails ou credenciais.
Ao atualizar o Onmyōji, reinicie o Gateway para carregar o novo código e
sincronizar o catálogo de comandos dos owners. Se `/usage` ainda receber
literalmente `Comando inválido` na DM do owner, confira a atualização e o
processo que está atendendo o bot.

Contrato de referência: [Codex App Server — Rate limits](https://learn.chatgpt.com/docs/app-server#6-rate-limits-chatgpt).

## Login remoto do Codex

O owner envia `/login` na DM privada (inclusive tópicos privados) para abrir
um menu interativo. O comando **não inicia o login** e não recebe parâmetros.
As opções são **Iniciar login**, **Status**, **Informações da conta atual**,
**Logoff** (com confirmação) e **Fechar**. Durante um desafio aberto, **Cancelar
login em andamento** substitui Iniciar login e Logoff. O status mostra o modo e
o plano; as informações da conta incluem o e-mail, somente quando o Codex
o disponibiliza. Esses detalhes aparecem exclusivamente na DM do owner e
a mensagem permite cópia e encaminhamento.

Iniciar login usa autenticação ChatGPT por código de dispositivo no Codex App
Server da instância. O Gateway transmite somente URL HTTPS validada e código
temporário, sem receber tokens, senhas ou arquivos de credenciais. A
confirmação é recebida de `account/login/completed`. Logoff invoca
`account/logout` e é recusado quando há execuções ou operações pendentes.

A troca da conta não é iniciada enquanto houver execuções ativas ou operações
incertas e suspende novos despachos até seu término. Para essa função, o App
Server deve estar habilitado e a autenticação por código de dispositivo
permitida pela conta/workspace ChatGPT.

### Diagnóstico de latência dos menus

O Gateway registra eventos em `state/daemon/services/telegram/gateway-status.json`,
no campo `diagnostics`, sem conteúdo das mensagens, e-mails ou tokens:
`menu.inbound_age` (aproximação entre a data de envio e a chegada ao Gateway,
com resolução de um segundo), `menu.dispatch` (tempo de processamento local),
`menu.publish` (publicação do menu), `menu.render` (edição após um clique)
e `menu.callback_ack` (tempo até o Telegram confirmar o botão).
`duration_ms` indica milissegundos. Uma diferença grande entre
`menu.inbound_age` e os demais eventos indica atraso anterior ao
processamento; tempos altos de `menu.publish`, `menu.render` ou
`menu.callback_ack` indicam espera nas chamadas à API do Telegram.
A exclusão da mensagem de comando de `/login` ou `/config` ocorre fora
do caminho crítico da publicação do menu.

## Matriz de acesso aos comandos do Telegram

Esta matriz descreve as permissões **efetivamente verificadas pelo Gateway**,
independentemente dos comandos exibidos no menu do bot. **Owner** é o usuário
pareado e cadastrado com esse papel; **Outros** são os demais usuários do
Telegram. `DM` significa conversa privada com o bot.

| Comando | Owner | Outros |
| --- | --- | --- |
| `/new` | DM e grupos: criar ou reiniciar a conversa correspondente. | Somente DM: criar ou reiniciar a própria conversa. |
| `/arquivar` | Arquivar a conversa do agente no chat ou tópico atual após confirmação. | Não permitido. |
| `/desarquivar` | Restaurar a conversa arquivada no chat ou tópico atual após confirmação. | Não permitido. |
| `/excluir` | Excluir o contexto do agente no chat ou tópico atual após confirmação. | Não permitido. |
| `/topic <nome>` | Tópicos de DM e de grupos: renomear o tópico atual, sem iniciar Codex. | Não permitido. |
| `/config` | DM: abrir preferências; grupos: ajustar a janela de contexto com argumentos numéricos. | Não permitido. |
| `/memoria` | Somente DM do proprietário e tópicos privados. Conversar com o agente de memória. | Não permitido. |
| `/memory` | Mesmo acesso e comportamento de `/memoria`. | Não permitido. |
| `/channel` | DM e grupos: cadastrar, identificar e gerenciar canais. | Não permitido, inclusive para solicitar cadastro. |
| `/usage` | Somente DM (inclusive tópicos privados): consultar os limites e o consumo da conta Codex. | Não permitido; nenhuma informação da franquia é consultada ou enviada. |
| `/resetusage` | Somente DM (inclusive tópicos privados): resgatar uma renovação extra mediante confirmação com código temporário. | Não permitido; não consulta nem consome créditos. |
| `/login` | Somente DM (inclusive tópicos privados): menu de autenticação, status, informações da conta e logoff. | Não permitido. |
| `/fila <texto>` | Somente DM: enfileirar uma entrada para o agente. | Não permitido. |
| `/direcionar <texto>` | Somente DM: solicitar direcionamento, se o runtime permitir. | Não permitido. |
| `/cancel` | Somente DM: cancelar o turno atual, preservando a fila. | Não permitido. |
| `/resolver` | DM e grupos: reconciliar ou descartar operações incertas da conversa correspondente. | Somente DM: reconciliar ou descartar operações incertas da própria conversa. |
| `/totp` | Somente DM, quando TOTP estiver habilitado. | Não permitido. |
| `/register` | Somente DM própria: informa que já é Owner. | Somente DM própria: solicita cadastro pendente, sem obter permissões nem iniciar Codex. |
| `/status` | Somente DM própria: identifica a conta como Owner. | Somente DM própria: consulta apenas o próprio status e roles. |
| `/unregister` | Somente DM própria: não altera o Owner. | Somente DM própria: confirma em menu efêmero a retirada do cadastro e revogação dos roles. |
| `/users` | Somente DM própria: menu com filtros, busca, paginação, aprovação de roles, suspensão, rejeição e reativação, com confirmações. | Não permitido. |
| `/pair <PIN>` | Somente DM, com PIN temporário válido. | Somente DM, com PIN temporário válido: realiza o pareamento e concede o papel de owner. |

A relação acima inclui `/pair`, embora ele não seja divulgado no menu permanente.
O PIN é gerado pelo setup, expira e só pode ser consumido uma vez; a sua
validação e consumo são atômicos para impedir pareamentos simultâneos com o
mesmo código. Outros usuários recebem `/new`, `/resolver`, `/register`,
`/status` e `/unregister` no menu privado; o menu do Owner prevalece.
Os três controles de cadastro são processados diretamente pelo Gateway, sem
invocar o Codex. A exibição no Telegram não substitui a autorização no servidor.

O Gateway restringe `/new` e `/resolver` de outros usuários à própria DM,
sem permitir alterar o estado do owner ou de terceiros. O argumento
`/resolver descartar` também é isolado por conversa. `/channel` não pode
ser executado por outros usuários: menus antigos de solicitação não podem
ser confirmados por callbacks. Em grupos, mensagens de terceiros podem
compor o contexto não confiável, mas não autorizam comandos de controle.
O Gateway rejeita `/usage` fora da DM do owner antes de consultar
`account/rateLimits/read`.

`/resetusage` fica restrito à DM do owner, inclusive tópicos privados.
Esse comando agora **somente consulta** a disponibilidade e exibe o retrato
da franquia com cupons e vencimentos que o Codex fornecer. A prévia não gera
código de consumo. Quando há dados suficientes para verificar que o limite
continua atingido, o Gateway prepara uma lista temporária de cupons elegíveis:

1. `/resetusage` — consultar limites, cupons e vencimentos; nenhum resgate.
2. `/resetusage selecionar <número>` — escolher explicitamente um cupom listado.
   O Gateway confirma novamente que o mesmo ID opaco ainda está disponível,
   no prazo e associado à conta anterior quando o `accountId` é fornecido;
   não consome nada. Se o backend
   fornecer **somente a quantidade**, `/resetusage selecionar automatico`
   permite solicitar conscientemente que o Codex escolha o cupom, com aviso
   explícito de que seu vencimento não é conhecido. Essa opção não é aceita
   quando há uma lista individual disponível.
3. `/resetusage confirmar <código>` — autorização explícita com código
   aleatório válido por 2 minutos. Antes da única tentativa de consumo, o
   Gateway faz **outra leitura remota** para comprovar que a franquia ainda
   está esgotada, não há bloqueio financeiro distinto, o `accountId`
   permanece igual quando disponível, há créditos disponíveis e o cupom
   escolhido ainda está válido. O RPC
   `account/rateLimitResetCredit/consume` recebe `creditId` específico
   quando o backend fornece detalhes, além de chave de idempotência.
   `/resetusage cancelar` descarta a seleção ou confirmação.

O Gateway ignora tentativas de executar `/resetusage` por edição de mensagem:
consultar, selecionar ou confirmar exige uma mensagem nova, não editada.
A consulta inicial prepara uma lista por até 5 minutos. Qualquer etapa vencida,
conta alterada, cupom indisponível ou franquia não esgotada fecha o resgate
sem consumir. O Gateway não faz repetição automática quando o resultado de
consumo é incerto. Depois de consumo confirmado, relê os limites. `/usage`
permanece estritamente de leitura e o catálogo de comandos de outros usuários
não inclui `/resetusage`.

### Autocadastro de terceiros — Fase 2

`/register` cria ou renova um pedido `PENDING` no SQLite, somente em DM
própria, e avisa os Owners uma vez por nova solicitação (inclusive após
`WITHDRAWN`). O estado não autoriza conversa, MCP ou destino de saída; uma
repetição não envia novos alertas. Rejeitados e suspensos não se reabrem sem
intervenção do Owner. `/status` consulta exclusivamente o cadastro do próprio
remetente. `/unregister` requer confirmação efêmera de uso único vinculada
ao ID de usuário, conversa, mensagem, revisão e prazo; a retirada limpa roles
e pode ser sucedida por novo `/register`. Falhas de aviso ao Owner não anulam
o registro. Os comandos são ignorados em grupos, DMs de terceiros, mensagens
editadas e mensagens dirigidas a outro bot.

### Administração de usuários — Fase 3

O Owner pode abrir `/users` na própria DM para visualizar pendentes, ativos,
suspensos, rejeitados ou todos; cada categoria mostra registros paginados
(8 por página). O comando `/users texto` procura pelo nome, @username ou ID.
Na ficha, os roles `CHAT_USER` e `NOTIFY_TARGET` podem ser marcados de forma
independente. **Salvar roles e ativar/reativar** exige ao menos um role; para
remover todos, o Owner deve confirmar **Suspender**. **Rejeitar** também exige
confirmação explícita. O menu não gerencia Owners pareados.

Os botões contêm tokens temporários de uso único, associados ao Owner, à DM,
à mensagem e à geração da conversa. A cada decisão, o Gateway confere a
revisão SQLite vista pelo menu, evitando que dois Owners sobrescrevam a
decisão um do outro. O menu expira após quinze minutos e é invalidado em
reinícios. Uma notificação ao usuário é tentada após a transação, sem reverter
o cadastro em caso de falha de transporte.

Mensagens comuns de terceiros continuam sem acionar o agente, mesmo que
o cadastro esteja ativo; a conversação somente será habilitada na Fase 4.
A origem `NOTIFY_TARGET` não gera destinos de saída até a Fase 5.

## Ciclo de vida do contexto Codex

O owner envia `/arquivar`, `/desarquivar` ou `/excluir` no próprio chat ou
tópico para operar sobre a thread Codex vinculada a esse destino. Cada ação
pede confirmação ao mesmo owner e no mesmo destino. O botão expira após dois
minutos. A confirmação confere novamente a geração e o vínculo. Os comandos
também podem ser digitados em grupos e tópicos do bot.

Arquivar pausa a admissão de solicitações para esse contexto, inclusive eventos
que usam o mesmo destino de execução. Restaurar volta a aceitar solicitações
na mesma geração e thread. Enquanto estiver arquivada, use `/desarquivar`
para retomar o histórico ou `/excluir` para iniciar outro. `/new` fica disponível
com o contexto ativo.

As operações exigem uma conversa ociosa. Quando houver turnos, fila, entregas
ou resultados de subagentes pendentes, aguarde a conclusão antes de confirmar.
Se o Codex não confirmar a operação, repita o mesmo comando
para conferir o estado da thread antes de uma nova tentativa. Uma versão do
Codex sem suporte informa a recusa e conserva o vínculo.

Após a exclusão confirmada, o Gateway expurga a cópia local das mensagens,
respostas e anexos recebidos que pertenciam à geração excluída. Preserva as
chaves de deduplicação, recibos e journals independentes de eventos. As
mensagens e o tópico nativos do Telegram, outros destinos e arquivos criados
pelo usuário no workspace permanecem preservados. A próxima solicitação abre
uma nova geração de conversa Codex.

## Conversar com a memória

Abra **/config → Aprendizado → Conversar com a memória** ou envie `/memoria`. Use **Responder** no cartão do assistente para continuar por texto ou áudio. Mensagens soltas seguem para a conversa normal. Os cartões são privados e vinculados ao tópico, à conta e à revisão apresentada. É possível retomar o diálogo pelo menu por 30 dias de inatividade.

- `/memoria ensinar Prefiro relatórios agrupados por mês.` inicia um diálogo independente da fila de aprendizado. Ao responder a uma mensagem sua ou do bot com o comando, o texto selecionado acompanha a orientação como contexto.
- `/memoria consultar`, `/memoria corrigir`, `/memoria esquecer`, `/memoria revisar` e `/memoria testar` permitem consultar regras, pedir ajustes, revisar o catálogo ou simular uma decisão.
- `/memoria analisar` solicita a análise dos turnos elegíveis da conversa atual. Acompanhe a fila em **/config → Aprendizado** e abra **/memoria → Sugestões para revisar** para discutir, aprovar ou descartar as propostas desse tópico. A seleção por resposta respeita a geração, a retenção de até sete dias e o modo de aprendizado em que a mensagem foi recebida.

Peça ajustes respondendo ao cartão da proposta. Para confirmar uma única proposta, responda em texto com “pode salvar assim” ou use o botão. Confira todas as alterações de uma proposta múltipla antes de aprová-la pelo botão. A transcrição de áudio respeita as configurações do canal e exige confirmação por texto ou botão. Excluir o diálogo preserva as regras salvas e as mensagens já entregues pelo Telegram.

> [!IMPORTANT]
> O diálogo usa o escopo global por padrão. Para trabalhar com um projeto, autorize o ID do proprietário do Telegram no painel Web de Memória e escolha **Abrir no projeto** no menu de `/memoria`. Verifique o escopo de cada proposta antes de salvar. O modo **Isolado** bloqueia o assistente. No modo **Desligado**, o ensino explícito continua disponível.

## Menu de comandos do bot

O catálogo central em `telegram_commands.py` publica o conjunto completo de
comandos no chat privado de cada owner:

| Comando | Função |
| --- | --- |
| `/new` | Criar ou reiniciar a conversa atual. |
| `/arquivar` | Arquivar o contexto Codex atual com confirmação do owner. |
| `/desarquivar` | Restaurar o contexto Codex arquivado com confirmação do owner. |
| `/excluir` | Excluir o contexto Codex atual com confirmação do owner. |
| `/topic <nome>` | Renomear o tópico atual diretamente no Telegram. |
| `/config` | Configurar a conversa atual. |
| `/memoria` | Consultar, ensinar, revisar e ajustar memórias globais. |
| `/memory` | Abrir o mesmo agente de memória. |
| `/channel` | Gerenciar canal de envio. |
| `/usage` | Consultar consumo e franquia do Codex. |
| `/resetusage` | Resgatar uma renovação extra da franquia do Codex com confirmação. |
| `/login` | Gerenciar login e conta Codex. |
| `/fila <texto>` | Enfileirar uma mensagem. |
| `/direcionar <texto>` | Orientar o turno em andamento. |
| `/cancel` | Interromper o turno atual, preservando a fila. |
| `/resolver` | Consultar e reconciliar solicitações sem confirmação. |
| `/users` | Administrar solicitações, roles e suspensões, somente na DM do Owner. |
| `/register` | Solicitar cadastro pendente. |
| `/status` | Consultar o próprio cadastro. |
| `/unregister` | Retirar cadastro após confirmação. |
| `/totp` | Obter código de autenticação, quando TOTP estiver habilitado. |

`/pair <PIN>` pertence ao pareamento temporário e não entra no menu permanente.
Variações como `/resolver descartar` são argumentos do comando correspondente.
O teste do catálogo compara os handlers com essa relação para detectar novos
comandos permanentes que ainda não tenham sido incluídos no menu.

Para **outros usuários**, o menu na DM contém `/new`, `/resolver`,
`/register`, `/status` e `/unregister`.
O Gateway publica esse catálogo pelo escopo `all_private_chats`, sem divulgar
comandos administrativos no escopo global do Telegram. O catálogo individual
do owner tem prioridade sobre o escopo geral de DMs.

A sincronização configura o escopo do chat do owner sem idioma e também os
idiomas conhecidos daquele owner, normalizados para duas letras. Isso evita
que uma lista antiga por idioma prevaleça sobre o catálogo geral do chat.
O Gateway preserva os idiomas já observados; quando recebe um novo idioma,
solicita nova sincronização. A API não permite enumerar catálogos de idiomas
desconhecidos, portanto o owner precisa interagir com o bot após trocar de
idioma para que essa variante seja observada. O botão do menu também é
confirmado como menu de comandos. A reconciliação do catálogo dos outros
usuários verifica também a leitura de volta de `all_private_chats`. Nenhuma
dessas operações altera o menu global ou o dos grupos do bot.

A confirmação compara nomes, descrições e ordem dos catálogos retornados
pelo Telegram. O recibo local inclui a revisão conjunta dos catálogos, a
configuração TOTP, owners confirmados, o resultado para outras DMs e pendências. O setup e a CLI só informam sucesso quando
esse recibo corresponde ao catálogo da versão local; um recibo antigo ou uma
tentativa ainda em andamento permanece pendente.

Um worker verifica o menu ao iniciar o Gateway, após reconectar o polling,
ao parear um owner, ao observar novo idioma e a cada cinco minutos. Falhas
têm nova tentativa após um minuto, respeitando um prazo maior informado pelo
Telegram em `retry_after`. Cada rodada tem orçamento de 30 segundos e não
ocupa o recebimento normal de updates. Rodadas parciais retomam os owners
pendentes e o catálogo das demais DMs, preservando confirmações da mesma revisão
até concluir o ciclo. Owners lentos não impedem a tentativa dos demais. O ciclo seguinte
verifica novamente o catálogo de todos os owners. Um ciclo parcial também
expira após cinco minutos, para uma falha persistente não impedir a nova
verificação de quem já havia sido confirmado.

Para solicitar uma verificação imediata, abra **Daemon → Telegram → Owners e
comandos → Atualizar comandos privados**. O diagnóstico lê o recibo em
`state/daemon/services/telegram/gateway-status.json`.

Depois de atualizar os arquivos do Onmyōji, reinicie o daemon completo para
carregar o Gateway e o supervisor novos. Em **Daemon → Processo/Serviço do
Daemon**, use **Processo local → Finalizar/Iniciar** ou **Serviço do sistema
operacional → Reiniciar serviço**, conforme a instalação. A retomada do
processo local pelo atualizador não substitui o reinício de um serviço do SO.

Referência: [Telegram Bot API — comandos e escopos](https://core.telegram.org/bots/api#determining-list-of-commands).

## Paralelismo de respostas

Use **Configurações → Geral → Execução das conversas** para ajustar de 1 a 16
vagas compartilhadas com a Web e os eventos. Cada conversa conserva um único
turno coordenador, sua ordem de entradas e seu contexto. A tela também controla
duração, espera pela interrupção, capacidades da fila e resultados pós-turno.
Veja [opções do Gateway](../../docs/daemon.md#execução-das-conversas) para os
valores e efeitos de cada ajuste em tempo real.

## Mensagens durante trabalho em andamento

O Gateway recebe e registra mensagens mesmo enquanto há um turno em execução.
Downloads e preparação de voz/anexos usam capacidade limitada, preservando a
ordem por conversa; callbacks e controles têm caminho próprio. A fila durável
é deduplicada pela origem do update antes de avançar o checkpoint do polling.
Novas entradas durante um turno são persistidas e roteadas sem notificação
automática de recebimento ou enfileiramento.

A política de entradas e o número de preparadores continuam em
`configs/daemon/services/telegram/config.toml`.

```toml
[agent]
busy_input_policy = "queue"

[limits]
preparation_workers = 4
```

`queue` é o padrão compatível. `steer` permite acrescentar entradas ao turno
ativo quando a capacidade for certificada para o executável efetivo, o input
for suportado e a mensagem vier do owner na DM privada elegível. Grupos e
tópicos continuam com fila nesta evolução. Mudança de modelo/esforço e uma
entrada explicitamente enfileirada estabelecem barreira de próximo turno.
Steering aceito não significa que uma ferramenta já enviada foi interrompida.

| Controle privado do owner | Efeito |
| --- | --- |
| `/fila <texto>` | Preserva a entrada para depois do turno atual, inclusive com política steer |
| `/direcionar <texto>` | Solicita steering; sem suporte ou elegibilidade, fica na fila com indicação da limitação |
| `/cancel` | Solicita interrupção do turno ativo; preserva thread e fila |
| `/resolver` | Consulta e tenta reconciliar operações sem confirmação pela história persistida |
| `/resolver descartar` | Descarta localmente solicitações incertas para liberar a conversa; não repete nem desfaz ações ou entregas externas |
| `/new` | Abre nova geração, invalida trabalho antigo e descarta o contexto para os próximos turnos |

`/fila` e `/direcionar` exigem texto, que pode ser legenda de uma mensagem com
anexos. Os comandos não alteram a política global. Conteúdo, anexos e transcrição
continuam inputs com procedência, sem alterar instruções privilegiadas. Se o
turno terminar durante um steering, somente recusa conclusiva permite levar a
mesma entrada ao próximo turno. Timeout de ACK não é prova de recusa.

## Respostas, pensamentos e conclusão

Comentários e resumos disponibilizados pelo Codex são os “pensamentos” exibidos
pelo canal; não há promessa de acesso ao raciocínio interno completo. Entrar
uma mensagem nova, enfileirar ou direcionar não apaga atualizações do turno.
Desligar compartilhamento impede novas publicações sem apagar retroativamente
as existentes. A preferência de exclusão é aplicada ao fechar aquela execução.

Uma resposta final é um item; a conclusão da execução é `turn/completed`. A
limpeza espera o fechamento do turno e a confirmação da saída final ou aviso
terminal. Se uma entrega estiver incerta, as atualizações permanecem até a
resolução. IDs e limpeza são limitados à conversa, geração, thread e turno
corretos; não usam a geração corrente depois de uma chamada de rede tardia.

O principal pode usar comentários e `telegram_gateway.send_message` para
atualizações ou respostas intermediárias. Ele coordena dependências, acompanha
subagentes e consolida resultados. A conclusão de um filho não é uma nova
autorização do usuário e não encaminha sua fala diretamente ao Telegram.

## Perda de processo e entregas incertas

O App Server é persistente enquanto necessário; thread de histórico e turno de
execução são objetos distintos. Se o processo estiver vivo e o turno anterior
tiver terminado, a próxima entrada inicia outro turno na mesma thread. Se o
processo tiver parado, o Gateway inicializa a conexão, retoma a thread e só
então inicia o turno. Retomar histórico sozinho não gera resposta.

O transporte admite na fila somente as notificações que o Gateway consome:
início e término de turno, itens concluídos e conclusão do login. Deltas de
texto, saídas parciais de ferramentas e notificações legadas não utilizadas são
descartados antes do enfileiramento e não consultam o banco. Respostas RPC,
requisições de ferramentas e eventos locais de recuperação permanecem fora desse
filtro. Isso evita que uma rajada de progresso interrompa o atendimento por
saturação. Os eventos admitidos preservam ordem por thread e os limites de
segurança do transporte. Veja a [validação de pressão de
notificações](validation/telegram-notification-pressure.md).

O checkpoint privado também registra PID, criação nativa, executável e epoch
do App Server antes de iniciar geração. Após crash do Gateway, uma nova abertura
reconcilia esse registro: encerra somente o órfão cuja identidade e instância
coincidam, preserva PID reutilizado e bloqueia se a identidade estiver incerta.
Isso não reconecta stdio nem reinicia uma operação de modelo sem confirmação.

O estado durável registra operações de início/steering, entregas e referências
de recursos. A saída terminal salva passa por `pending`, confirmação `sent` e
`done` após entrega e limpeza concluídas; uma execução encerrada não precisa
iniciar geração novamente para recuperar somente sua entrega. Após crash, uma operação possivelmente aceita não volta cegamente
à fila; fica incerta até reconciliação ou decisão. `/resolver descartar` não
afirma que nada ocorreu: confira os efeitos externos antes de pedir novamente.

> [!IMPORTANT]
> A outbox local não oferece exatamente uma entrega em Telegram ou em MCPs.
> Envio confirmado pode ser reaproveitado pelo recibo; timeout depois de possível
> envio permanece incerto e não provoca reenvio automático.

`/new` incrementa a geração e impede resultados antigos de entrar no contexto
novo. O primeiro despacho da geração seguinte aguarda terminalidade da anterior;
anexos ainda consumidos são liberados somente depois. Uma chamada HTTP já em
voo pode terminar após o reset e continua atribuída à geração antiga.

`/cancel` preserva as entradas ainda na fila e impede continuações de resultados
que aguardavam entrega, mesmo quando o filho já terminou. Se ocorrer durante
síntese de voz ou antes da admissão do envio final, o Gateway entrega o aviso
de cancelamento. Um envio externo já iniciado pode exigir conferência.

A opção `post_turn_results` do Gateway ainda depende dos gates G3, G5 e G7.
Quando habilitado, resultados tardios de filhos conhecidos são acompanhados
segundo o prazo do turno e enviados ao principal na mesma geração.
O certificado atual reprova G6: filhos ativos não sobrevivem à perda do
processo; a próxima interação pode reconciliar o estado interrompido, sem replay
automático. Um resultado já consultado e salvo no Gateway é dado durável: pode
ser apresentado por uma continuação após retomar a thread, sem afirmar que a
execução do filho sobreviveu. Atualizar MCPs/skills/perfis e fechar por ociosidade
só deve ocorrer em ponto seguro, respeitando o trabalho realmente acompanhado.

Consulte o [relatório de capacidades](validation/delegacao-app-server.md) e o
[inventário de implementação e aceite](implementation/delegacao-gateway-subagentes.md)
para distinguir código disponível, prova do runtime e pendências de verificação.

## Continuidade de contexto

Uma conversa mantém a thread persistida do Codex através de reinicializações
do App Server, atualizações de skills, instruções e MCPs. Essas alterações
podem reiniciar o processo para recarregar recursos, mas não iniciam uma
conversa nova. O Gateway atualiza a revisão das instruções após retomar a
thread e só descarta sua referência quando o App Server confirma que ela não
existe mais. Falhas transitórias de retomada ficam registradas para diagnóstico
e são tentadas novamente no próximo turno.

O Gateway também limita o histórico serializado de cada turno por mensagens,
idade e bytes UTF-8. Por padrão, a janela ocupa no máximo 512 KiB, preservando
as mensagens mais recentes, antes do limite de frame de 4 MiB do App Server.
Após 16 novas mensagens, ele agenda a compactação nativa da thread Codex; isso
reduz o contexto acumulado sem abrir outra conversa. Os dois valores podem ser
ajustados em `[limits]` por `context_max_bytes` e
`context_compaction_message_interval` (`0` desabilita a compactação preventiva).
Uma compactação recusada não repete nem invalida o turno já concluído.

No Linux, o checkpoint também aceita o lançador JavaScript do Codex sob Node. Antes de registrar ou recuperar, verifica o script e seus argumentos, além da identidade nativa, criação e hash do processo. Se o wrapper ainda estiver vivo após uma interrupção, a recuperação bloqueia outra abertura e requer intervenção do operador: encerrar apenas o Node não comprova o término de eventual filho nativo. Se a identidade estiver inacessível ou alterada, o encerramento automático também é bloqueado. O diagnóstico registra apenas a etapa e o código operacional, sem conteúdo de mensagens ou erro bruto.

`/new` é a forma explícita de descartar o contexto. Quando já existe uma thread
Codex vinculada à conversa, o Gateway responde **Conversa reiniciada.**; sem
vínculo anterior, responde **Nova conversa criada.**. O comando prepara o
contexto local sem iniciar o Codex: a nova thread Codex só é criada na próxima
mensagem que exigir processamento. Cada tópico direto do Telegram também é
uma conversa independente, embora pertença à mesma DM.

Se a conexão autenticada com o Telegram falhar durante a inicialização, o
supervisor marca o Gateway como indisponível e tenta iniciá-lo novamente em
segundo plano. Uma inicialização que não ficou pronta é encerrada antes da nova
tentativa, para não deixar processos sem endpoint de controle.

## Nome dos tópicos no Telegram

O owner pode enviar `/topic amendoim` dentro de um tópico para alterar seu título
para **amendoim**. O Gateway executa a alteração diretamente no Telegram,
inclusive em tópicos privados criados pelo usuário, sem chamar o Codex. O nome
deve conter de 1 a 128 caracteres após remover espaços nas extremidades; sem
nome, o Gateway informa o uso do comando.

O comando renomeia somente o tópico em que foi recebido: não altera o título
da DM inteira, não cria um tópico e não reinicia o contexto Codex. Se ainda não
existe thread Codex vinculada, ela continua sendo criada sob demanda pela próxima
mensagem que exigir processamento. Em chats sem tópico, o Gateway informa que
o comando precisa ser executado em um tópico.

O comando atende aos tópicos privados do bot e aos tópicos de fóruns de
grupos. Tópicos de mensagens diretas de canais do Telegram não são
compatíveis com essa operação.

Em grupos, a alteração também depende das permissões do bot no Telegram. Tópicos
comuns usam `editForumTopic`; o tópico Geral de um fórum usa
`editGeneralForumTopic`. A confirmação só é enviada após o Telegram aceitar a
alteração, e o catálogo local passa a refletir o novo nome. Um alias escolhido
manualmente em `/channel` continua sendo apenas a identificação local do canal.

> [!NOTE]
> `/new` administra o vínculo com o Codex. `/topic` altera o título visível no
> Telegram e preserva esse vínculo e a geração da conversa.

## Migração e rollback local

A [migração das opções de execução](../../docs/daemon.md#migração-das-opções-de-execução)
preserva as opções válidas do canal e elimina os backups da configuração
substituída. O snapshot `gateway-before-delegation-v<versão>.sqlite3` de um
banco anterior com dados continua em `state/`. O snapshot é privado da instância.

A abertura reserva exclusividade antes de migrar e recusa um banco de versão
futura antes de alterar configuração ou tabelas. No desligamento, essa posse
permanece até a saída do processo: callbacks, preparadores e HTTP antigos ainda
podem terminar. Uma nova instância deve aguardar essa saída. Entradas reservadas
que comprovadamente não chegaram ao transporte permanecem na fila para a retomada.

Desde o esquema 3, o banco integrado preserva também localização estruturada
na fila, inclusive após reinício e no redirecionamento ao turno ativo. A
configuração continua no esquema 2. A migração de um banco 2 com entradas
preserva seu snapshot antes de acrescentar essa coluna; um leitor anterior
deve recusar o esquema 3. Localizações de entradas encerradas seguem o expurgo
de payloads após sete dias, sem eliminar registros incertos necessários à
reconciliação.

A versão nova aceita configurações 1/2 durante a transição; a versão antiga
recusa esquema 2 em vez de transformar operações incertas em replay. Prefira
rollback funcional desabilitando steering e pós-turno na versão capaz de ler o
banco novo. Downgrade exige parar admissão, reconciliar operações e restaurar
configuração e banco consistentes, sob controle do operador. Restaurar snapshot
não desfaz ações externas e pode reapresentar updates antigos: não reative
consumo antes dessa reconciliação.

## Figurinhas do agente

O Gateway pode disponibilizar figurinhas pré-cadastradas ao agente na conversa
ativa. Os arquivos e o catálogo versionável ficam em
`configs/daemon/services/telegram/stickers/`. O catálogo associa um ID estável,
o nome local do arquivo e o contexto que explica quando a figurinha representa
uma resposta adequada.

O agente consulta somente IDs e contextos e envia uma opção cadastrada pelo
ID; não recebe acesso a caminhos locais, arquivos arbitrários ou `file_id` do
Telegram. Arquivos sem contexto, links, caminhos externos, arquivos ausentes
ou formatos não suportados não são publicados. O Gateway aceita `.webp`,
`.tgs` e `.webm`, envia a mídia por `sendSticker` e mantém o mesmo controle de
autorização aplicado à mídia de saída.

Por padrão, a figurinha complementa a resposta textual. Quando ela for a
resposta completa, o agente informa `delivery: "only"` em `send_sticker`; o
Gateway suprime o texto final somente depois de confirmar o envio da
figurinha. Isso evita que uma falha ou ausência acidental de resposta seja
interpretada como uma resposta somente visual.

O menu também pode converter imagens estáticas PNG, JPG, JPEG ou WebP para uma
nova saída WebP. A conversão preserva o original, centraliza a imagem em uma
tela transparente de 512×512 pixels e procura atingir 256 KiB sem substituir
um arquivo existente. A saída ainda exige cadastro e contexto antes de ser
oferecida ao agente. Arquivos `.tgs` e `.webm` não são convertidos pelo menu,
pois animações vetoriais e vídeo têm requisitos próprios.

O cadastro e a edição selecionam uma figurinha por vez. O setup valida o ID e
o contexto, de até 240 caracteres, antes de gravar imediatamente o catálogo;
uma entrada inválida não afeta os demais arquivos pendentes.

## Respostas em texto e menus

Respostas do agente são convertidas de um subconjunto simples de Markdown para
HTML seguro do Telegram. O Gateway aceita negrito, itálico, sublinhado,
tachado, links e citações, escapa qualquer HTML de origem e divide mensagens
longas sem descartar o começo ou o fim da resposta. A [Bot API do
Telegram](https://core.telegram.org/bots/api#formatting-options) suporta
formatação HTML e o parâmetro `parse_mode` em mensagens de texto.

Linhas iniciadas por `> ` são exibidas como citações. Por exemplo,
`> **Objetivo**` produz uma citação com **Objetivo** em negrito, preservando
os caracteres do conteúdo e removendo somente o marcador de citação. A
síntese de voz recebe apenas o texto da citação, sem a marcação visual.

Menus interativos são publicados somente em conversas privadas, pois a
validação do callback exige o owner dessa conversa. Em grupos e tópicos, a
ferramenta não é entregue ao agente; envio de mensagens e arquivos continua
restrito à conversa ativa.

## Voz

Transcrição e síntese usam o perfil compartilhado do MCP EccoVox. Selecione o perfil em **EccoVox › Gateway › Telegram**. Ao confirmar o vínculo, o portal autoriza a leitura e a escrita no staging do Telegram se o perfil precisar desse acesso. O setup do Telegram grava as mesmas preferências de voz do canal. [Configuração do EccoVox](mcp-eccovox.md)

Mensagens de voz (`voice`) recebem uma transcrição automática ou um estado de
indisponibilidade com motivo e código, preservados junto ao anexo e enviados ao
agente tanto no início do turno quanto em entradas adicionais:

| Motivo | Situação | Orientação de resposta |
| --- | --- | --- |
| `not_configured` | Nenhum perfil selecionado, perfil ausente/desabilitado ou configuração inválida (`profile_unavailable`, `invalid_config`). | “O suporte a mensagens de áudio e transcrição não está configurado nesta instância. Envie a mensagem em texto.” |
| `unsupported` | O endpoint de transcrição do runtime responde HTTP 404, 405 ou 501 (`transcription_unsupported`). | Informar que a instância não oferece suporte à transcrição e pedir texto. |
| `failed` | Falha de conexão, timeout, transcrição vazia, restrição de arquivo ou outra falha de processamento. | Informar a falha de transcrição e oferecer texto ou nova tentativa. |

> [!IMPORTANT]
> Reenviar áudio não resolve ausência de configuração ou suporte. O agente
> recebe essa orientação explicitamente. A opção **Permitir respostas sintetizadas** controla a voz na saída. Com um perfil vinculado, os controles de transcrição de mensagens de voz e de arquivos de áudio são independentes da síntese.

Para debug, consulte `state/daemon/services/telegram/gateway-status.json`.
O evento `voice.transcription_unavailable` em `diagnostics` registra a etapa
`transcription`, o motivo, o código do erro, a classe da exceção, o hash da
conversa e, quando disponível, o status HTTP. `last_error_code` preserva o
código EccoVox mais recente. O diagnóstico não inclui o conteúdo, o caminho
do áudio, a URL do serviço nem o texto livre da exceção. O histórico conserva
os últimos 100 eventos e os contadores acumulados por evento.
