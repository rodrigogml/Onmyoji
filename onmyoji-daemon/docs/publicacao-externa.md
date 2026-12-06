# Publicação externa compartilhada

O Daemon oferece dois serviços independentes para publicar listeners locais em
um hostname Cloudflare. `gateway` recebe HTTP e roteia pelo primeiro segmento do
path; `cloudflare-tunnel` administra a conexão Cloudflare e o processo
`cloudflared`. Mini Apps hospeda aplicações e Callbacks atende as integrações OAuth.

```text
Cloudflare → cloudflared → Gateway HTTPS → listener local
                                          ├─ /a/...     → Mini Apps
                                          ├─ /oauth/... → Callbacks (compatibilidade)
                                          └─ outro prefixo → serviço registrado
```

O Gateway integrado mantém um Tunnel e um hostname por instância. Seu ingress
contém uma única origem Gateway e o fallback final `http_status:404`. Os
listeners são selecionados no Gateway pelo primeiro segmento do caminho.
Túneis externos da instância encaminham diretamente à origem cadastrada em
Cloudflare. Na publicação da Web UI, seu proxy HTTPS encaminha as rotas OAuth
conhecidas diretamente a Callbacks. Consulte [OAuth remoto](../../docs/integrations/mcp-oauth.md).

## Configuração e operação

Abra **Daemon > Publicação externa**. O menu pode ser usado sem Mini Apps ativo.
Ele reúne configuração, diagnóstico, instalação, provisionamento, ciclo de vida,
listeners e migração legada. Gateway e Tunnel iniciam por escolha do operador;
a habilitação controla a retomada no próximo início do Daemon.

Na central do setup, **F. Cloudflare** abre as ações de publicação e dá acesso
aos perfis do MCP de zonas e registros DNS em **D. Perfis DNS**.
[Perfis e operações DNS](mcp-cloudflare.md)

