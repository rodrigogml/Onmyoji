# Configuração do MCP de e-mail no portal

**Configurações › MCP: Ferramentas › E-mail** abre `?section=mcp-email`. O atalho no menu principal fica em **Integrações MCP**. O portal já lista, cadastra, edita, testa, ativa, inativa e remove contas. O cadastro usa a referência de uma entrada KeePass para autenticação por senha. Nas contas existentes, mantém a configuração OAuth e a checagem automática. O consentimento OAuth e a edição do agendamento ainda são feitos pelo configurador.

O painel administra as contas do módulo `email` do Onmyōji. Cada conta pode receber por IMAP ou POP3, enviar por SMTP ou combinar os dois. OAuth para os protocolos de correio pertence a este fluxo. A integração `google.gmail.*` e a administração `forward_email.*` têm escopos próprios. [Contrato do MCP de e-mail](../../onmyoji-daemon/docs/mcp-email.md)

## Layout e navegação

1. **E-mail** abre com o catálogo **Contas de e-mail** em toda a largura. Cada linha mostra o nome interno, o endereço, os protocolos configurados e o estado da conta. **Adicionar conta** é a ação primária do rodapé. Com o catálogo vazio, a mesma ação aparece ao lado da orientação inicial. Se a consulta falhar, mostre a causa conhecida e **Tentar novamente**.
2. **Editar** abre o diálogo diretamente na conta. **Testar** atualiza o resultado da linha e oferece o detalhamento por conexão. O menu de ações reúne **Ativar** ou **Inativar**, **Checagem automática** quando houver recebimento e **Remover**. As ações secundárias ficam junto à conta que afetam.
3. Em desktop, disponha campos relacionados lado a lado, como servidor e porta. No celular, empilhe os campos e adapte a linha da tabela para duas faixas, com identificação e estado acima das ações. Em 320 px o conteúdo e o rodapé devem caber sem rolagem horizontal. Use os ícones, tabelas alternadas, diálogos, foco e notificações do portal. O texto acompanha os estados para que a interpretação independa da cor. [Guia da interface Web](ui-guide.md)

O catálogo é a entrada principal. Os detalhes da conta permanecem no diálogo e opções avançadas podem ser expandidas conforme a conexão escolhida. Ao fechar o diálogo, restaure o foco na ação de origem. Em erros de validação, preserve os campos editados e leve o foco ao primeiro campo que exige atenção.

## Cadastro e edição

| Ordem | Área | Campos e comportamento |
| --- | --- | --- |
| 1 | Identidade | Nome interno único e estável depois de salvo, endereço, nome exibido no remetente e descrição de quando o agente deve usar a conta. Remetentes alternativos ficam em **Opções avançadas**. |
| 2 | Recebimento e envio | Ofereça **Receber**, **Enviar** ou **Receber e enviar**. Para receber, sugira IMAP e explique que POP3 consulta a caixa de entrada sem pastas. Para enviar, configure SMTP. Por conexão, peça servidor, tipo de TLS, porta e usuário, sugerindo o endereço como usuário. Sugira as portas do protocolo e do tipo de TLS quando o operador ainda não informou uma porta manualmente. |
| 3 | Autenticação | Mostre o estado por conexão. Permita selecionar perfil e entrada KeePass ou configurar uma nova referência. Quando fizer sentido, ofereça reutilizar a referência do recebimento no SMTP. Uma credencial existente aparece mascarada. A substituição exige a ação **Alterar credencial**. |
| 4 | Opções avançadas | Para IMAP, permita consultar as pastas após validar a conexão e selecionar os nomes reais de entrada, enviados, rascunhos, lixeira e arquivo. Quando houver envio, mantenha a cópia de enviados gerenciada pelo servidor como padrão. A opção de copiar via IMAP requer recebimento IMAP e pasta de enviados. Separe as raízes de leitura e de escrita de anexos e arquivos no workspace e permita bloqueá-las. |
| 5 | Revisão e ativação | Resuma os protocolos, a autenticação e o estado desejado. Ofereça **Testar conexão**, **Salvar como inativa** e, após validar as conexões escolhidas, **Salvar e ativar**. Na edição, mantenha a configuração vigente em uso até o servidor confirmar o salvamento. Mudanças em servidor, segurança, usuário ou credencial exigem novo teste daquela conexão para ativação. |

O teste executa no runtime MCP e mostra resultado independente para cada conexão configurada. Diferencie falhas de resolução, conexão, certificado e autenticação. Use uma verificação de leitura sem alterar mensagens para IMAP ou POP3 e um teste de sessão e autenticação para SMTP. Um envio de teste, se disponibilizado, é uma ação separada com destinatário explícito e confirmação. Informe o aceite do servidor SMTP como resultado da submissão.

### Assinatura no painel

