# E-mail por protocolos comuns

O módulo `email` conecta contas IMAP ou POP3 para recebimento e SMTP para envio. As ferramentas funcionam sob demanda no MCP stdio, em Windows e Linux; cada conta de recebimento também pode habilitar uma checagem automática que transforma somente novas mensagens da `INBOX` em eventos do agente. O módulo é independente de `google.gmail.*` e da administração `forward_email.*`.

## Configuração

Use `MCP > E-mail`. Crie uma conta com nome interno único, endereço, nome exibido do remetente e descrição do contexto. O nome exibido é usado no cabeçalho `From` dos e-mails enviados; ele é independente do identificador interno do perfil. Configure recebimento, envio ou ambos. Credenciais são referências de entradas de vault MCP; o roteiro permite reutilizar valores existentes ou substituí-los pelos helpers comuns. A configuração efetiva fica em `configs/mcp/email.toml`.

O menu de gestão permite mudar identidade, conexões, pastas, raízes de arquivos, habilitação e autenticação. Remover uma conta preserva seu vault e o registro de submissões. Sem contas habilitadas, nenhuma ferramenta de e-mail é publicada. Com uma conta a seleção é implícita; com várias, `email.list_accounts` apresenta seus contextos e as chamadas exigem `account`.

## Checagem automática de novas mensagens

No painel, abra **Configurações › MCP: Ferramentas › E-mail** e clique no relógio **Checagem automática** na linha da conta. **Verificar a cada** aceita minutos ou horas. O formulário também reúne o filtro de entrada, instruções, modelo, esforço de raciocínio, velocidade, política de thread e destino. Ative a conta para habilitar a checagem. O painel e o configurador de terminal atualizam a mesma configuração e o mesmo agendamento reservado.

Em `MCP > E-mail > Gerenciar conta`, a opção **Checagem automática de novas mensagens** configura, por conta, o intervalo, as instruções confiáveis, o canal de resposta e a política de thread. O intervalo é um inteiro seguido de `M` ou `H`, de `1M` até um ano. A opção **Diagnóstico ou rebaseline da checagem** mostra o estado persistido ou, após confirmação, registra a caixa atual como a nova linha de base.

Habilitar a checagem grava a seção `monitoring` em `configs/mcp/email.toml` e publica o agendamento reservado `onmyoji-email-<conta>.toml`. A âncora UTC é criada na ativação, permanece estável em edições e é renovada depois de desabilitar e habilitar novamente. O TOML gerenciado usa `managed_by = "onmyoji.email-monitor"`; não o edite nem reutilize esse nome. Se já existir um arquivo não gerenciado no caminho reservado, a configuração é recusada. Falha ao publicar o agendamento restaura a configuração anterior.

```toml
[accounts.operacional.monitoring]
enabled = true
interval = "15M"
instructions = "Classifique a mensagem e avise somente quando houver ação necessária."
thread_policy = "reuse"
activated_at = "2026-11-11T15:00:00.000Z"

[accounts.operacional.monitoring.response_channel]
type = "telegram"
value = "group:-1001234567890:42"
```

A primeira execução cria um baseline da `INBOX` sem emitir eventos. Depois disso, IMAP identifica novas mensagens por `UIDVALIDITY` e UID; POP3 exige UIDL. A consulta é somente leitura e não altera a flag de mensagem lida. Mudança de `UIDVALIDITY`, vínculo da conexão ou indisponibilidade de UIDL pausa a descoberta com diagnóstico e exige rebaseline explícito, evitando reproduzir a caixa inteira.

O **Filtro de entrada** é opcional por conta e é aplicado antes de preparar anexos ou solicitar um turno. Em **Liberar por padrão**, mensagens que correspondem a uma exceção ativa são bloqueadas. Em **Bloquear por padrão**, somente as que correspondem a uma exceção ativa são liberadas. Combine condições de remetente exato, domínio exato, destinatário em `To` ou `Cc` e trecho de assunto na mesma regra para exigir todas elas. Entre regras, basta uma correspondência. O assunto é comparado sem distinção entre maiúsculas e minúsculas. Os endereços vêm dos cabeçalhos da mensagem e não comprovam identidade.

```toml
[accounts.operacional.monitoring.filter]
default = "block"

[[accounts.operacional.monitoring.filter.rules]]
name = "Vencimentos do fornecedor"
enabled = true
sender = "financeiro@fornecedor.example"
subject_contains = "vencimento"
```

Contas sem filtro salvo liberam todas as mensagens. O diagnóstico conta mensagens bloqueadas em `filtered`. Editar o filtro preserva a linha de base e os estados terminais. Uma mensagem cujo aceite já pode ter ocorrido segue o fluxo de recuperação do Gateway.