Na Web UI, use **Configurações > Cloudflare** para cadastrar contas e zonas,
selecionar o executável e consultar o inventário remoto. Use **Túneis** para
editar, testar, ativar e excluir túneis do catálogo. O destino do tipo Web UI
usa automaticamente o HTTPS de loopback na porta do painel. Os endereços
aceitos pelo painel são configurados à parte. [Configuração da Web UI](../../docs/setup.md#painel-administrativo)

A configuração, o provisionamento, o diagnóstico e a recuperação da publicação
legada do Gateway são feitos em **Daemon > Publicação externa**, no setup de
terminal. Essa publicação pode servir links de Mini Apps e URIs OAuth que já
foram cadastradas nos provedores.

Use **!. Diagnóstico da publicação externa** para verificar pré-requisitos,
runtime, credencial KeePass, executável, serviços, origem HTTPS e conexão. O
diagnóstico funciona mesmo sem configuração ou serviços iniciados, apresenta
cada etapa e indica a ação para resolver cada pendência. Ele não instala,
inicia nem provisiona recursos. A opção 2 mantém acesso ao mesmo diagnóstico.
A última operação relevante mostra etapa, código de erro e próximo passo;
instalar outro binário não oculta uma falha de publicação. Pendências impedem
que o resultado anuncie a publicação como pronta. Mini Apps é opcional.
A presença da credencial no cofre não comprova suas permissões Cloudflare;
a confirmação remota acontece no provisionamento explícito.

Use **W. Wizard de publicação externa** para preparar a instância em sequência:
daemon, credencial, identificadores e hostname, executável, Gateway HTTPS,
provisionamento e retomada automática. O wizard pede confirmação antes de
provisionar Tunnel, ingress e DNS e apresenta o diagnóstico final. `X` cancela
a etapa atual; alterações já confirmadas, inclusive uma credencial salva no
KeePass, permanecem disponíveis para retomar o assistente.

A configuração começa pelo API Token no perfil de vault MCP: é possível
reutilizar uma senha existente, substituí-la ou criar a entrada com digitação
oculta. A sugestão para uma instância nova é
`<Shikigami>/Serviço/CloudflareTunnel:APIToken`. A configuração mantém somente
as referências do perfil e da entrada. Depois são solicitados:

- **Account ID:** identificador da conta Cloudflare, com 32 caracteres
  hexadecimais; não é o API Token.
- **Zone ID:** identificador do domínio administrado pela Cloudflare, também
  com 32 caracteres hexadecimais.
- **Hostname:** endereço público completo, como `tsuki.exemplo.com`, sem esquema,
  porta ou caminho. O túnel não exige informar o IP público do computador.

Os identificadores e o hostname são dados de configuração local em
`tunnel.toml`; o segredo permanece no KeePass. Antes de descobrir e publicar, a
consulta remota verifica se o Zone ID corresponde ao domínio do hostname (por
exemplo, `laveli.com.br` para `lavelinha.laveli.com.br`). Uma divergência
interrompe o processo sem modificar DNS, mesmo quando a listagem da zona não
contiver o hostname. Se a consulta da identidade da zona não for permitida,
a publicação é interrompida para evitar escrita em uma zona não verificada.
Consulte
[onde localizar os IDs](https://developers.cloudflare.com/fundamentals/account/find-account-and-zone-ids/)
e as [permissões do API Token para Tunnel e DNS](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/get-started/create-remote-tunnel-api/).

| Dados locais, não versionados | Localização |
| --- | --- |
| Porta HTTPS do Gateway | `configs/daemon/services/gateway/config.toml` |
| Reservas de listeners | `configs/daemon/services/gateway/listeners.sqlite3` |
| Certificados e chaves privadas do Gateway | `state/daemon/services/gateway/tls/` |
| Identidade, origem e referências KeePass do Tunnel | `configs/daemon/services/cloudflare-tunnel/tunnel.toml` |
| Histórico e resultados das operações do Tunnel | `state/daemon/services/cloudflare-tunnel/operations.json` |
| Versões gerenciadas do executável | `state/daemon/services/cloudflare-tunnel/bin/versions/` |
| Checkpoints da migração | `configs/daemon/services/cloudflare-tunnel/migration.json` |
| Prévias e backups de recuperação remota | `state/daemon/services/cloudflare-tunnel/publication-recovery/<preview_id>.json` |

Os backups antigos em `configs/daemon/services/cloudflare-tunnel/publication-recovery/`
continuam disponíveis para leitura. Se o mesmo identificador existir em `state/`,
a recuperação usa essa cópia. As novas prévias e transições são gravadas em `state/`.

O Gateway usa inicialmente `127.0.0.1:39390`. Sua porta é configurável e entra
em vigor após reinício. Mini Apps mantém o HTTPS local, normalmente em `39391`.
Alterar a origem do Gateway, inclusive o caminho do arquivo da CA, invalida a
confirmação do ingress anterior. Após atualizar a instância, inicie o Gateway e
provisione novamente o Tunnel para que o conector use a CA em `state/`. Se o
ingress já tiver sido alterado na Cloudflare, revise a prévia de reutilização da
publicação antes de aplicar a troca.

Se a publicação existente encaminhar para outro serviço local, como o painel,
preserve a rota ao atualizar a referência da CA na Cloudflare. Na próxima
ativação após a migração, o daemon pode retomar o conector quando o mesmo Tunnel
contiver apenas a rota HTTPS desse hostname e o fallback 404. O daemon confere
a CA em `state/` e valida o TLS da origem local antes de iniciar o conector.
A confirmação do ingress do Gateway continua pendente enquanto o hostname
apontar para a outra origem.

O Tunnel seleciona um perfil KeePass existente e uma entrada com o API Token.
Edições parciais preservam Tunnel ID, nome e referências anteriores. O token da
API e o token de execução não são persistidos; o subprocesso recebe o token de
execução pelo ambiente, sem argumento de linha de comando. O setup não renomeia
entradas KeePass já configuradas.

O primeiro provisionamento valida o executável e oferece instalação quando ele
está ausente ou inválido. O download gerenciado usa a pasta da instância em
`state/`, a release oficial, seu SHA-256 e uma execução `--version`. Os arquivos
temporários do download ficam em `tmp/`. Caminhos absolutos fora de `configs/`
podem ser usados para localizar e selecionar uma instalação existente.
Ao atualizar uma instância com a instalação gerenciada antiga, a migração do
estado move suas versões para `state/` com o daemon parado. O daemon reconhece
referências ao antigo diretório gerenciado e resolve o novo caminho.
O serviço reporta separadamente falhas de plataforma, rede, integridade,
permissão e execução. Não há elevação silenciosa de privilégios.

**3. Instalar ou atualizar cloudflared** funciona antes de informar conta,
domínio ou credencial. Somente metadados do binário são gravados nesse caso;
isso não marca o Tunnel como configurado nem inicia uma conexão externa.
O diretório de busca é inspecionado antes de qualquer confirmação de download.
O setup procura executáveis conhecidos, testa `--version` e compara com a
release estável oficial. Se encontrar mais de um executável válido, pede a
seleção pelo caminho e versão. Também é possível informar o caminho completo
do arquivo.

**Usar o executável existente** é a escolha inicial: registra o caminho absoluto
para que o serviço e os diagnósticos utilizem essa instalação, sem copiar,
baixar ou substituir o arquivo. Uma atualização disponível é oferecida como
ação separada e usa uma cópia gerenciada em `versions/`. Falha na consulta da
release é apresentada e não impede reutilizar uma instalação local validada.
Cada binário é revalidado pelo serviço antes de salvar sua seleção. A validação
de versão de um arquivo externo não comprova sua origem ou integridade oficial;
o SHA-256 oficial continua sendo exigido nas novas instalações gerenciadas.

O provisionamento aguarda a confirmação da origem HTTPS e da CA pelo Supervisor
antes de enviar qualquer alteração à Cloudflare.

### Confirmar o caminho público pelo navegador

Ao concluir a preparação do Tunnel, o setup oferece um teste por clique. Também
é possível repeti-lo em **Publicação externa > T. Testar acesso público**. O teste
exige o Gateway HTTPS pronto e o Tunnel configurado, provisionado e conectado, com o ingress
confirmado para a origem atual. Se faltar algum requisito, o setup explica a
pendência; concluir a configuração não equivale a confirmar acesso público.
Mini Apps não participa desse teste.

O setup mostra um link HTTPS no hostname configurado, com um path imprevisível
criado somente para aquela tentativa. Abra o link no navegador: a página informa
que a requisição chegou ao listener HTTPS do Gateway, e o setup recebe a mesma
confirmação. Somente o `GET` no path exato da sessão, dentro do prazo,
confirma a tentativa. DNS resolvido, processo ativo e respostas de
outras páginas não substituem esse acesso.

A tentativa dura até 120 segundos. `X` cancela a espera e encerra o teste;
expiração, cancelamento, conclusão ou encerramento do Gateway invalidam o
endpoint. Uma nova tentativa gera outro link. O endpoint usa um caminho sob
`/internal/publication-test/`, reservado ao Gateway, sem criar um listener
persistente ou ocupar prefixos das aplicações. O nonce do link e o estado da
tentativa ficam somente em memória, sem tokens Cloudflare na URL ou gravação
do link em logs HTTP.

> [!NOTE]
> O resultado confirma a chegada desta requisição ao Gateway da instância.
> O link usa o hostname configurado; os headers recebidos não autenticam a
> origem pública da requisição, pois podem ser reescritos pelo conector.
> Não testa autenticação nem funcionamento dos consumidores, como `/a/` e
> `/oauth/`. Regras Cloudflare Access, WAF, DNS ou conectividade podem impedir
> o clique de chegar; nesse caso o setup não declara o domínio validado.

O CLI oferece o mesmo contrato para acompanhamento manual:

```powershell
python -B -m onmyoji_daemon.cli --onmyoji-root C:/x/Onmyoji gateway publication-test start --confirm
python -B -m onmyoji_daemon.cli --onmyoji-root C:/x/Onmyoji gateway publication-test status <test_id>
python -B -m onmyoji_daemon.cli --onmyoji-root C:/x/Onmyoji gateway publication-test cancel <test_id>
```

`start` retorna o link e um `test_id` administrativo distinto do nonce público.
`status` retorna `waiting`, `confirmed`, `expired` ou `cancelled`; consultar o
estado não confirma o teste. Se a espera for abandonada, a expiração ainda
encerra o endpoint sem depender do setup. Os testes automatizados exercitam o
contrato localmente; a confirmação do domínio real exige o clique autorizado
na instalação em operação.

### Recuperar uma publicação após reinstalar

O wizard e **4. Preparar ou recuperar publicação** consultam DNS e Tunnels da
conta com a credencial KeePass selecionada. Um CNAME para `*.cfargotunnel.com`
permite descobrir a identidade do Tunnel sem arquivos da instalação anterior.
Sem DNS, a consulta usa o ID configurado ou procura o nome do Tunnel.

Quando encontra uma publicação compatível, o setup mostra hostname, nome e ID
do Tunnel, origem atual, nova origem e se o CNAME será reutilizado ou criado.
Se o ID local divergir do DNS, a prévia informa a troca do ID local que será
feita somente após confirmação.
Somente após a confirmação **Reutilizar este Tunnel e substituir a configuração
desta publicação? [s/N]** aplica a origem HTTPS e a CA do Gateway atual. O Tunnel
é preservado; o DNS compatível permanece intacto. Sem publicação anterior, a
criação de Tunnel, ingress e DNS exige sua própria confirmação.

A consulta valida leitura na API e acesso ao token de execução. Permissão de
escrita só é comprovada ao aplicar a operação: um token administrativo deve
permitir editar Cloudflare Tunnel na conta e DNS na zona. O token de execução
do conector não substitui esse API Token. Falhas HTTP indicam a operação e a
revisão necessária sem expor a credencial.

Cada prévia de reutilização recebe um ID e um snapshot local, sem tokens. Sua
aplicação vale por quinze minutos e compara novamente configuração local, CA,
DNS e ingress remoto; qualquer divergência exige nova consulta e confirmação.
Os backups continuam disponíveis para restauração após esse prazo. A consulta
nunca altera os recursos Cloudflare, mas pode salvar a prévia local.

> [!IMPORTANT]
> A recuperação automática aceita um Tunnel administrado remotamente e
> exclusivo deste hostname, sem filtros de caminho ou outras publicações.
> DNS externo, Tunnels locais e regras compartilhadas recebem diagnóstico
> acionável; o setup não apaga recursos alheios para resolver conflitos.

**9. Restaurar publicação anterior** lista backups de substituições iniciadas
ou concluídas e pede confirmação. Restaura o ingress anterior e as definições
locais, preservando o DNS preexistente; pode remover somente o CNAME criado
pela própria substituição. Mudanças externas posteriores impedem a restauração
automática. A disponibilidade restaurada depende da execução da origem antiga;
o rollback não reinstala aplicações nem configurações legadas.

Na adoção de uma publicação existente, o setup confirma a gravação remota com
releituras limitadas, permitindo apenas valores padrão documentados que a
Cloudflare acrescente ou omita em `originRequest`. Nunca considera equivalentes
alterações de hostname, serviço, `caPool`, desativação de verificação TLS ou
outras regras. Em divergências, exibe **somente caminhos de campos**, sem
valores sensíveis, preservando o backup e impedindo confirmação local. A
restauração aplica a mesma comparação conservadora.

As mesmas operações estão disponíveis no CLI:

```powershell
python -B -m onmyoji_daemon.cli --onmyoji-root C:/x/Onmyoji cloudflare-tunnel inspect-publication --wait
python -B -m onmyoji_daemon.cli --onmyoji-root C:/x/Onmyoji cloudflare-tunnel adopt-publication --preview-id <id-da-previa> --confirm --wait
python -B -m onmyoji_daemon.cli --onmyoji-root C:/x/Onmyoji cloudflare-tunnel rollback-publication --preview-id <id-da-previa> --confirm --wait
```

No MCP, use `cloudflare_tunnel.inspect_publication`,
`cloudflare_tunnel.adopt_publication` e `cloudflare_tunnel.rollback_publication`.
As duas escritas exigem `preview_id` e `confirm=true`. Todas retornam
`operation_id` para acompanhamento e nunca repetem a escrita após reinício.

Atualizações são explícitas. A versão anterior permanece disponível e o menu
permite restaurá-la. Um executável externo só é substituído como referência
após adoção explícita; seu arquivo original não é sobrescrito.

Exemplos no runtime Python da instância:

```powershell
python -B -m onmyoji_daemon.cli --onmyoji-root C:/x/Onmyoji start gateway
python -B -m onmyoji_daemon.cli --onmyoji-root C:/x/Onmyoji start cloudflare-tunnel
python -B -m onmyoji_daemon.cli --onmyoji-root C:/x/Onmyoji cloudflare-tunnel provision --confirm --wait
python -B -m onmyoji_daemon.cli --onmyoji-root C:/x/Onmyoji gateway listeners list
```

Provisionamento, configuração RPC e instalação retornam uma operação com
`operation_id`. Consulte `cloudflare-tunnel operation-status <id>`; a opção
`--wait` acompanha instalação, atualização, rollback do binário e provisionamento.
Uma operação interrompida não é reaplicada automaticamente após reinício.

O histórico registra estado, progresso, horários, resultados e erros, incluindo
`activate` a cada início do conector, mesmo sem alteração da configuração do
túnel. Esses dados ficam em `state/`; `operations.json` não é configuração.
O setup aplica o layout de estado v2 com o daemon parado e move o arquivo legado
de `configs/daemon/services/cloudflare-tunnel/` preservando seu histórico.
Destinos existentes não são sobrescritos; resolva o conflito indicado pelo setup
antes de iniciar os serviços atualizados. O serviço recusa iniciar com histórico
legado em `configs/` (`legacy_operation_state`) e orienta executar o setup.

O CLI configura localmente quando o serviço está parado. Com o Tunnel em
execução, a configuração passa pela mesma fila de operações e o CLI acompanha
seu resultado; uma operação ocupada é recusada sem escrita paralela no arquivo.

O MCP oferece `gateway.*` e `cloudflare_tunnel.*`. Escritas exigem
`confirm=true`; operações longas são acompanhadas por
`cloudflare_tunnel.operation_status`. A integração `cloudflare.*` de DNS geral
continua separada. APIs antigas `mini-apps.tunnel.*`, ferramentas
`mini_apps.tunnel_*`, CLI `mini-apps tunnel` e administração HTTP do Tunnel em
Mini Apps foram removidas.

## Contrato de listeners

O consumidor deve ser registrado no Daemon como publicador HTTP. Ele expõe
`<namespace>.publication.describe` com a versão do contrato e seus listeners:
prefixo, endpoint local, prontidão e CA quando usar HTTPS. A identidade não vem
de um campo livre enviado pelo consumidor: o Supervisor atribui o proprietário
e a geração a partir do processo que consultou e valida a porta autorizada.
Somente o Supervisor sincroniza o registro privado do Gateway.

Cada prefixo é um segmento ASCII canônico em minúsculas e pertence a um único
serviço. Não há correspondência textual parcial: `app` não captura
`application`. O Gateway preserva integralmente o path aprovado e a query;
não remove o primeiro segmento. Caminhos ambíguos, traversal e codificações
estruturais alternativas são rejeitados. `internal` é reservado.

| Estado | Reserva do prefixo | HTTP |
| --- | --- | --- |
| Habilitado e disponível | Mantida | Encaminha ao proprietário |
| Habilitado e indisponível | Mantida | `503` |
| Desabilitado | Mantida | `404` |
| Removido ou inexistente | Livre | `404` |

Conflitos são transacionais: nenhuma rota do conjunto é alterada se houver
prefixo pertencente a outro serviço. Reiniciar o Gateway conserva as reservas,
mas exige nova confirmação dos destinos da geração atual. Parada, demora no RPC
ou desaparecimento de declaração nunca transferem propriedade nem removem uma
reserva automaticamente.

A remoção grava uma supressão persistente para o proprietário antigo, impedindo
que sincronizações recriem o listener. Restaurar é uma ação explícita e volta a
verificar conflitos. Outro proprietário pode assumir um prefixo já removido;
isso não autoriza o antigo a recuperá-lo automaticamente.

## HTTP, TLS e disponibilidade

O proxy suporta HTTP, streaming e WebSocket. O limite inicial de corpo é 64 MiB,
inclusive para upload chunked. A conexão ao destino tem limite de cinco segundos
e a inatividade HTTP de 200 segundos, compatível com callbacks OAuth. Streams e
WebSockets ativos não recebem um prazo total fixo.

Headers de aplicação, `Authorization`, cookies e `Set-Cookie` duplicados são
preservados. O Gateway não compartilha cookies entre clientes, não segue
redirects do backend e não descomprime suas respostas. Headers hop-by-hop são
removidos; `Host` usa a autoridade configurada, e headers de encaminhamento não
são aceitos como identidade do cliente. Logs HTTP não registram query strings,
cookies ou credenciais.

Os trechos cloudflared → Gateway e Gateway → Mini Apps ou Callbacks validam TLS por CAs
privadas explícitas. Não há `noTLSVerify` global. Autenticação e autorização de
negócio permanecem no serviço destinatário, incluindo Basic, claim, sessões,
segredos de callback, `state` OAuth e PKCE.

`running` indica processo ativo; conexão confirmada e ingress correspondente à
origem atual são estados separados. Mini Apps recebe do Supervisor um resumo
com origem pública configurada, disponibilidade, `checked_at`, `confirmed_at`
(última sincronização confirmada para a geração atual) e erro sanitizado.
`public_url` configurada não
prova acesso externo: consulte também `public_available` e o diagnóstico. Mini
Apps continua local quando a publicação falha. OAuth remoto exige que o
navegador possa alcançar o endereço HTTPS registrado no provedor.

### Recuperação de conectividade

O Onmyōji verifica `/ready` nas métricas locais de cada conector habilitado.
Isso cobre mudanças de rede e de IP público mesmo quando o processo continua
vivo. Com pelo menos uma conexão pronta, o conector permanece em operação.
Se a perda for sustentada depois da janela de reconexão nativa, o serviço
substitui apenas o `cloudflared` afetado. O túnel integrado ao Gateway tem
supervisão independente dos conectores do catálogo e uma janela de recuperação
menor. O primeiro início tem uma janela maior para a tentativa nativa de
conexão e fallback de protocolo.

Falhas de partida são repetidas com espera progressiva de até 60 segundos.
A retomada usa a identidade e a publicação existentes. Na primeira
substituição elegível, pode reaproveitar em memória o token de execução
do conector. A recuperação respeita a seleção do executável e a parada
administrativa. O Supervisor continua responsável por recuperar os serviços
que encerram com falha, com contenção da árvore de processos.

Consulte `cloudflare-tunnel status` para distinguir processo ativo, resposta
de `/ready`, conexões prontas e tempo até a próxima tentativa. Em
`gateway status`, `publication_health` mostra se uma sondagem HTTPS com
caminho efêmero chegou ao Gateway local e pelo hostname publicado. Essa
sondagem também aparece em **Mini Apps**. Uma política de acesso, uma falha
de origem ou um erro público podem impedir a confirmação HTTPS enquanto o
`cloudflared` continua conectado. As sondagens HTTPS são diagnósticas.

### Recuperação da origem em túneis cadastrados

Em **Túneis**, o Daemon consulta a origem HTTP(S) e o hostname público
separadamente. Uma recusa de conexão na origem aponta para o serviço que
deveria escutar na porta configurada. O conector pode continuar pronto mesmo
quando o acesso público retorna HTTP 502.

No cadastro de cada túnel, **Intervalo de revalidação (minutos)** define a
frequência de verificação de DNS, ingress, origem e HTTPS público. O padrão é
1,5 minuto (90 segundos), inclusive para cadastros existentes sem valor
explícito. Aceita de 0,5 a 1440 minutos, com até uma casa decimal. Alterar
somente o intervalo preserva a publicação e o conector em execução. Falhas
podem agendar uma tentativa mais cedo. A sondagem contínua de prontidão do
conector continua independente desse intervalo.

Para uma origem Windows já operada como serviço neste host, preencha
**Serviço Windows da origem** com o nome interno registrado no Windows.
O destino deve usar um IP de loopback literal. Depois de duas observações
separadas por pelo menos 10 segundos de recusa TCP, o Daemon pode solicitar
a partida do serviço parado com a própria conta. A próxima tentativa de
partida respeita um intervalo de 60 segundos. O Daemon verifica novamente a
origem e a resposta pública e informa permissões insuficientes, serviço
ausente, desabilitado ou ativo sem escuta.

O vínculo é opcional e pode ser removido no cadastro. Ausência de vínculo,
timeout, erro HTTP ou falha de certificado geram diagnóstico. A ação de
recuperação se limita à partida de um serviço parado, sem mudar DNS,
ingress ou o processo do conector.

### Diagnóstico dos túneis externos

Em **Configurações > Cloudflare > Túneis e rotas**, use **Detalhes** em um túnel do
inventário sem vínculo no Onmyōji. A consulta e a verificação de exclusão mostram
o ID e o estado do túnel, as réplicas com conexões registradas, seus IPs de
saída, versões, plataformas, horários e locais da borda. Um IP de saída pode
ser compartilhado por vários servidores. Use o ID da réplica para localizar
o processo correto.

O diagnóstico consulta o ingress remoto, CNAMEs que apontam para o ID do
túnel, a raiz HTTPS dos primeiros nomes com proxy e as rotas privadas.
Resultados parciais ou indisponíveis indicam os limites da consulta,
inclusive as permissões da credencial. Em **Detalhes**, uma falha na consulta
das réplicas mantém visíveis os demais resultados. A exclusão exige a confirmação
das conexões. A resposta da raiz HTTPS não mede o uso de outras rotas. Migre as
publicações que ainda usa antes de parar a réplica. A consulta é somente leitura.

## Migração da configuração antiga

> [!IMPORTANT]
> A migração é explícita e exige uma janela de manutenção. Atualize o código e
> reinicie o Daemon para registrar os novos serviços antes de executá-la.

Use **Publicação externa > 8. Migrar configuração legada**, ou
`publication-migrate inspect|apply|rollback`. Aplicação e rollback exigem
`--confirm`. A configuração original de Mini Apps permanece intacta.

O pré-flight exige Tunnel legado provisionado, configuração de destino compatível,
ingress exclusivo do hostname, DNS compatível e executável cloudflared validado
por `--version` antes de parar o proprietário antigo. Não cria outro Tunnel nem
substitui configurações divergentes. Conta, zona, Tunnel ID, nome, hostname,
referências KeePass e executável são preservados.

Após encerrar o proprietário antigo e confirmar a saída do seu conector, a
migração prepara Mini Apps, Callbacks e Gateway, espera as reservas `a` e `oauth` e testa
HTTPS/encaminhamento local. Só então troca o ingress e inicia o novo proprietário.
A conclusão exige o conector ativo, ingress confirmado, DNS compatível e conexão estabelecida. A troca do ingress só é aplicada se a configuração remota ainda corresponder ao snapshot validado no diagnóstico.
Nenhum hostname ou callback cadastrado no provedor é alterado.

Falhas deixam um manifesto com o estágio e o estado anterior. Não há repetição
automática sobre uma transição incompleta. O rollback recusa alterações remotas
feitas fora desta migração; ele para os serviços novos, restaura o ingress salvo
e remove somente um DNS criado pela própria migração,
após verificar sua identidade e conteúdo. Uma configuração legada alterada após
a migração precisa ser restaurada antes do rollback. Se uma criação DNS não
retornou seu ID, a propriedade precisa ser verificada pelo operador antes da
remoção; o rollback não adota um registro desconhecido. Uma nova aplicação
explícita após rollback arquiva o manifesto anterior em `migration-history/`.

> [!WARNING]
> O rollback da infraestrutura não reintroduz o controlador removido do código.
> Reinstale a versão anterior e reinicie o Daemon para reativar o proprietário
> legado. O resultado informa `rollback_requires_previous_version` explicitamente.

## Validação local

Execute da raiz `python -B -m pytest -c pytest.ini`. Os testes cobrem conflitos,
propriedade, retomada, compatibilidade HTTP/OAuth, instalação verificada,
recuperação e migração/rollback sem chamar Cloudflare real. Uma verificação
externa real continua dependendo da configuração autorizada da instância;
não faz parte da execução automática dos testes.

Os contratos exercitados e as pendências preexistentes estão registrados em
[Validação da publicação externa](validacao-publicacao-externa.md).

## Pontos de desacoplamento da publicação legada do Gateway

O plano por fases detalha os contratos de host, transporte e consumidor, a
importação local da primeira fase e o corte do Gateway e do Tunnel legados.
[Plano de migração dos endereços da aplicação](plans/enderecos-da-aplicacao.md)

| Ponto | Acoplamento atual | Separação a fazer |
| --- | --- | --- |
| Identidade pública do Gateway | O Supervisor obtém o endereço de `cloudflare-tunnel.status`, injeta-o no Gateway e ativa o conector com a URL e a CA do listener local. A prontidão pública depende do estado desse conector. | Configurar a origem externa do Gateway e verificar a rota por HTTPS. Tratar o estado do conector como diagnóstico do transporte. |
| Links e políticas de Mini Apps | O runtime e o catálogo recebem `public_origin` do snapshot do Gateway. Ele compõe links `/a/…`, participa da seleção de origem e influencia a disponibilidade exibida. | Consumir um host HTTPS configurado e a rota correspondente, aceitando publicação direta ou via túnel. Preservar os links existentes durante a transição. |
| OAuth em endereços antigos | A origem da Web UI vem da configuração de hosts. Callbacks ainda permite a origem antiga do Gateway para perfis cuja URI cadastrada usa o listener `oauth`. | Inventariar as URIs existentes e manter o endereço antigo acessível durante a migração dos perfis. Conferir a correspondência com os endereços registrados nos provedores. |
| Cadastro e inventário Cloudflare | `tunnel.toml` do Gateway e o catálogo têm identidades, credenciais e regras de propriedade próprias. `gateway_only`, `catalog_zone_alias` e as verificações de reserva protegem o tunnel ID, o DNS e as referências do KeePass. O inventário carrega o status legado junto com o catálogo. | Adotar o túnel e suas regras no catálogo com preservação do ID, ingress, DNS e credenciais. Depois da transferência, retirar a projeção e as reservas legadas. |
| Executável e ciclo de vida | `cloudflare-tunnel` e `cloudflare-management` compartilham a seleção de `cloudflared`, mas iniciam e recuperam conectores por fluxos distintos. | Gerenciar o executável pela configuração do transporte e reconciliar conectores cadastrados pelo mesmo serviço. |
| Setup, testes de publicação e recuperação | O setup e as operações de diagnóstico, inspeção, migração e rollback ainda tratam Gateway e Tunnel como o par de publicação. A prova externa do Gateway também exige um túnel conectado. | Separar ações do catálogo e provas do endereço HTTPS consumido. Migrar as proteções de propriedade e a recuperação antes de desativar os fluxos legados. |