A ação **Assinatura** da conta SMTP abre o editor de texto e imagens. O botão de foto abre um diálogo sobreposto que mostra os limites e a resolução prevista para o recorte. As alças redimensionam a seleção e o centro permite movê-la. Ao confirmar cada recorte, o painel envia o original e as coordenadas ao runtime. O runtime devolve uma prévia autenticada com os pixels definitivos. O editor insere a imagem na posição do cursor e a conta recebe as referências ordenadas ao salvar. No envio, o MCP incorpora as imagens por CID. [Contrato da assinatura SMTP](../../onmyoji-daemon/docs/mcp-email.md#assinatura-smtp-por-conta)

Os diálogos de assinatura e recorte acompanham a área visível quando o teclado virtual abre. O cabeçalho e as ações continuam acessíveis enquanto o corpo do diálogo rola.

### Cópias automáticas

Nos campos SMTP de cada conta, apresente **Cópia automática (Cc)** e **Cópia oculta automática (Cco)** como campos de texto multilinha do formulário. Aceite vírgula e quebra de linha como separadores, indique a posição de endereços inválidos e destaque conflitos entre as listas ao salvar. A configuração anterior de endereço único abre em Cco e é atualizada para a lista ao salvar. [Contrato das submissões SMTP](../../onmyoji-daemon/docs/mcp-email.md#submissões-smtp)

### OAuth no painel

Mostre **Autorizar** junto à conexão OAuth pendente. Configure primeiro o cliente e apresente o endereço de callback registrado no broker, com ação de copiar. Abra o consentimento em nova aba. Preserve a revisão do cadastro no portal e mostre estados de autorização pendente, concluída, recusada, expirada ou cancelada. Atualize o painel ao voltar do provedor. Se o callback HTTPS da instância estiver indisponível, indique o ajuste necessário em **Publicação de Mini Apps**. O callback loopback continua disponível no configurador para um navegador na máquina da instância. [Publicação externa do daemon](../../onmyoji-daemon/docs/publicacao-externa.md)

A fase de OAuth deve permitir guardar a configuração ainda desabilitada e recuperar a autorização de recebimento e envio separadamente. Se a configuração que identifica o vínculo mudar, peça nova autorização da conexão afetada. O navegador recebe somente o link de consentimento e o estado da operação.

## Checagem automática e diagnóstico

- **Configurar checagem** fica disponível em contas com recebimento. Mostre primeiro o intervalo e as instruções para cada mensagem nova, depois o destino da resposta e a opção de reutilizar ou abrir uma conversa. Telegram pede o canal ou tópico. E-mail pede destinatário, conta SMTP habilitada e assunto.
- Exiba o estado da checagem, a última execução, o próximo horário quando informado pelo agendador e a causa de pausas. Na ativação, a primeira execução estabelece a referência inicial da caixa sem gerar eventos. Ao detectar que o vínculo ou o identificador da caixa mudou, destaque **Redefinir referência da caixa** e explique na confirmação que as mensagens já presentes no momento da redefinição passam a compor a nova referência.
- Ao inativar uma conta, explique o efeito sobre as ferramentas publicadas e a checagem. Ao remover, confirme pelo nome da conta e pelas automações afetadas. Preserve as entradas KeePass e o histórico de submissões. Se a conta estiver em uso por uma checagem com resposta SMTP, mostre onde substituir a referência antes de prosseguir.

## Implementação e critérios de aceite

1. **Catálogo e operações de conta.** Mantenha o TOML existente como fonte compartilhada com o configurador. O portal chama a camada Python de configuração do MCP e usa contratos administrativos próprios, pois a listagem das ferramentas do agente só expõe contas habilitadas. Reutilize as validações do MCP e faça a gravação com bloqueio e comparação da revisão corrente. Se houver edição concorrente pelo configurador ou outra aba, ofereça recarregar os dados preservando a edição local para revisão.
2. **Credenciais, teste e OAuth.** Proteja as mutações com a sessão administrativa e CSRF. Resolva referências KeePass no servidor, com a autorização exigida pelo perfil. Em troca de segredo, mantenha o novo valor transitório e nunca o devolva em respostas ou logs. Valide destinos e permissões de rede da instância no backend antes de testar e mantenha a validação TLS. Reaproveite o broker para OAuth e a verificação do módulo para IMAP, POP3 e SMTP. Vincule os resultados de teste à revisão e aos parâmetros efetivamente validados.
3. **Agendamento.** Reutilize a publicação do agendamento reservado do MCP e seu diagnóstico. O salvamento deve preservar a configuração anterior se a atualização do agendamento falhar. Mantenha o estado por conta e consulte o agendador para informar o próximo horário e os bloqueios.
4. **Validação integrada.** Verifique contas criadas pelo configurador, catálogo vazio e indisponível, contas somente de envio ou recebimento, campos dependentes, configuração concorrente, credencial indisponível, autenticação ou TLS recusados, OAuth cancelado ou expirado e checagem desabilitada, inicializada ou pausada. Verifique também navegação por teclado, foco, desktop e largura de 320 px. Use serviços de teste controlados para o fluxo de conexão e OAuth.