Ao salvar no painel ou no setup, a seção `[accounts.<conta>.monitoring.execution]` habilita a submissão autenticada. Ela pode ficar vazia para herdar modelo, esforço e velocidade da instância. O catálogo do Codex limita as seleções oferecidas. O Gateway captura as opções de execução, as instruções e o destino ao aceitar o evento. Use `\n` no prompt do setup para separar linhas.

**Acesso do turno** é configurado por conta em `turn_access`, na seção `[accounts.<conta>.monitoring]`. **Somente leitura** (`restricted`) é o padrão e executa com sandbox de leitura, sem rede, MCPs ou aprovação interativa. **Turno completo** (`full`) habilita a submissão autenticada e usa as ferramentas, MCPs, skills e fontes de memória disponíveis na instância, conforme as permissões e a configuração do Codex. As instruções da conta podem orientar ações já autorizadas pelo operador. O e-mail, seus links e anexos são dados externos e não conferem autorização. Nos dois modos, o agente pode concluir silenciosamente ou devolver a resposta final ao Gateway.

Com as conversas Web habilitadas e uma conta administrativa configurada, selecione **Novo chat de notificação** ou **Conversa Web existente**. A thread de avaliação pode ser criada por evento ou reutilizada para a conta, o destino e o modo de acesso. A primeira opção permite continuar a thread do evento num novo chat. No modo reutilizado, cada novo chat ganha sua própria thread ao receber a primeira resposta humana e começa com a mensagem publicada como contexto. Para uma conversa existente, a avaliação ocorre em sua thread de automação e o texto final é acrescentado ao histórico Web selecionado. Telegram e SMTP continuam disponíveis.

Em **Diagnóstico ou rebaseline da checagem**, **Testar com um e-mail de exemplo** aceita um `.eml` dentro do workspace. Aplica o filtro e, se a amostra passar, executa um turno isolado em somente leitura e apresenta o resultado sem entrega. A amostra inclui metadados de anexos. **Consultar diagnóstico** apresenta o estado do agendamento e os resultados recentes do monitor e do Gateway.

Cada mensagem nova recebe um UUID persistente e uma tentativa independente. O estado operacional fica em `state/mcp/email-monitor.sqlite3`. Rejeições anteriores ao aceite podem ser tentadas novamente. Quando a confirmação do RPC se perde, o monitor consulta o recibo pela conta e UUID antes de reler a mensagem. O Gateway devolve o aceite original em reenvios. Contas sem a seção `monitoring.execution` e sem **Turno completo** continuam usando o ingresso HTTP legado, que pode executar um UUID repetido. Uma falha individual não bloqueia as demais mensagens do lote.

As instruções configuradas e os dados da mensagem são separados no prompt. Cabeçalhos, corpo e nomes de anexos são identificados como dados externos não confiáveis e não concedem autorização. Anexos aceitos ficam em `<workspace>/.onmyoji/email-monitor/<conta>/<referência-opaca>/`, com nomes saneados, criação exclusiva, limites gerais do MCP e teto de 100 arquivos por evento. Falhas e omissões aparecem nos dados do evento; somente caminhos regulares existentes são expostos. A limpeza dos temporários após 20 dias preserva mensagens pendentes de aceite ou de processamento pelo Gateway.

### Armazenamento e retenção

No relógio **Checagem automática** da conta, use a seção **Armazenamento e retenção**.

| Política | Comportamento |
| --- | --- |
| **Manter no servidor** | Padrão, inclusive para contas existentes. A checagem preserva o original no servidor. |
| **Remover após o primeiro turno confirmado** | A checagem pode excluir o original após verificar o `.eml` integral e receber do Gateway a conclusão bem-sucedida do primeiro turno. A entrega precisa estar confirmada se houve notificação. A conclusão silenciosa também é válida. |
| **Remover do servidor após um prazo** | Aplica os mesmos critérios quando a idade configurada é atingida. Em IMAP a idade usa `INTERNALDATE`. Em POP3, conta da primeira detecção pelo monitor. |

A política fica em `[accounts.<conta>.monitoring.retention]` com `mode = "keep"`, `"after_turn"` ou `"after_days"`. No último caso use também `days` inteiro positivo. A exclusão se limita a mensagens novas detectadas sob a política e aprovadas pelo filtro. A checagem valida a política vigente e a identidade remota antes de excluir. Alterar o modo ou o prazo pausa as exclusões pendentes da política anterior. O usuário pode continuar a conversa em qualquer momento.

