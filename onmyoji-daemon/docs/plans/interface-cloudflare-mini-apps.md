# Plano da interface Cloudflare e da publicação de Mini Apps

**Proposta para revisão · 29 de novembro de 2026**

Em **Configurações > Integrações > Cloudflare**, a instância administra o executável, cadastra as contas e zonas que controla e publica serviços HTTP(S) por túneis. Em **Configurações > Serviços > Mini Apps**, o operador escolhe como disponibilizar as aplicações usando um hostname desse catálogo. A tela Cloudflare será a primeira a aplicar o padrão de formulários assíncronos reutilizável pelo portal. O [plano de gestão Cloudflare](gestao-cloudflare.md) detalha a arquitetura dos conectores, as permissões e a recuperação de operações.

## Ponto de partida

A Web UI atual reúne executável, diagnóstico completo e publicação do Gateway numa página. O formulário salva uma conta, uma zona, um hostname e uma referência KeePass no mesmo `tunnel.toml`. A inspeção da publicação prepara o Gateway HTTPS e o serviço Tunnel. O PHP redireciona após os formulários, enquanto a tela de atualização do sistema já demonstra consultas `fetch`, progresso e troca parcial de conteúdo. [Tela Cloudflare](../../../webui/src/cloudflare-view.php) · [Ponte PHP](../../../webui/src/cloudflare.php) · [Configuração do Tunnel](../../src/onmyoji_daemon/cloudflare_tunnel/configuration.py) · [Atualização do sistema](../../../webui/public/assets/update-progress.js)

