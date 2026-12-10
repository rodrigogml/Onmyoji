# Plano de implementação da Web UI do Onmyōji

A Web UI será um configurador em PHP e CSS para a instância do Shikigami. Ela apresentará o estado real da instalação, do Codex e dos serviços, e incorporará por etapas as operações administrativas disponíveis nos setups de terminal. A meta de paridade é manter os contratos e resultados de cada operação, com fluxos adequados ao navegador.

## Primeira entrega

- Código em `webui/` na raiz do Onmyōji. O servidor de desenvolvimento do PHP CLI serve somente o diretório `webui/public`. [Servidor de desenvolvimento do PHP](https://www.php.net/manual/en/features.commandline.webserver.php)
- A Visão geral mostra o modo de execução e a versão informada pelo daemon ativo. A seção **Daemon** consulta `list-services` no RPC local e mostra o estado dos serviços. A interface carrega também quando o daemon está indisponível.
- Visão do Codex com os valores registrados localmente, incluindo executável, modelo, esforço de raciocínio, sandbox, política de aprovação e diretórios adicionais. As verificações de login, catálogo e modelo integram a fase 2.
- Lista de skills registradas, gravação automática da preferência de publicação e tela individual para configurar metadados, editar arquivos e revisar propostas. [Gestão de Skills](../../webui/docs/skills.md)
- **Atualização do sistema**, disponível no cabeçalho e em **Configurações › Manutenção**. A tela mostra a versão do upstream, a instalada, a do daemon em execução e os commits pendentes.
- Navegação para os módulos das próximas fases com indicação explícita do que está planejado. Cada ação disponível executa uma operação real e apresenta resultado verificável.

> [!NOTE]
> A primeira entrega é o recorte de implementação deste plano. As fases seguintes registram o trabalho necessário para paridade. A tela **Conversas** inclui um protótipo local da interface para validar a navegação e a composição.

### Iniciar a prévia

Na raiz da instância, execute `python -B webui/start.py` ou, no PowerShell, `.\webui\start.ps1`. O padrão é `http://127.0.0.1:8080/`. O assistente local cria a conta administrativa que o painel exige. Para habilitar o acesso pela rede local com HTTPS, siga o [guia do painel](../setup.md#painel-administrativo).

### Navegar na Web UI

Após o login, o endereço raiz `/` abre a lista de **Conversas**. Escolha um item para abrir seu histórico ou use o compositor vazio para começar uma conversa. A **Visão geral** está no grupo **Instância**.

O logotipo do Shikigami abre ou recolhe o menu lateral, que reúne o atalho de **Conversas** e as seções de **Configurações**. Nas telas de configuração do desktop, o menu começa aberto e o navegador guarda a preferência de exibição. Em telas estreitas, o menu desliza da esquerda sobre a página e pode ser fechado pelo botão no painel, pela área externa ou pela tecla Esc.

Em **Visão geral**, o card **Daemon** identifica se a instância roda como serviço ou processo e exibe a versão reportada pelo daemon que está respondendo. Assim, a tela mostra qual versão está ativa mesmo depois de o Git receber uma atualização e antes do reinício.

O card **Codex** consulta a franquia da conta da instância pelo Gateway e pelo App Server. Ele mostra o consumo e a próxima renovação de cada janela no fuso do navegador, além do número de reinícios extras disponíveis quando informado pelo Codex. A seta no título abre a configuração do **Codex CLI**. A consulta começa após a abertura da página e não consome créditos nem cria turnos. Ela requer o Gateway, o App Server e a conta administrativa do painel.

### Experimentar Conversas

**Conversas** abre uma prévia com threads de exemplo, busca, conversas fixadas, mensagens formatadas e um painel de arquivos por thread. No desktop, o painel de configurações começa recolhido para dar espaço à conversa. No celular, a lista de threads e os arquivos têm telas próprias.

O clipe abre o seletor nativo de vários arquivos. Também é possível arrastar arquivos para o compositor no desktop. O microfone demonstra a etapa de revisar ou cancelar um anexo de áudio. Texto, pins e metadados dos anexos escolhidos mudam apenas na página aberta. O protótipo usa dados sintéticos e fica independente do Gateway e do histórico do Shikigami.

Ao ativar o canal, o painel abre o catálogo real da conta. A busca alcança títulos e mensagens, as threads podem ser fixadas e renomeadas, e o histórico permite voltar às mensagens e aos arquivos enviados. A instância usa a demonstração quando o canal está desabilitado. [Ativação e uso das conversas pelo Gateway](web-ui-conversas-gateway.md#canal-web-de-conversas)

### Atualizar pelo navegador

O ícone no cabeçalho abre **Atualização do sistema**. A tela mostra os dados locais primeiro e consulta o remoto `upstream/main` a cada abertura ou recarga. Durante a consulta, **Consultar upstream** mostra **Verificando…**. O resultado atualiza a tela e o cabeçalho. A verificação em segundo plano do cabeçalho pode reaproveitar o resultado por até 30 minutos.

**Consultar upstream** fica à esquerda de **Atualizar Shikigami** e repete a consulta ao remoto para contar os commits que faltam na branch da instância. A página anuncia uma nova versão quando o número do upstream é maior. Se o número for igual ou menor e houver commits pendentes, ela indica que há revisões a integrar e mantém a ação disponível. Se a consulta falhar, a versão do upstream fica indisponível e a notificação oferece **Consultar novamente**. A consulta deixa a branch local intacta.

Os cartões mostram **Versão do upstream**, **Versão instalada** e **Versão do daemon**, nessa ordem. A seta no cartão da instalação indica que há uma versão mais recente no upstream. A seta no cartão do daemon indica que a versão em execução difere da instalada. Enquanto houver commits do upstream para integrar, a ação principal é **Atualizar Shikigami**. Quando a instalação já incorpora o upstream e falta carregar a versão instalada no daemon, a ação passa a ser **Reiniciar daemon**. O painel pede confirmação e verifica a versão em execução após o reinício.

O painel **Alterações locais** conta os arquivos já na abertura da tela. **Revisar alterações** fica disponível quando há arquivos para revisar. Se a instância tiver um destino próprio de publicação no `origin`, use **Commit e push** na revisão. **Origem Remoto** mostra o repositório e **Origem Branch** mostra o destino do envio. O painel usa a branch rastreada no `origin` quando configurada e o nome da branch local nos demais casos. A publicação pode incluir commits locais anteriores ainda ausentes no destino. A revisão é invalidada se os arquivos ou o destino mudarem. [Git push](https://git-scm.com/docs/git-push)

No repositório da instância, `configs/` contém configurações versionáveis. A revisão, o commit local e a publicação no `origin` seguem o índice e as regras de exclusão do Git para essa pasta. Preserve esse contrato quando alterar o atualizador. Use o Vault para senhas, tokens e chaves de API e grave apenas as referências em `configs/`. Use `state/` para dados operacionais locais, como bancos, chaves TLS, registros de execução e cópias de recuperação. O `upstream` é a origem de leitura das atualizações da base.

Quando o envio falha depois do commit, a cópia local fica no histórico. **Tentar push novamente** permite reenviar o mesmo commit enquanto a branch e o destino confirmados estiverem válidos.

**Atualizar Shikigami** abre a etapa que falta. Quando houver alterações locais, o assistente sugere **Commit e push** se a instância tiver um `origin` validado ou **Stash** para guardar as alterações temporariamente. **Commit** salva apenas no Git local. Se aparecerem novas alterações entre a preservação e o merge, o assistente volta à preservação. Se a simulação do merge encontrar conflitos, a notificação lista os caminhos informados pelo Git e a operação para antes de aplicar o merge. Resolva os conflitos antes de tentar novamente. A cópia local guardada continua disponível. [Git merge-tree](https://git-scm.com/docs/git-merge-tree)

A consulta ao upstream continua disponível quando um arquivo local impede a aplicação da atualização. O lock SQLite e os logs da sandbox gerados pelo Codex ficam fora da revisão e do backup se esses caminhos são locais ao runtime. A atualização recusa sobrescrever arquivos locais quando o upstream inclui o mesmo destino.

Com a cópia local pronta, confirme a integração de `upstream/main` à branch atual. O painel sugere a mensagem **Merge de atualização do Onmyōji**. Uma mensagem personalizada é gravada em um commit de merge, inclusive quando seria possível avançar a branch diretamente.

O botão **Atualizar Shikigami** acompanha as etapas da operação. A mesma execução integra o upstream e cuida do serviço e da migração quando necessários. Se o portal ficar temporariamente indisponível durante uma atualização em andamento, a espera pela reconexão aparece em **Reiniciar daemon**. Quando o portal volta a responder, o painel exibe a etapa confirmada pelo servidor. O resultado chega como notificação. Em caso de interrupção, o registro de recuperação permite retomar a etapa pendente pela mesma tela.

A cópia em stash fica disponível para reaplicação e, se houver conflito, a recuperação oferece reaplicar ou manter a cópia no Git. O Windows usa as permissões de partida e parada delegadas à conta do painel. O Linux usa as permissões de controle concedidas à conta que hospeda o painel. [Configuração do painel](../setup.md#painel-administrativo)

## Arquitetura e contratos

O portal autenticado usa `webui/public/assets/portal.js` para carregar seções e executar ações pela mesma origem. A navegação mantém o cabeçalho e o menu montados e registra as URLs das seções e abas no histórico. Formulários com `data-portal-form` recebem mensagens e os fragmentos HTML afetados pela ação. Use `data-portal-fragment` com identificador estável para cada bloco que pode ser atualizado. Operações em andamento são acompanhadas pelo identificador da operação. A abertura direta de uma URL continua carregando a seção correspondente. [Contrato de interação e critérios de aceite](../../onmyoji-daemon/docs/plans/interface-cloudflare-mini-apps.md#padrão-assíncrono-do-portal)

Os endereços do módulo do portal e dos arquivos de estilo e script do Cloudflare incluem a revisão do conteúdo servido. Uma aba mantém os módulos já carregados ao trocar seções por AJAX. Uma recarga do documento após a atualização reúne o HTML e os arquivos da mesma revisão.

A tipografia, o foco de teclado, os botões primários e a moldura dos diálogos usam a paleta de `app.css`. Derive os estados de seleção, passagem do ponteiro e ações destrutivas dos tokens compartilhados. As folhas de cada tela definem suas dimensões e seu comportamento responsivo. [Estilos do portal](../../webui/public/assets/app.css)

O chat, as configurações, o login e o assistente de instalação compartilham o componente de notificações de `webui/public/assets/portal-notifications.js` e sua folha de estilos. Erros e avisos ficam no topo até serem dispensados. Informações e confirmações de sucesso também fecham após sete segundos, com pausa durante leitura por foco ou ponteiro. Clique no texto ou use o botão **Fechar notificação** pelo teclado. A preferência de movimento reduzido desativa a animação.

Use `renderPortalMessage()` no PHP e `showPortalNotification()` em JavaScript para avisos, falhas e resultados que precisem chamar a atenção do operador. Cada página inclui uma única pilha com `renderPortalNotificationStack()`. Use uma chave estável para atualizar a mensagem correspondente à mesma operação. Em um diálogo, passe o próprio diálogo para que a mensagem e suas ações permaneçam acessíveis. Exiba carregamento e progresso no controle, painel ou conteúdo que depende da requisição. Uma nova tentativa de consulta deve usar a ação de leitura correspondente. Dados consultáveis, como a versão instalada e o histórico de operações, continuam disponíveis depois do descarte do aviso. [Guia da interface Web](../../webui/docs/ui-guide.md)

- O PHP controla páginas, formulários, validações e coordenação das operações. Arquivos privados e diretórios da instância ficam fora do diretório público. A prévia usa como raiz da instância o diretório que contém `webui/` e resolve caminhos a partir dessa raiz. Requisições do navegador não escolhem a raiz nem os executáveis confiáveis.
- A Web UI funciona sem chamar `setupOnmyoji.py`, `setupDaemon.py`, `setupMcp.py` ou `setupSkill.py`. O runtime Python continua atendendo o daemon, o MCP e seus serviços. Operações que dependem de Codex, supervisor, KeePassXC, Git ou serviços de integração usam seus contratos operacionais. Ausência de um contrato é uma lacuna da fase correspondente.
- As configurações existentes seguem como fonte de verdade. Para cada campo, verificar sua origem, precedência, formato, valor padrão, validação e efeito no runtime. O setup usa `configs/onmyoji-system.toml` para a configuração da instância e aplica ao `config.toml` do Codex apenas os campos gerenciados. [Setup](../setup.md)
- Alterações preservam campos e seções que a operação não administra. Uma gravação deve validar novamente o estado atual, tratar concorrência com o setup ou serviço e publicar o resultado completo ou preservar o estado anterior. Saídas transitórias, fixtures de execução, sessões do preview e staging da Web UI permanecem em `tmp/`. Estado operacional persistente segue o diretório já previsto para cada recurso.
- Para `configs/shikigami/skills.toml`, manter `schema_version`, os campos `mode` e `source` e a convenção `managed_copy`. Confirmar que o identificador corresponde a uma skill registrada e sem conflito, validar o TOML publicado e alterar somente seu `enabled`. A leitura de metadados de skills não executa seus scripts. [Carregamento e gravação de estado de skills](../../setupOnmyoji.py#L1681)
- As telas seguem o fluxo de [Interface dos scripts de setup](../setup-interface.md): destino de navegação tem identidade estável, formulários mostram o valor aplicado, cancelar volta ao contexto anterior e descarta alterações pendentes, e confirmações explicam o efeito. Diagnósticos, resultados e subetapas permanecem no fluxo em que foram acionados.

## Fases de implementação

A personalização de cores e logotipo por Shikigami segue o [plano de aparência da Web UI](web-ui-aparencia.md).

| Fase | Escopo | Critério de aceite |
| --- | --- | --- |
| 1. Instalação, diagnóstico e skills | Prévia, navegação, visão local da instância e do Codex, publicação de skills registradas | A aplicação exige a conta de administrador e abre no loopback, com opção de rede local via HTTPS. Ela lê configurações existentes e deixa o estado da skill consistente para o próximo lançamento. Sem configuração, a interface indica o que falta. |
| 2. Administração local da instância | Python, Codex, Git, daemon e administração do vault, conforme a matriz | Cada operação com escrita ou execução tem contrato delimitado. Windows e Linux exibem estado real e diferenças de disponibilidade, com confirmação e retorno verificável. |
| 3. Perfis MCP em ondas | Formulários, habilitação, testes de conexão, fluxos OAuth e diagnósticos para as 21 entradas do menu | Uma onda só tem paridade quando reproduz a configuração, os diagnósticos, as validações, os efeitos operacionais e as recuperações que o setup oferece para suas integrações. |
| Conversas e gateway | Mensagens de texto e arquivos pelo Gateway, busca, preferências por conta e histórico paginado | O operador pode revisar vários anexos antes de enviar e consultar os arquivos de cada conversa. [Conversas da Web UI](web-ui-conversas-gateway.md) |

### Administração local

| Superfície | Base atual e paridade planejada |
| --- | --- |
| Python e instalação | Exibir a configuração do runtime único, modo global ou isolado, versão e disponibilidade. Em fase posterior, configurar o interpretador, verificar componentes e instalar ou reparar dependências com a identidade e as permissões exigidas. [Runtime Python](../runtime-python.md) |
| Daemon | Consultar estado, prontidão e configuração. Implementar instalação e controle de processo ou serviço, atualização, diagnóstico e administração de Telegram, eventos, agendamentos, Mini Apps e publicação externa por operações explícitas do supervisor ou do SO. [Daemon](../daemon.md) |
| Codex | Ler valores locais na primeira fase. Depois, identificar executáveis, verificar versão e login, autorizar pelo fluxo suportado, consultar modelos e esforços disponíveis, configurar workspace, sandbox e permissões e persistir só os campos gerenciados. Uma validação que abra um turno é ação separada e explícita. [Setup](../setup.md#convenção-de-scripts) |
| KeePass | A seção **Cofres KeePass** administra os mesmos perfis do setup de terminal. A criação, associação, recriação e manutenção usam o catálogo e os provedores da instância. Web e terminal usam a mesma trava de gravação e recusam alterações preparadas sobre uma revisão anterior. [Perfis KeePass pelo navegador](../setup.md#perfis-keepass-pelo-navegador) |
| Git e atualização | A Web UI verifica e integra `upstream/main`, revisa e preserva alterações por stash ou commit local e coordena a migração e o ciclo do daemon. [Atualizar pelo navegador](#atualizar-pelo-navegador) |
| Skills | Administrar publicação, metadados e arquivos das fontes registradas. Os parâmetros próprios ficam no setup interativo da skill. [Gestão de Skills](../../webui/docs/skills.md) |

### Perfis MCP por onda

Usar o [menu MCP](../../onmyoji-daemon/setupMcp.py#L3033) como lista de referência. A base comum inclui listar, criar, editar, habilitar, desabilitar e remover perfis quando o setup oferece essas operações, selecionar referências do cofre e testar a preparação da integração. A tabela registra as diferenças que afetam o desenho das telas e a paridade.

| Onda | Integrações | Operações e efeitos a preservar |
| --- | --- | --- |
| A. Perfis com credenciais | Todoist, Omie, Cloudflare, Forward Email e Notion | Perfil e entrada KeePass, campos de uso e teste específico. Cloudflare tem Zone ID padrão, Forward Email tem domínio padrão e Notion tem raízes de upload. |
| B. Serviços locais e corporativos | EccoVox, AWS, MySQL, SSH, BIS2CMD e BIS10CMD | EccoVox com capacidades, mídia, padrão de saída e autorização explícita para IP privado. AWS com região, conta esperada, CLI e raízes. MySQL com host, banco, socket, scripts e modo de comandos do cliente. SSH com confirmação da chave do host e transferência por raízes. BIS2CMD e BIS10CMD com JAR, diretório, rede e credenciais, incluindo renomeação no BIS2CMD e referências JNDI/BIS10 separadas no BIS10CMD. |
| C. Consentimento e serviços monitorados | Google, Spotify, BTG Empresas, E-mail e Mercado Livre/Mercado Pago | Google e Spotify usam consentimento local. BTG e Mercado usam o broker remoto com início, consulta e cancelamento e mantêm regras próprias de vínculo. BTG tem descoberta de conta, limites e consulta do monitor. E-mail administra recebimento IMAP/POP3, envio SMTP, pastas, raízes, autenticação local ou remota e checagem agendada. Mercado mantém catálogos de aplicativos, vínculos, módulos e modos de autenticação por provedor. |
| D. Dados e documentos | Memória, Tabelas de dados, PDF, OCR e Excel | Memória com limite e administração de instruções. Tabelas com descoberta, instalação, atualização, habilitação e verificação de schemas. Documentos com perfis, raízes, limites e retenção, diagnóstico dos motores de PDF e OCR, e diagnóstico do Excel desktop e de bibliotecas. |

#### Persistência e integrações do MCP

- O [contrato MCP de configuração](../../onmyoji-daemon/src/onmyoji_daemon/mcp/configuration.py#L107) diferencia `profiles`, `accounts`, `applications`, valores padrão e versões por integração. Cada implementação deve validar seu formato e preservar as referências. As alterações pedem reconciliação do registro MCP do Codex no próximo ponto seguro. [Reconciliação](../../onmyoji-daemon/src/onmyoji_daemon/mcp/reconciliation.py#L63)
- A Web UI guarda referências, e as credenciais permanecem no KDBX. Deve respeitar os campos já usados pelas integrações, raízes de entrada permitidas, provedor e identidade do sistema operacional. Teste de acesso e diagnóstico retornam presença e estado operacional. Os fluxos OAuth preservam confirmação, sessão, expiração, vínculo com o perfil e exclusividade da troca. Reutilizar os endpoints do broker onde houver suporte. O consentimento local exige um desenho específico de callback para o navegador do operador. [KeePass](../../onmyoji-daemon/src/onmyoji_daemon/mcp/credentials/keepass.py#L58) · [OAuth remoto](../integrations/mcp-oauth.md)
- Salvar E-mail coordena a configuração, os agendamentos derivados e a restauração dos dois se um falhar. Salvar BTG deve arbitrar a concorrência com o callback que persiste a conta descoberta. Consultas de monitor não expõem ações de pagamento. Memória e Tabelas de dados usam contratos de índice, migração e persistência além do TOML. [Configuração MCP](../../onmyoji-daemon/src/onmyoji_daemon/mcp/configuration.py#L243) · [BTG](../../onmyoji-daemon/docs/mcp-btg.md) · [Memória](../../onmyoji-daemon/docs/mcp-memory.md) · [Tabelas](../../onmyoji-daemon/docs/mcp-data-tables.md)
- O servidor MCP atual atende Codex via `stdio`. Suas operações existentes podem ser reaproveitadas quando correspondem ao contrato da ação. Diagnóstico, consentimento e operações do serviço devem ser chamados por uma interface delimitada. Dependências especializadas como Excel desktop, Tesseract, OCR avançado e JARs permanecem com seus runtimes atuais. [Servidor MCP](../../onmyoji-daemon/src/onmyoji_daemon/mcp/server.py#L180)

## Segurança e operação

- O assistente e o painel local escutam em loopback. O painel aceita rede local por HTTPS em endereço configurado. Cada dispositivo pode manter uma sessão com expiração e revogação independentes. Toda mutação exige POST e token CSRF vinculado à sessão.
- Formulários e respostas exibem apenas os dados necessários para operar. Não retornar credenciais, tokens, senha mestra, conteúdo do cofre, argumentos sensíveis, saída bruta de processos ou rastros de exceção. Segredos não vão para URL, sessão, logs ou mensagens de erro.
- Validar caminhos e alvos após resolução, incluindo links simbólicos, diretórios da instância, workspace e raízes permitidas de cada integração. Executar apenas operações definidas com executável e argumentos delimitados. Aplicar limites de tempo e saída e diferenciar indisponibilidade, recusa e falha.
- Concorrência deve ser tratada em relação a outra aba, ao setup de terminal e aos serviços que também escrevem. Preservar a última versão válida e detectar formulário desatualizado. Evitar confirmar um efeito até reler o estado ou receber a confirmação do componente responsável.

> [!NOTE]
> Na prévia, o leitor aceita o formato TOML de uma linha produzido pelo setup. A Web UI serializa suas próprias gravações e recusa um formulário cuja revisão mudou. Para editar o catálogo pelo setup Python, termine a edição na Web UI antes de abrir o mesmo catálogo no terminal. Um bloqueio compartilhado entre os dois configuradores faz parte da paridade.

## Validação e aceite

| Verificação | Resultado esperado |
| --- | --- |
| Windows e Linux | Painel autenticado no loopback, caminhos com espaços e acentos, leitura de instâncias existentes e ausentes, permissões insuficientes e estados específicos de cada SO. Validar o script PowerShell no Windows e o HTTPS em IP privado. |
| Compatibilidade TOML | Fixtures compartilhadas entre PHP e Python com valores padrão, esquema atual e dados existentes, campos desconhecidos, tabelas vazias, UTF-8 sem BOM e entradas inválidas. Cada leitor consome a saída do outro sem perda dos dados administrados. |
| Segurança | Docroot sem arquivos privados, bloqueio do painel para credenciais ausentes ou inválidas, rejeição de CSRF inválido, expiração e revogação da sessão por dispositivo, caminho fora das raízes e entrada de comando indevida. A cada execução, o assistente local imprime sua credencial temporária. |
| Escrita e concorrência | Alteração de uma skill real na fixture, leitura pelo contrato Python, verificação de conflito de ID e versão desatualizada, falha de escrita, recuperação e preservação das demais configurações. Acrescentar cenários de callback, monitor e reconciliação conforme as ondas. |
| Interface | Navegação, teclado, foco visível, rótulos, cancelamento, mensagens e formulários utilizáveis de 320 px a 4K. Testar em pelo menos uma largura móvel e uma de desktop para cada entrega de fluxo. |
| Paridade por fase | Comparar os mesmos cenários no setup vigente e na Web UI, usando integrações simuladas para efeitos externos. Registrar interfaces operacionais inexistentes e capacidades que dependem do ambiente. |

Manter validação local na raiz do repositório, com arquivos de execução em `tmp/`. Para checks Python, usar `python -B -m pytest`. Os testes de Skills verificam que a interface abre sem executar os scripts de setup e que as gravações alcançam apenas os recursos da skill selecionada.