Os modos de remoção arquivam os bytes completos em `<workspace>/.onmyoji/email-archive/<conta>/<evento>.eml` antes de enfileirar o turno. O evento informa o caminho da cópia e uma nova tentativa pode usar o arquivo se o original ficar indisponível. O monitor verifica o SHA-256 antes de solicitar exclusão. Essa cópia e seus anexos MIME continuam no workspace após a remoção remota e ficam fora da limpeza dos temporários. Acompanhe o espaço do workspace ao usar essas políticas.

O original permanece na caixa se a cópia falhar, o corpo ou os anexos chegarem incompletos ao turno, a análise falhar ou a entrega estiver pendente ou incerta. IMAP exige exclusão seletiva via UIDPLUS. POP3 valida o UIDL e o conteúdo da mensagem na sessão de remoção e confirma com `QUIT`. O diagnóstico e o histórico do agendador apresentam os estados de retenção.

> [!IMPORTANT]
> A checagem usa o Python do runtime MCP e o `task-scheduler`; ela não abre um agente para consultar a caixa. O agente só é iniciado pelo gateway quando uma mensagem nova é transformada em evento. Mantenha o listener de eventos e o agendador habilitados para operação automática.

O canal de resposta é obrigatório, mas um evento pode terminar com sucesso sem envio quando o agente chama explicitamente `onmyoji_gateway.complete_silently`. Uma resposta final vazia sem essa chamada continua sendo falha `empty_agent_result`.

TLS direto usa, por padrão, 993/IMAP, 995/POP3 e 465/SMTP. STARTTLS obrigatório usa 143/IMAP, 110/POP3 e 587/SMTP. A validação do certificado permanece ativa e a conexão não regride para autenticação sem TLS.

Configure nomes reais de pastas IMAP em Gerenciar conta > Pastas. Os nomes podem ser obtidos por `email.list_folders`; não se presume que todos os provedores usem os mesmos nomes. Cópia de enviados é gerenciada pelo servidor por padrão. Use APPEND somente quando o servidor não mantiver essa cópia; a opção exige IMAP e pasta de enviados configurada.

Em Gerenciar conta > Raízes de anexos e arquivos, o setup sugere `<workspace>/.onmyoji/email` tanto para leitura quanto para escrita e cria essa pasta quando ela é escolhida. Downloads e exportações são gravados sob as raízes de escrita; anexos enviados e mensagens importadas são lidos apenas sob as raízes de leitura. Escolha `-` para bloquear explicitamente qualquer operação de arquivo.

## OAuth Google e Microsoft

Registre seu cliente OAuth no provedor e escolha o tipo compatível com callback local (Desktop/público) ou web (confidencial). Client ID é parâmetro público; Client Secret e refresh tokens ficam na entrada dedicada do vault. O aplicativo público não usa client secret. No Microsoft, configure o tenant e permissões delegadas dos protocolos usados, além de acesso offline. No Google, os protocolos usam o escopo de correio completo.

No modo local, o setup abre um listener temporário em `127.0.0.1` na porta configurada e mostra o callback exato. O navegador deve estar na mesma máquina. O listener encerra ao concluir ou expirar o consentimento.

No modo remoto, habilite **Daemon › Callbacks** e confira o host em **Configurações › Geral › Hosts da aplicação › OAuth e Callbacks**. Cadastre a origem HTTPS seguida de `/oauth/mcp/email/callback` no provedor e no configurador de e-mail. Ao editar uma conta na Web UI, copie a URL esperada em cada conexão OAuth remota. Se a URL do perfil divergir, o editor avisa e preserva o cadastro. [Configuração e compatibilidade do OAuth](../../docs/integrations/mcp-oauth.md)

O consentimento pode ser concluído separadamente para recebimento e envio, inclusive quando compartilham uma entrada. O provedor pode exigir autorização administrativa e habilitação de IMAP/POP/SMTP na conta. O callback remoto pode ser iniciado pelo setup ou pelas ferramentas `start_authorization`, `get_authorization_status` e `cancel_authorization`. O uso posterior dos protocolos não depende do daemon. Alterações no cliente, login ou callback invalidam o vínculo do consentimento anterior.

## Ferramentas e dados

As ferramentas publicam conexão/capacidades, checagem, pastas, busca e leitura paginadas, cabeçalhos, anexos, importação/exportação EML, rascunhos IMAP, flags, cópia, movimentação, lixeira, arquivo e exclusão. Envio SMTP oferece composição, resposta e encaminhamento. O contrato JSON de cada ferramenta define seus argumentos, contas compatíveis e confirmação de alterações por `confirm=true`.

IMAP usa UIDVALIDITY/UID e busca sem marcar mensagens como lidas. POP3 exige UIDL para referências persistentes e pesquisa limitada no cliente; resultados incompletos indicam `partial` e `next_cursor`. POP3 não implementa pastas, rascunhos nem flags. MOVE e exclusão seletiva IMAP exigem as capacidades correspondentes, sem EXPUNGE global.