Mini Apps já recebe a origem pública do Supervisor e declara os listeners `/a` e `/oauth`. O Gateway tem um `public_origin` e resolve listeners pelo primeiro segmento do caminho. Publicar um segundo hostname apontando para esse Gateway, por si só, pode encaminhar os mesmos listeners nos dois endereços. A escolha de hostname por consumidor precisa fazer parte do contrato de roteamento. [Coordenador de publicação](../../src/onmyoji_daemon/supervision/publication.py) · [Proxy do Gateway](../../src/onmyoji_daemon/gateway/component/proxy.py) · [Publicação de Mini Apps e OAuth](../mini-apps.md#publicação-externa-compartilhada)

## As três abas Cloudflare

### 1. Executável

Abrir nesta aba. Mostrar o `cloudflared` em uso, a versão confirmada, o caminho e a origem da instalação. Verificar primeiro o executável configurado e depois as instalações conhecidas no ambiente da conta que roda o daemon. Apresentar candidatos encontrados e permitir selecionar um executável confiável do sistema, com caminho e versão verificados. A descoberta reflete o ambiente do conector, pois o `PATH` do PHP pode ser diferente.

**Instalar** ou **Atualizar** usa o instalador oficial existente com validação de plataforma, SHA-256 e `--version`. A cópia gerenciada fica numa pasta versionada da instância Akuma, mantendo a versão anterior para restauração. A instalação externa adotada continua no seu caminho. Se uma troca afetar conectores ativos, informar quais serão reiniciados e acompanhar a saúde deles após aplicar. Verificação e diagnóstico podem rodar antes de cadastrar uma conta ou zona. [Instalador atual](../../src/onmyoji_daemon/cloudflare_tunnel/installer.py) · [Seleção e atualização do binário](../publicacao-externa.md#configuração-e-operação)

**Executar diagnóstico** abre um diálogo sobreposto imediatamente. O conteúdo apresenta progresso e o resultado de cada verificação local, incluindo localização, versão, arquitetura, permissão de execução e acesso à pasta gerenciada. Uma consulta à release pode indicar atualização ou indisponibilidade da fonte. O diálogo oferece **Fechar** e **Tentar novamente** se a consulta falhar. `Esc` fecha e devolve o foco ao botão. O teste de credenciais pertence à segunda aba. O teste de conexão do túnel e da origem publica seu resultado junto à rota ou à publicação que o solicitou. [Padrão de diálogo modal](https://www.w3.org/WAI/ARIA/apg/patterns/dialog-modal/)

### 2. Contas, zonas e hostnames

| Cadastro | Campos e ações |
| --- | --- |
| **Contas** | Alias, `Account ID`, referência KeePass do API Token de Tunnel e resultado do teste de acesso. Uma conta pode ter várias zonas e vários túneis. |
| **Zonas** | Domínio, `Zone ID`, conta associada, referência KeePass do API Token de DNS e estado da zona. Ao testar, conferir o nome do domínio, a conta indicada pela API e o acesso real aos registros. |
| **Hostnames** | Nome completo associado à zona, como `apps.exemplo.com`, e estado de uso. Exibir **Disponível**, **Reservado** ou **Publicado**, com identificação do consumidor quando houver vínculo. Cadastrar o nome no catálogo sem publicar DNS. |

No formulário, **conta** e **zona** têm ações de consulta e edição próprias. Permitir informar os IDs no cadastro e oferecer descoberta apenas quando a credencial der acesso à listagem. A aba descreve a permissão de cada token e mostra o perfil e a entrada KeePass vinculados. O valor do token é inserido ou rotacionado pelo fluxo de Cofres KeePass e resolvido pelo daemon. O teste informa o que conseguiu ler. A permissão de escrita é confirmada quando uma operação autorizada a utiliza. [IDs da Cloudflare](https://developers.cloudflare.com/fundamentals/account/find-account-and-zone-ids/) · [Detalhes da zona](https://developers.cloudflare.com/api/resources/zones/methods/get/) · [Permissões da API](https://developers.cloudflare.com/fundamentals/api/reference/permissions/)

Um hostname disponível pode ser escolhido por Mini Apps ou por uma rota externa. Se o operador começar pela zona em outra tela e informar um novo subdomínio, usar o mesmo cadastro e a mesma validação de unicidade. Tratar domínio, zona, hostname e publicação como referências distintas. Antes de remover ou trocar uma referência usada, mostrar quais publicações dependem dela e exigir a retirada ou reatribuição pelo fluxo correspondente. O seletor apresenta uma descrição curta do uso e link para a tela proprietária.

### 3. Túneis e rotas

Mostrar os túneis por conta, os conectores que a instância opera e suas rotas. Um túnel pode receber várias rotas de zonas da mesma conta. A partir de **Nova rota**, selecionar uma zona, escolher ou cadastrar o hostname, usar um túnel gerenciado elegível ou criar outro e indicar a origem HTTP(S). A conta da zona determina quais túneis entram no seletor. [Roteamento do Cloudflare Tunnel](https://developers.cloudflare.com/tunnel/concepts/routing/)

Exemplo. Na zona `exemplo.com`, publicar `painel.exemplo.com` para um serviço em `http://127.0.0.1:8080` na máquina do Akuma ou para uma origem HTTPS alcançável em outra máquina. O conector encaminha o tráfego diretamente à origem autorizada. O navegador continua mostrando o hostname público. Uma mudança de URL no navegador é uma operação HTTP 3xx com contrato próprio. [Parâmetros da origem e TLS](https://developers.cloudflare.com/tunnel/troubleshooting/https-origins/) · [Single Redirects](https://developers.cloudflare.com/rules/url-forwarding/single-redirects/)

Antes de aplicar, mostrar a conta, o túnel, o hostname, a origem e as mudanças de DNS e ingress. Validar a origem do ponto de vista da máquina do conector, TLS quando aplicável e conflito com DNS ou publicações existentes. Para origens privadas aprovadas, explicitar qual política controla o acesso pelo hostname público. Após confirmar, acompanhar conector, DNS, TLS público e resposta da origem separadamente. A interface distingue zona aguardando delegação, certificado em emissão e falha na origem. A retirada da rota e a parada local do conector são operações distintas. [Diagnóstico de origem HTTPS](https://developers.cloudflare.com/tunnel/troubleshooting/https-origins/) · [Certificado de borda](https://developers.cloudflare.com/ssl/edge-certificates/universal-ssl/enable-universal-ssl/)

O inventário identifica a publicação interna do Gateway como recurso com proprietário e aponta para **Mini Apps** quando pertinente. A terceira aba edita rotas de aplicações externas ao Onmyōji. Cada prévia identifica o recurso e a revisão que o daemon revalida ao confirmar. O rollback compara o ID e o conteúdo do registro DNS, além da revisão do ingress, antes de restaurar recursos de propriedade comprovada. [Operações de publicação](gestao-cloudflare.md#aplicação-e-recuperação-de-uma-mudança)

## Tela de Mini Apps

Em **Serviços > Mini Apps**, a seção **Publicação** oferece o seletor de zona e hostname, o estado local e público e as ações de preparar, testar, recuperar e restaurar a publicação integrada. O operador pode escolher um hostname disponível ou registrar um subdomínio naquela zona pelo mesmo catálogo. A tela mostra a URL pública, seus listeners e os callbacks OAuth que dependem dela, quando existirem. A configuração guarda o vínculo por referência estável. O Supervisor fornece a origem pública efetiva ao serviço, como faz hoje. [Contrato de publicação externa](../publicacao-externa.md#contrato-de-listeners) · [Broker OAuth](../../src/onmyoji_daemon/mcp/oauth_broker.py)

### Transição da publicação existente

1. Importar a configuração local de forma idempotente. Criar no catálogo a conta, a zona e as referências KeePass que puderem ser identificadas. Apresentar o hostname atual como vínculo reservado da publicação do Gateway, com o arquivo existente como fonte desse vínculo até unificar quem o lê e grava. Preservar o UUID do túnel, a CA, o DNS, o ingress, as URLs de Mini Apps e os callbacks OAuth. A credencial combinada anterior pode referenciar os dois escopos durante a transição. A importação registra configurações incompletas para revisão e preserva a publicação remota.
2. Levar o fluxo de provisionamento e recuperação existente para Mini Apps. A primeira versão pode exibir o vínculo legado e seguir usando a origem pública única. O Gateway e os conectores externos podem rodar de modo independente. A mesma seção indica quando Mini Apps está disponível localmente e o que falta para ficar disponível pela Internet.
3. Habilitar a escolha de outro hostname após validar roteamento por **hostname e prefixo**, com origem canônica e listeners autorizados para cada vínculo. A primeira mudança de domínio revisa a disponibilidade pública, as origens permitidas, os cookies e as URIs OAuth cadastradas. A prévia mostra o impacto. Se houver troca de callbacks, manter o endereço anterior atendendo os provedores até atualizar as URIs e encerrar os fluxos em andamento. Rotas de outros consumidores permanecem vinculadas aos seus próprios hostnames.

> [!IMPORTANT]
> O vínculo legado pode atender Mini Apps, OAuth e outros listeners. Trocar o hostname canônico é uma operação própria com validação ponta a ponta. Cadastrar um domínio, editar uma referência KeePass ou criar uma rota externa não constitui essa operação.

## Padrão assíncrono do portal

- **Navegação e formulários.** Dar a cada aba uma URL própria dentro da seção Cloudflare. Com JavaScript, alternar sem recarregar e manter rascunhos, posição e foco. Voltar e avançar recuperam a aba. Aplicar teclado, `aria-selected` e painel associado. Preservar os formulários HTML com POST e redirecionamento como fallback. [Padrão de abas](https://www.w3.org/WAI/ARIA/apg/patterns/tabs/)
- **Respostas parciais.** Criar um controlador JavaScript pequeno e compartilhado, aplicado de forma explícita aos formulários do portal. `fetch` na mesma origem envia os campos, CSRF e revisão pelo contrato existente. A ação responde com estado, mensagem, erros de campo, metadados da operação e, quando necessário, fragmentos renderizados pelos mesmos templates PHP. O cliente atualiza somente os blocos autorizados. Campos alterados em outra aba ou que ainda estão sendo editados são preservados.
- **Feedback.** Progresso, avisos e resultados das ações usam as notificações do topo do portal, dispensáveis por clique ou pelo botão de fechar. Em um diálogo, a notificação pertence ao próprio diálogo. A validação leva o foco ao primeiro campo inválido. Uma ação em curso impede envio duplicado. Em caso de conflito de revisão, preservar a edição local e informar como reenviar com o valor atual. Na mesma seção, um aviso dispensado só volta quando seu conteúdo mudar ou o operador solicitar a consulta novamente. [Contrato de notificações do portal](../../../docs/draft/web-ui.md#arquitetura-e-contratos)
- **Operações longas.** Enfileirar a ação pelo daemon e devolver `operation_id` assim que for aceito. Consultar o estado com intervalo limitado e encerrar ao receber o resultado ou sair da tela. Voltar à aba permite retomar o acompanhamento. Fechar o diálogo encerra a visualização, enquanto o daemon conserva o estado da operação. Em falha de rede após uma escrita, consultar o resultado antes de oferecer nova tentativa.
- **Limites.** O servidor mantém autenticação, CSRF, ações permitidas por seção, validação de entrada e revisão concorrente. PHP, setup de terminal e MCP usam as mesmas operações do daemon. Diagnósticos e fragmentos expõem apenas metadados permitidos. Senhas, tokens e a saída bruta dos processos ficam fora da página, da sessão e das notificações. [Diretrizes da Web UI](../../../docs/draft/web-ui.md#segurança-e-operação)

## Sequência de implementação e aceite

| Etapa | Entrega | Aceite |
| --- | --- | --- |
| **1. Executável e padrão do portal** | Navegação em abas, formulários com resposta parcial, feedback compartilhado e diálogo de diagnóstico do executável. Preservar acesso ao provisionamento atual durante a transição. | Confirmar detecção do sistema e instalação gerenciada em Windows e Linux, usando o ambiente do daemon. Testar teclado, foco restaurado, celular, voltar/avançar, alterações sem recarga e fallback sem JavaScript. |
| **2. Contas, zonas e hostnames** | Catálogo com referências KeePass, testes de acesso por capacidade e importação do vínculo legado. Mini Apps mostra o vínculo atual e recebe o fluxo de publicação já existente. | Cadastrar várias contas e zonas, detectar conta divergente e usar a mesma validação no terminal e na Web UI. Repetir a importação e conferir que DNS, Tunnel ID e callbacks permanecem operantes. |
| **3. Túneis e rotas externas** | Inventário, criação e adoção, supervisão independente, publicação com prévia e diagnóstico por rota. | Publicar dois hostnames na mesma conta, operar um túnel de outra conta separado e alcançar origens na mesma máquina e em outra. Conflito DNS, falha de conector e rollback preservam a publicação integrada. |
| **4. Seleção de hostname em Mini Apps** | Vínculo de publicação por consumidor, verificação de host e prefixo no Gateway e alteração assistida do hostname. | Publicar Mini Apps sob um hostname do catálogo e exercitar `/a`, OAuth, cookie e origens permitidas. Provar que hosts alternativos não recebem listeners alheios e que o caminho legado permanece recuperável. |

Usar Cloudflare simulada nos testes automatizados e uma zona de homologação para verificar DNS, certificado, acesso à origem e callbacks reais. Após validar o padrão na tela Cloudflare, aplicar as mesmas convenções às outras seções conforme seus fluxos forem revisados.
