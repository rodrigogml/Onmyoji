# Setup do Onmyōji

## Instalação e administração

O **painel Web é a interface padrão**. Use `python -B webui/start_setup.py` para instalar ou criar a primeira conta administrativa e `python -B webui/start.py` para administrar uma instância instalada.

O console está **deprecado** e permanece disponível para instalação. Execute `python -B setupOnmyoji.py` para retomar a instalação inicial pelo terminal, por exemplo ao preparar uma conta Linux dedicada. Depois da instalação, esse comando mostra o acesso ao painel e encerra. Para instalar o daemon quando ainda estiver pendente, use `python -B setupOnmyoji.py --install-daemon`. A instalação requer uma confirmação com padrão **s/N**. Para acompanhar e operar o daemon, use **Serviços → Daemon** no painel.

### Configuração da instância

As skills próprias ficam em `shikigami-skills/`. A descoberta considera o `setupSkill.py` ou o `SKILL.md`. A habilitação é registrada em `configs/shikigami/skills.toml`. Antes de abrir o Codex, o launcher copia cada skill habilitada para `<workspace>/.agents/skills/<id>/`, sem links simbólicos.

Para criar ou associar um cofre, abra [Cofres KeePass](#perfis-keepass-pelo-navegador). Os perfis existentes continuam em `configs/mcp/credentials.toml`. Os cofres locais em `configs/mcp/vaults/` preservam as referências já configuradas.

A senha mestra usa o Windows Credential Manager no Windows. No Linux, novos perfis usam arquivo local protegido, tanto na conta atual quanto na dedicada, inclusive ao associar ou recriar um cofre. A presença de `secret-tool` ou de uma sessão D-Bus não altera esse padrão: o acesso precisa funcionar também no daemon, fora da sessão de configuração. Perfis existentes mantêm o provedor já configurado; se o Secret Service falhar ao salvar sua senha, o roteiro permite tentar novamente, usar arquivo local protegido ou cancelar. A alternativa só é registrada no perfil depois de salvar a senha com sucesso.

> [!IMPORTANT]
> Os arquivos em `configs/mcp/secrets/` contêm a senha mestra e são protegidos pelas permissões do sistema de arquivos. O compartilhamento com o grupo privado da instância só é aplicado quando previsto na configuração operacional. Essa área é local e nunca deve ser incluída no Git; as senhas não são exibidas no diagnóstico.

Se a criação do KDBX terminar e a gravação da senha falhar, preserve o arquivo criado. Em **Cofres locais sem perfil**, associe o arquivo existente. A associação valida a senha antes de registrar o perfil.

Se a instalação estiver pendente, o atalho do console abre o assistente inicial. O console oferece a identidade e o workspace preparados pelo bootstrap como valores iniciais. Ao concluir, ele grava a identidade e as escolhas de instalação em `configs/onmyoji-system.toml` e inicializa a seleção de skills quando necessário. Ações não interativas, como `--action list` e `--action status`, retornam que a instalação está pendente até que o wizard seja concluído. A configuração declarativa e as fontes em `shikigami-skills/` podem ser versionadas no repositório do Shikigami. Consulte o [README](../README.md#criar-e-configurar-um-shikigami) para o bootstrap da instância.

### Instalação inicial pelo navegador

Após preparar o Git, os templates e o workspace, o bootstrap oferece **1. Console deprecado (somente instalação)**, **2. Continuar no navegador** e **X. Configurar mais tarde**. Enter escolhe a Web. Identidade e workspace escolhidos ficam na configuração pendente, que ambos os caminhos usam ao retomar.

O bootstrap exige Git e Python 3.11 ou superior. Ao escolher o navegador, o lançador procura PHP CLI 8.1 ou superior com sessões, `proc_open` e hash de senhas. Se faltar um executável compatível, o lançador oferece a instalação quando houver um método disponível. Enter em **Instalar PHP CLI agora? [s/N]** volta à escolha do assistente. Se a instalação falhar, a instância e o workspace já criados continuam disponíveis.

No Windows, o assistente baixa o ZIP oficial do PHP CLI, compara o SHA-256 e guarda a cópia em `state/web-runtime/php/`. As próximas execuções do assistente localizam essa cópia. Se o PHP depender de um Microsoft Visual C++ Redistributable indisponível, o lançador informa o pré-requisito. No Linux, a instalação usa os repositórios configurados pela distribuição. Uma conta sem privilégios de root pode precisar autorizar o sudo. O lançador testa o PHP antes de abrir o servidor em qualquer sistema.

O assistente abre um servidor temporário em `127.0.0.1` e imprime a URL e a senha da execução no terminal. Entre com o usuário `onmyoji`. A primeira etapa exige que você crie a conta de administrador do painel, com usuário próprio e senha de pelo menos 12 caracteres. Instâncias configuradas pelo console podem abrir o assistente local posteriormente para criar a conta. Para retomar a instalação no navegador, execute na raiz da instância.

```text
python -B webui/start_setup.py
```

O assistente Web usa a conta atual e o Python que iniciou o servidor. Ele valida o runtime, o Codex autenticado nessa instância, a combinação de modelo e raciocínio, o sandbox e a política de aprovação. Para preparar uma conta Linux dedicada, siga pelo terminal.

Use **Instalar Codex CLI** para baixar o pacote nativo oficial para Windows ou Linux x64 ou ARM64. O assistente verifica o SHA-256 publicado, testa o binário e guarda cada versão completa em `state/codex-cli/bin/versions/` na instância. A instalação usa rede HTTPS e a conta atual, sem depender de npm ou alterar o PATH do sistema.

Ao atualizar uma instância antiga, feche o Codex aberto fora do daemon antes da migração. O setup move os pacotes gerenciados completos de `configs/codex-cli/` para `state/` com o daemon parado. Se a configuração apontar para um desses pacotes, o setup valida o executável no destino antes de registrar o novo caminho em `configs/onmyoji-system.toml`. Instalações externas, como as compartilhadas em `/opt`, são administradas pelo sistema.

Selecione o executável e clique em **Entrar no Codex**. Abra o endereço oficial da OpenAI que o assistente mostrar e informe o código temporário. O wizard acompanha a autorização, confirma o login no `CODEX_HOME` da instância e permite consultar os modelos da conta. Você pode cancelar a operação e tentar novamente pelo próprio wizard. Consulte a [instalação pelo navegador](../draft/instalacao-web.md) para acompanhar as fases restantes.

### Painel administrativo

Na raiz da instância, execute `python -B webui/start.py` ou, no Windows, `.\webui\start.ps1`. O painel abre em `http://127.0.0.1:8080/`. Use a conta de administrador criada no assistente com **Entrar**.

O lançador adapta as mensagens à codificação do terminal. O painel também pode ser iniciado em segundo plano com a saída redirecionada para logs.

Para acessar da rede local, informe o IP privado da máquina e um certificado e chave em PEM. O certificado deve cobrir o endereço usado no navegador e ser confiável nos dispositivos. Por exemplo, para `192.168.1.10`, abra `https://192.168.1.10:8443/` após iniciar o painel com o comando abaixo.

```text
python -B webui/start.py --listen 192.168.1.10 --cert caminho/do/certificado.pem --key caminho/da/chave.pem
```

Se o certificado usar um nome DNS que já aponte para esse IP privado, acrescente `--lan-hostname nome.local` e abra o painel com esse nome.

No Windows, habilite `web-ui` em `configs/daemon/services.json` e reinicie o serviço da instância para publicar o painel com recuperação automática. O daemon inicia o painel HTTPS em loopback e recupera o processo se ele ou o PHP encerrar. A porta padrão é `39394`. Em `configs/daemon/services/web-ui/config.toml`, é possível definir `port` e indicar o par PEM com `certificate` e `key`, usando caminhos absolutos ou relativos à raiz da instância. Sem o par configurado, o daemon cria material TLS local para `localhost` em `state/daemon/services/web-ui/tls/`. As mensagens de partida e encerramento ficam em `state/daemon/runtime/logs/web-ui.log`.

Em **Túneis › Incluir túnel**, selecione a interface web da instância. A publicação usa a origem HTTPS registrada pelo painel. Quando a origem volta a responder, o daemon retoma a publicação na próxima tentativa. Use **Editar**, **Testar**, o seletor de ativação e **Excluir** para administrar o túnel.

Em **Configurações › Geral › Hosts da aplicação**, vincule as origens HTTPS diretas à Web UI. Inclua a porta quando for diferente de 443. Os túneis destinados à interface aparecem automaticamente. Em **OAuth e Callbacks**, escolha e valide o host de retorno compartilhado pelos MCPs. O lançador continua lendo as origens antigas de `configs/web-ui/hosts.json`. [Escolha do host e compatibilidade do OAuth](integrations/mcp-oauth.md#endereços-e-requisitos)

> [!IMPORTANT]
> Ao migrar um painel HTTPS iniciado manualmente, encerre o lançador anterior antes de habilitar `web-ui`. Preserve a porta e o par PEM existentes na configuração do serviço para reaproveitar a publicação. Use uma porta livre de outros serviços locais, incluindo Callbacks se estiver habilitado.

Marque **Manter conectado neste dispositivo** para recuperar o login por até 30 dias no mesmo navegador. Cada dispositivo guarda seu próprio acesso. **Sair deste dispositivo** encerra apenas o acesso no navegador atual.

#### Recuperar o acesso ao Cofre & 2FA

Se perder a senha real de **Cofre & 2FA**, redefina o acesso pelo terminal, na raiz da instância, com a conta que executa o painel. No Windows, se o PHP do setup estiver fora do `PATH`, use o `php.exe` da pasta `state/web-runtime/php/<versão>-<arquitetura>/`.

```text
php webui/reset_keepass_unlock.php --confirm
```

O comando remove as duas senhas de acesso às telas e revoga suas autorizações, preservando os perfis, os arquivos KDBX e as senhas mestras. Cadastre as novas senhas em **Configurações › Geral › Cofres KeePass › Senhas de acesso às telas**.

No Windows, o setup concede durante o cadastro os direitos de partida e parada do serviço à conta que executa o painel. A conta padrão é a que executa o setup. Informe outra conta no cadastro quando o painel usar uma identidade diferente, inclusive quando o setup for aberto com credenciais de outro administrador. A conta de logon do daemon é escolhida à parte.

Para reparar as permissões de uma instalação existente ou registrar outra conta do painel no Windows, use o comando abaixo em um terminal administrativo na raiz da instância, com o Python do daemon disponível.

```powershell
$env:PYTHONPATH = (Resolve-Path 'onmyoji-daemon/src').Path
& '.\venv\Scripts\python.exe' -B -m onmyoji_daemon.cli --onmyoji-root . configure-web-update-permission --account "COMPUTADOR\ContaDoPainel"
```

Em instalações com Python global, use o executável configurado no lugar do `venv`. O comando altera apenas a ACL do serviço registrado nessa instância. Depois, a confirmação no painel HTTPS é suficiente para atualizar e reiniciar o serviço remotamente. [Permissões de serviço no Windows](https://learn.microsoft.com/en-us/windows/win32/services/service-security-and-access-rights)

Com o canal de conversas habilitado, abra **Conversas** pelo menu do logotipo para enviar mensagens, gravações e arquivos ao Shikigami. O menu de três pontos ao lado do título dá acesso a **Arquivos da conversa** e, nas instâncias com síntese de voz, a **Receber respostas em áudio**. [Ativação e uso do chat](draft/web-ui-conversas-gateway.md#canal-web-de-conversas)

### Migração assistida da memória

Em **Configurações → MCP: Ferramentas → Memória**, escolha **Revisar migração**. O painel informa a quantidade de instruções e preserva a configuração atual do MCP. Se o daemon estiver ativo, finalize as tarefas e use o painel local para confirmar **Parar, migrar e retomar**. A parada pode interromper o acesso remoto. Caso esteja parado, selecione **Migrar memória**. O painel mantém o daemon parado nesse caso. O assistente compartilha a fila de operações do sistema, cria uma cópia de segurança do banco legado e valida o resultado antes de solicitar a retomada. A preparação da busca híbrida é uma ação separada e opcional. Consulte o [guia do painel](../webui/docs/ui-guide.md#memória-e-aprendizado).

### Perfis KeePass pelo navegador

No painel administrativo, abra **Configurações › Geral › Cofres KeePass**. No rodapé da lista, use **Novo cofre** para gerar um KDBX dentro da instância ou **Associar KDBX** para indicar um arquivo no servidor. A associação valida a senha mestra antes de cadastrar o perfil. Se um KDBX interno ficar sem perfil, ele aparece em **Cofres locais sem perfil**. A recriação exige confirmação da perda das entradas e verifica se o arquivo mudou desde que foi apresentado.

Na lista, **Testar acesso** verifica se a conta do painel consegue abrir o KDBX. **Excluir perfil**, o botão vermelho com ícone de lixeira, pede confirmação e preserva o arquivo. **Editar** abre o diálogo para alterar o KDBX associado, o executável KeePassXC e as raízes permitidas. Deixe as raízes em branco para liberar todas. Use o setup de terminal para instalar o KeePassXC ou registrar um executável personalizado.

No diálogo de edição, **Autenticação e senha** abre as opções do perfil. **Configurar provedor** ajusta o destino da credencial Windows ou volta ao arquivo protegido no Linux. **Salvar senha mestra** grava no provedor do perfil e permite migrar perfis Linux legados para o arquivo protegido. As mudanças também valem nas integrações. Quando o provedor depende da conta do sistema, como no Windows Credential Manager, execute o painel com a conta operacional que acessará o cofre.

## Configuração e manutenção

O bootstrap protege os scripts de setup como base do Onmyōji, incluindo os pontos de entrada da instalação pelo navegador. Um commit da instância que inclua um deles é bloqueado; se houver conflito ao receber o `upstream`, a versão do Onmyōji prevalece. Identidade, configurações e skills próprias continuam pertencendo ao repositório do Shikigami.

O bootstrap inclui no `.gitignore` da instância um bloco de exclusões operacionais definido em `shikigami-template/.gitignore`. O atualizador do painel sincroniza esse bloco antes de preparar alterações para stash ou commit. As regras particulares do Shikigami continuam no mesmo arquivo, e o bloco gerenciado fica no final para proteger estado, temporários e segredos locais. Quando a sincronização altera o arquivo, o operador pode conferir a mudança na revisão Git da instância. Arquivos de estado já rastreados exigem uma correção separada no Git.

Se as exclusões antigas bloquearem a revisão no painel, use **Sincronizar exclusões** para aplicar o bloco e revisar as mudanças novamente.

Use **Configurações → Atualização do sistema** para revisar e integrar a versão do Onmyōji. A tela identifica alterações locais e acompanha a recuperação de uma atualização interrompida. Confira os [passos de validação](#validação-em-uma-instância-shikigami).

O painel [Codex CLI](../webui/docs/ui-guide.md#codex-cli) administra as opções de execução. O arquivo `configs/onmyoji-system.toml` preserva as escolhas da instância. As opções gerenciadas são projetadas no `config.toml` efetivo do runtime.

### Compatibilidade do instalador e das skills

As referências a menus antigos a seguir descrevem a implementação legada do instalador e dos scripts de skills. A administração da instância usa a Web.

O `CODEX_HOME` dos três pontos de entrada é `state/sessions/codex/`. Nesse diretório, `sessions/` e `archived_sessions/` permanecem irmãs conforme o contrato do Codex. O índice, os bancos locais, a autenticação em arquivo, o sandbox e o cache também pertencem a essa área descartável. O setup migra instalações existentes com os processos do Codex encerrados e ajusta as referências absolutas no índice local. Em uma reinstalação, restaure as definições declarativas do Shikigami e faça login quando necessário. As sessões e demais dados de execução ficam fora do Git e da recuperação de configuração.

Tanto a configuração quanto o wizard inicial confirmam o executável com `codex --version`, verificam o login com `codex login status` e consultam o App Server local com `model/list`. Portanto, a lista exibida contém apenas os modelos visíveis para a conta autenticada, e cada modelo apresenta somente seus esforços de raciocínio compatíveis, com o padrão sugerido pelo próprio Codex. Após a escolha, uma chamada efêmera (`codex exec`) em sandbox somente leitura valida a combinação; ela pode consumir a franquia normal da conta. Sem login, ou se o catálogo não puder ser consultado, o setup não oferece nem salva uma seleção de modelo. O menu principal também oferece `! Diagnóstico`, que apresenta essa cadeia — nome, executável, login, catálogo, modelo, raciocínio e validação — antes dos itens de pasta de trabalho, sandbox, política e diretórios adicionais.

Ao escolher um modelo no menu ou no wizard, o setup apresenta imediatamente os esforços de raciocínio compatíveis e sugere o valor inicial retornado para aquele modelo. A validação envia também o esforço escolhido, para que o diagnóstico identifique uma incompatibilidade configurada ou uma rejeição pelo Codex da conta atual.

O wizard também exige uma pasta de trabalho. Sem uma pasta já configurada, ele sugere uma pasta irmã da raiz da instância, com o mesmo nome e o sufixo `-Work` — por exemplo, `C:\opt\MeuShikigami` usa `C:\opt\MeuShikigami-Work`. A opção 4 do menu Codex-CLI aplica a mesma sugestão. Se a pasta não existir, o setup pede confirmação antes de criá-la; se a criação for recusada ou falhar, nenhuma configuração é salva.

`Executar Codex-CLI` inicia o executável configurado com o diretório de trabalho igual à pasta do projeto e `CODEX_HOME` apontando para a área de estado. `ONMYOJI_ROOT` identifica a raiz da instância. Modelo, esforço de raciocínio, sandbox e aprovação vêm do bloco gerenciado em `config.toml`; cada diretório adicional de escrita também é enviado por `--add-dir`. A mesma composição-base de developer instructions do Onmyōji é enviada ao CLI por `--config`. `Console interativo Onmyōji` é uma opção diferente: inicia o App Server, mas recebe a mesma composição-base, workspace, modelo, raciocínio, política de aprovação e sandbox estruturado — incluindo os diretórios adicionais, relativos ou absolutos. Quando o App Server pedir aprovação, o console mostra os detalhes ao operador e permite aprovar uma vez, aprovar para a sessão quando suportado ou recusar; recusa é o padrão e nada é persistido na configuração.

As fontes versionadas ficam em `shikigami-skills/`. O Codex usa uma cópia gerenciada em `<workspace>/.agents/skills/`. O manifesto local em `state/shikigami/skills-runtime.json` identifica as cópias que a próxima sincronização pode substituir ou remover. Uma pasta preexistente de outra origem interrompe a sincronização. Arquivos `.proposed.md` permanecem na fonte até a revisão. [Gestão de Skills na Web UI](../webui/docs/skills.md)

O Codex-CLI expõe configuração de raízes adicionais de escrita, não uma lista pública equivalente de raízes exclusivas de leitura. Em `workspace-write`, a pasta do projeto e `writable_roots` podem ser alteradas; a restrição de leitura para fora de uma lista permitida continua sendo responsabilidade da ACL do sistema operacional aplicada ao usuário que executa o Shikigami. Não cadastre diretórios sensíveis como graváveis apenas para que possam ser lidos.

O submenu de diretórios adicionais de escrita não faz parte do wizard. Ele permite incluir uma raiz por vez, remover uma entrada pelo número ou limpar toda a lista com confirmação. Caminhos relativos são permitidos e interpretados a partir da pasta de trabalho configurada; o menu mostra seu destino efetivo. Caminhos inexistentes, repetidos após resolução, a própria instância (`CODEX_HOME`), a pasta de trabalho e qualquer diretório ancestral dessas áreas são recusados. Uma raiz já coberta por outra é recusada; uma raiz que abrange uma entrada existente exige confirmação de ampliação. Diretórios que abrangem o perfil do usuário ou uma unidade inteira exigem confirmação reforçada.

O wizard e a opção Sandbox do menu Codex-CLI mostram os caminhos reais da instância (`CODEX_HOME`) e do workspace antes da escolha. `read-only` serve para inspeção sem alterações automáticas; `workspace-write` permite editar o workspace e raízes adicionais, mas não o repositório da instância; `danger-full-access` remove as restrições locais do sandbox e deve ser usado somente em ambiente controlado. O sandbox limita comandos gerados pelo Codex, não substitui as permissões do sistema operacional nem impede automaticamente a leitura fora do workspace.

O wizard e a opção Política de aprovação explicam as duas políticas aceitas pelo Codex-CLI. `on-request` (recomendada) faz o CLI pausar e apresentar localmente uma solicitação quando uma ação ultrapassa os limites do sandbox; `never` não amplia o acesso e faz o Codex continuar apenas com ações já permitidas pelo sandbox, recusando ou bloqueando as que exigiriam aprovação. A política não substitui nem amplia o sandbox.

Cada `setupSkill.py` de `shikigami-skills/` é responsável exclusivamente pela configuração da sua skill. Ele recebe a pasta da instância do Onmyōji, apresenta seu próprio menu e preserva perfis existentes até haver confirmação explícita. Todo novo ou alterado fluxo de gravação deve validar o resultado, manter backup temporário quando substituir dados e restaurar a configuração anterior em caso de falha. Wizards aceitam `X` ou `Esc` (quando o terminal o transmite, normalmente seguido de Enter) para cancelar sem gravar alterações parciais.

Quando uma skill precisa da referência `vault_profile`, o configurador lê os perfis em `configs/mcp/credentials.toml` e oferece um seletor numérico. Não solicite esse identificador como texto livre; se ainda não houver perfis de vault, informe que o operador deve criar um no menu **K. KeePass**.

As novas referências KeePass sugeridas pelo setup usam somente os grupos `<Shikigami>/Serviço` ou `<Shikigami>/MCP`; o título da entrada é formado por `<Integração>:<perfil>:<finalidade>`. Referências já configuradas e caminhos personalizados permanecem válidos e não são migrados automaticamente.

Após a escolha do perfil de vault MCP, sugira a entrada de credencial no formato `APIs/<Integração>:<perfil-da-skill-em-CamelCase>`, por exemplo `APIs/Notion:Laveli` para o perfil local `laveli`. O usuário pode ajustar a sugestão ao criar uma configuração; não substitua uma entrada já configurada durante edição.

Quando uma skill oferecer teste de perfil, ele deve selecionar um perfil existente e executar somente uma operação de leitura mínima. O resultado deve confirmar a autenticação ou descrever a falha sem imprimir credenciais, tokens nem a resposta completa da API.

## Prontidão do daemon e do Telegram

O serviço do sistema operacional, o controle local do supervisor e o Gateway de Conversas têm estados distintos. Quando o setup aplica uma alteração com reinício do daemon, aguarda o controle da instância e, se habilitado, o Gateway de Conversas. O pareamento aguarda o gateway responder antes de solicitar o PIN e apresenta o motivo operacional quando essa prontidão não é confirmada, incluindo gateway desabilitado, falha de inicialização ou erro de comunicação. As consultas do pareamento usam o mesmo `CODEX_HOME`, runtime Python e conta operacional da instância.

O painel Web, o assistente de migração e a atualização do sistema usam o mesmo controle do daemon. Havendo serviço registrado, a operação passa pelo gerenciador do sistema operacional. Um reinício só é confirmado quando o supervisor anterior saiu e uma nova execução responde com a versão e a configuração atuais. No modo serviço, o PID que responde também precisa ser o PID informado pelo gerenciador. Falhas e processos fora do serviço são apresentados como pendências, sem anunciar sucesso. Consulte o [contrato de controle e diagnóstico do daemon](../onmyoji-daemon/docs/daemon-lifecycle.md).

> [!NOTE]
> O teste controlado do Codex App Server confirma a execução do agente. Ele não confirma que o supervisor ou o Gateway de Conversas estejam disponíveis para pareamento. Para preparar o gateway, consulte os [estados de inicialização e pareamento](../onmyoji-daemon/docs/Telegram.md#inicialização-e-pareamento).

## Protocolo de discovery e perfis

Todo `setupSkill.py` em `shikigami-skills/` aceita `--action describe --json` e retorna, no mínimo, os campos `id`, `title` e `description`. O configurador geral usa somente esses campos para descobrir e exibir a skill. Campos adicionais são opcionais e não fazem parte do contrato consumido pelo setup central.

Uma skill própria pode também aceitar estas ações:

- `status`: faz um diagnóstico sem gravar a configuração da skill; retorna ao menos `configured` e `valid` em JSON.
- `configure`: abre o menu interativo da própria skill. Ele cria ou altera arquivos somente após a confirmação e a validação apropriadas.

O servidor MCP interno atende a BTG Empresas, EccoVox, AWS, MySQL, BIS2CMD, BIS10CMD, Google e Spotify. Gerencie os perfis disponíveis no painel Web em **Configurações › MCP: Integrações**. Consulte a documentação específica em `onmyoji-daemon/docs/mcp-*.md`, incluindo a [integração Google MCP](../onmyoji-daemon/docs/mcp-google.md) e a [integração Spotify MCP](../onmyoji-daemon/docs/mcp-spotify.md).

Administre os perfis Todoist, Forward Email, Omie e Notion em **Configurações › MCP: Integrações** na WebUI. [Todoist](../onmyoji-daemon/docs/mcp-todoist.md) · [Forward Email](../onmyoji-daemon/docs/mcp-forward-email.md) · [Omie](../onmyoji-daemon/docs/mcp-omie.md) · [Notion](../onmyoji-daemon/docs/mcp-notion.md)

As telas **BIS2CMD** e **BIS10CMD** também ficam em **Configurações › MCP: Integrações**. Se ainda não houver um perfil para o cliente Java instalado, autorize o JAR e a pasta com o comando de instalação local indicado no painel. [Perfis BIS no painel](../webui/docs/ui-guide.md#bis2cmd-e-bis10cmd)

Para Cloudflare, cadastre os recursos em **Configurações → Cloudflare → Contas e Zonas** e publique a seleção na guia **MCP**. [Operações Cloudflare](../onmyoji-daemon/docs/mcp-cloudflare.md)

Configure o SSH em **Configurações → MCP: Ferramentas → SSH** no painel. [Perfis e autenticação SSH](../onmyoji-daemon/docs/mcp-ssh.md#configurar-no-painel)

Em **Configurações › MCP: Ferramentas**, as telas de [PDF, OCR e Excel](../webui/docs/ui-guide.md#pdf-ocr-e-excel) permitem gerenciar perfis, ajustar limites e retenção, diagnosticar o ambiente e preparar bibliotecas Python.

No mesmo grupo, [Tabelas de dados](../webui/docs/ui-guide.md#tabelas-de-dados) permite revisar e instalar migrações das skills, validar a integridade e configurar a ativação dos schemas e a permissão de autoria.

## Validação em uma instância Shikigami

1. Desenvolva e valide as alterações da base no repositório Onmyōji. Integre-as à `main` do Onmyōji e publique essa branch no `origin` da base. Use essa publicação como referência para distribuir a mesma versão às instâncias.
2. Na instância de validação, confirme que `upstream` aponta para o repositório Onmyōji e incorpore `upstream/main` pela tela **Atualização do sistema**.
3. Confirme a versão incorporada e valide a funcionalidade na própria instância. Para mudanças na Web UI, sirva o diretório público da instância e confira se a página identifica o Shikigami esperado. [Prévia da Web UI](draft/web-ui.md#iniciar-a-prévia)

Em **Configurações › Atualização do sistema**, **Consultar upstream** verifica a revisão disponível. **Atualizar Shikigami** abre a revisão de alterações locais quando houver algo a preservar. Depois da preservação, o painel integra o upstream automaticamente. Com a árvore limpa desde o início, o painel pede uma confirmação para iniciar. A publicação de alterações locais usa o `origin` validado do Shikigami. [Atualizar pelo navegador](draft/web-ui.md#atualizar-pelo-navegador)

Após integrar alterações, o painel reinicia o daemon que estava ativo e recarrega a interface quando a nova execução confirma a versão e a configuração instaladas. Um daemon parado permanece parado. No Windows, a atualização aguarda o encerramento completo do serviço e do supervisor antes de migrar ou iniciar outra instância. Se a espera de parada expirar, o painel verifica novamente o estado real do serviço e avança quando confirma a parada. O registro de recuperação permite retomar uma atualização interrompida.

## Funções do setup geral

Os comandos não interativos de compatibilidade de `setupOnmyoji.py` permitem listar o estado, habilitar ou desabilitar skills em `configs/shikigami/skills.toml`. A Web é a interface de administração das integrações. O servidor MCP interno publica as ferramentas habilitadas. A gravação do bloco gerenciado do Codex preserva opções não gerenciadas e cria backup temporário antes da validação.