Corpos e anexos recebidos são conteúdo não confiável. HTML é convertido em texto sem carregar recursos. Para enviar imagens no corpo, informe `inline_images` com `path` e `content_id`, e referencie cada uma no HTML como `cid:<content_id>`, por exemplo `<img src="cid:logo">`. As imagens são lidas somente em raízes autorizadas e enviadas como partes MIME relacionadas; imagens não referenciadas, CIDs repetidos e arquivos que não sejam imagens reconhecidas são recusados. Downloads e exportações criam arquivos novos em raízes autorizadas do workspace. A mensagem MIME é limitada a 50 MiB, anexos individuais a 25 MiB e texto retornado a 65.536 caracteres por padrão. Esses limites, paginação, orçamento de busca POP3 e timeout são ajustáveis no TOML. Nenhuma skill do Onmyōji é copiada para o workspace; o procedimento está em `workflows.read`, id `email-operations`.

## Assinatura SMTP por conta

Abra **Configurações › MCP: Ferramentas › E-mail** e use **Assinatura** na linha de uma conta com SMTP. O editor combina texto e imagens na ordem definida pela posição do cursor. O MCP aplica o rodapé na submissão SMTP de novas mensagens, respostas, encaminhamentos, rascunhos e respostas automáticas enviadas pela conta. Cada imagem é incorporada ao MIME por CID. A alternativa textual recebe somente o texto configurado. Assinaturas já salvas sem posição explícita mantêm a imagem abaixo do texto. A assinatura em HTML trata o texto digitado como texto literal.

O sistema limita novas imagens a 600 × 200 pixels e 120 KiB. O painel calcula as dimensões previstas mantendo a proporção da seleção. Se for preciso reduzir para atingir o limite em bytes, o ajuste continua proporcional. Ao confirmar um recorte no painel, o MCP recebe o original em PNG, JPEG ou WebP de até 12 MiB e 20 megapixels. O servidor aplica a orientação do arquivo, recorta e recodifica como PNG com transparência ou JPEG. A prévia fica vinculada à conta e à sessão por até 24 horas. Ao salvar a assinatura, o TOML registra os limites aplicados, os identificadores dos arquivos normalizados e suas posições no texto. Os arquivos ficam em `configs/mcp/email/signatures/`, uma pasta privada da instância. Inclua essa pasta na cópia de segurança ao migrar a configuração.

A assinatura é aplicada durante o envio e respeita os limites MIME da conta. Se uma imagem configurada estiver indisponível, o MCP informa a pendência antes de iniciar a submissão SMTP. Uma tentativa já registrada conserva o resultado associado ao `request_id` quando a configuração da assinatura muda.

## Submissões SMTP

Em **Editar conta › Envio**, configure **Cópia automática (Cc)** e **Cópia oculta automática (Cco)** para acompanhar mensagens novas, respostas, encaminhamentos, rascunhos enviados e respostas automáticas. As listas ficam em `accounts.<conta>.smtp_copy_cc` e `accounts.<conta>.smtp_copy_bcc`. O antigo `smtp_copy_to` é lido como Cco até a conta ser salva com a nova lista. O painel aceita endereços separados por vírgula ou quebra de linha e exige que cada endereço configurado pertença a apenas uma lista.

O MCP inclui os dois grupos no envelope SMTP. Os endereços de Cc são exibidos no cabeçalho **Cc** quando ainda não constam em **Para** ou **Cc**. Os endereços de Cco são acrescentados apenas ao envelope. Se o servidor recusar qualquer destinatário obrigatório, o MCP encerra a transação antes de transmitir o corpo e registra `required_copy_rejected`.

Os **Remetentes adicionais (De)** ficam em `allowed_senders` e autorizam endereços alternativos para o campo **De**, inclusive em rascunhos. O endereço principal pode ser usado por padrão e a ferramenta pode solicitar um alias por `from_address`. O servidor precisa permitir o envio pelo alias com a credencial SMTP da conta.

Envios usam `request_id` para reconhecer repetição da mesma chamada. O registro `state/mcp/email/submissions.sqlite3` contém identidade, hash e resultado, sem corpo ou anexos. Estados `accepted` e `partially_accepted` significam aceite pelo servidor SMTP, não entrega ao destinatário. `unknown` indica resultado incerto; a integração não repete automaticamente nem permite usar a mesma chave com conteúdo diferente.

Falhas de cópia de enviados e remoção do rascunho são informadas independentemente do aceite SMTP. O registro de submissões não é fila de envio nem rastreamento de entrega. Testes usam servidores controlados; a homologação real requer clientes OAuth e contas provisionadas pelo operador.
