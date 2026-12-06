# Plano de migração dos endereços da aplicação

Cada funcionalidade que precisa de um endereço HTTPS do Onmyōji deve escolher um host cadastrado e validado para a rota que ela usa. Um host pode usar uma rota de túnel cadastrada ou um endereço direto. O formulário de túnel continua permitindo publicar a Web UI e obtém sua porta HTTPS pelo registro de escuta em loopback. A configuração do host pode ser reaproveitada por Callbacks, Mini Apps e futuros consumidores.

## Contratos propostos

| Responsabilidade | Dados sob sua gestão | Operação |
| --- | --- | --- |
| Túnel | Identidade na conta, rota e hostname de entrada, origem local ou remota, TLS da origem, DNS gerenciado, conector e política de recuperação. | A tela **Túneis** cadastra e opera o transporte. A opção Web UI resolve o destino no lançador da instância. |
| Host de acesso | Alias estável, origem HTTPS canônica e forma de acesso. A forma pode ser direta, por hostname ou IP, ou uma referência ao alias e à rota de um túnel. | O catálogo de hosts configura, valida e informa o estado do endereço. Para selecionar um túnel em uma configuração de funcionalidade, a interface reutiliza ou cria seu cadastro de host, com confirmação da escolha. |
| Vínculo de uma funcionalidade | Alias do host e serviço ou rota exigida. A funcionalidade mantém suas próprias regras, como o caminho exato da URI OAuth e a visibilidade de uma Mini App. | Um resolvedor compartilhado entrega a origem aprovada e o estado de validação da rota. A funcionalidade usa esse resultado para compor links e diagnosticar pendências. |

A origem canônica contém esquema, hostname ou IP e porta, quando diferente de 443. Para um túnel, o catálogo obtém a origem pela rota selecionada e a registra como endereço aprovado. Uma edição no hostname do túnel produz divergência no vínculo e exige revisão antes de trocar a URL de um consumidor. A origem de um host direto é informada uma vez. Uma nova forma de acesso futuramente pode ser integrada ao catálogo de hosts com o mesmo contrato de resolução.

Um host pode atender várias funcionalidades. A prova de alcance da página inicial da Web UI vale para essa rota. A disponibilidade de `/oauth` e de `/a` é confirmada separadamente. Uma mudança de porta ou de origem invalida a evidência anterior. Parar o conector altera o diagnóstico do transporte. A funcionalidade continua referenciando o host cadastrado e recebe a causa da indisponibilidade.

## Inventário da migração

| Ponto atual | O que precisa migrar |
| --- | --- |
| **Lançador e autenticação da Web UI.** `hosts.json` guarda as origens aceitas e a escolha OAuth. O lançador registra porta, identidade TLS e CA pública do listener. O proxy aplica a lista de hosts, encaminha OAuth e aceita conexões de loopback e redes privadas permitidas. | Usar os hosts vinculados à Web UI para a lista de autoridades HTTP aceitas. Preservar a escuta de loopback, o isolamento do PHP, sessão administrativa, CSRF e limites por rota. Viabilizar o acesso direto por uma borda HTTPS autorizada que alcance o listener, com verificação do nome ou IP no certificado. [Lançador](../../../webui/start.py) · [Origens atuais](../../src/onmyoji_daemon/web_panel_hosts.py) · [Registro de escuta](../../src/onmyoji_daemon/web_panel_origin.py) |
| **Túneis cadastrados.** `instance` resolve a origem da Web UI, e `forward` guarda a URL de destino. Os dois passam pela gestão de ingress, DNS, conector, testes e reparos. Há também registros mais antigos com rota e conector geridos separadamente. | Expor ao catálogo de hosts somente a identidade da rota e o estado do transporte. Manter criação, edição, ativação, reparo e exclusão no fluxo comum. A indisponibilidade da Web UI e a ausência de um vínculo de host têm diagnósticos distintos. [Formulário](../../../webui/src/tuneis-view.php) · [Reconciliação](../../src/onmyoji_daemon/cloudflare_tunnel/management/registered.py) |
| **Supervisor e Gateway HTTP.** O Supervisor deriva `public_origin` do Tunnel legado e o ativa com a URL e a CA do Gateway. A prontidão pública exige estado específico do conector. O Gateway usa `publication_scope` do túnel para decidir quais hosts e prefixos aceita. | Obter endereço, autoridades e rotas autorizadas dos vínculos de publicação. Conservar as reservas de listeners por serviço e geração do Supervisor. Preservar os prefixos e o encaminhamento do Host validado, inclusive com mais de uma autoridade legada durante o corte. [Supervisor](../../src/onmyoji_daemon/supervision/publication.py) · [Gateway](../../src/onmyoji_daemon/gateway/service.py) · [Proxy](../../src/onmyoji_daemon/gateway/component/proxy.py) |
| **Callbacks e perfis OAuth.** Callbacks combina a origem da Web UI e a do Gateway legado. O broker e os adaptadores exigem igualdade da URI com o perfil, a sessão e o provedor. | Definir um host sugerido para novas autorizações e manter as origens usadas por perfis existentes enquanto as rotas estiverem válidas. Inventariar BTG, E-mail remoto, Mercado Livre e Mercado Pago, inclusive sessões em curso. Conferir perfil, cadastro no provedor e necessidade de nova autorização antes de trocar uma URI. Preservar os fluxos OAuth locais. [Callbacks](../../src/onmyoji_daemon/callbacks/service.py) · [Broker](../../src/onmyoji_daemon/mcp/oauth_broker.py) · [Contratos de OAuth](../../../docs/integrations/mcp-oauth.md) |
| **Mini Apps e catálogo.** O runtime usa `public_origin` e `public_ready` do snapshot legado para links `/a/<id>/`. O catálogo usa o mesmo endereço para `/a/catalog/<slug>/` e valida o Host recebido. A Web UI valida novamente os links com um formato que omite IPv6. | Consumir um host validado para `/a`, centralizar a origem e a política de autoridades e preservar as URLs existentes durante a transição. Atualizar o contrato de links exibidos, incluindo IPv6 com colchetes. Preservar o acesso privado em `/apps`, o isolamento do conteúdo e a opção de exposição externa de cada app. [Runtime](../../src/onmyoji_daemon/miniapps.py) · [Catálogo](../../src/onmyoji_daemon/miniapp_catalog/service.py) · [Validação no portal](../../../webui/src/miniapps-catalog.php) |
| **Revisões de arquivos.** O runtime grava a origem pública permitida no arquivo de entrada de cada revisão, e a aplicação verifica o cabeçalho `Origin`. | Usar o mesmo host de publicação para novas revisões. Manter o host original das revisões abertas até o encerramento, ou encerrar e reemitir explicitamente quando a troca do endereço for necessária. Exercitar os controles de acesso e de origem no corte. [Criação da revisão](../../src/onmyoji_daemon/miniapps.py) · [Aplicação de revisão](../../src/onmyoji_daemon/file_review/app.py) |
| **Identidade e propriedade na Cloudflare.** O catálogo consulta `tunnel.toml` para reservar hostname, ID, nome, conta, zona e referências do KeePass. `import_gateway` registra a projeção reservada. `miniapps_bind` grava a configuração da publicação legada com base no catálogo. | Adotar as identidades e a propriedade confirmada no catálogo comum. Migrar as rotinas de inventário, reserva, reparo e exclusão. Eliminar a necessidade de reconfigurar conta, zona e DNS ao selecionar um host em Mini Apps. [Catálogo](../../src/onmyoji_daemon/cloudflare_tunnel/management/catalog.py) · [Inventário remoto](../../src/onmyoji_daemon/cloudflare_tunnel/management/service.py) · [Vínculo legado](../../src/onmyoji_daemon/cloudflare_tunnel/web_miniapps.py) |
| **Operação dos conectores e do executável.** O Tunnel legado tem processo, monitor e recuperação próprios. A gestão do catálogo usa a seleção de `cloudflared` compartilhada e mantém seus próprios conectores e diários. | Centralizar seleção, atualização e rollback do executável no transporte. Transferir o ciclo de vida e a propriedade dos conectores sem perder o estado desejado, a revisão do tráfego, os limites de reparo e a referência do Vault. [Serviço legado](../../src/onmyoji_daemon/cloudflare_tunnel/service.py) · [Conectores cadastrados](../../src/onmyoji_daemon/cloudflare_tunnel/management/connectors.py) |
| **Diagnóstico, setup, CLI e MCP.** O wizard, as operações de migração, e o teste de publicação do Gateway assumem o par Gateway e Tunnel. O portal e o MCP ainda expõem status ou operações baseados nos contratos atuais. | Fazer cada interface consultar a mesma configuração. Substituir a prontidão deduzida do túnel por prova HTTPS da rota e manter a gestão do conector como diagnóstico de transporte. Migrar os comandos e contratos RPC com compatibilidade até retirar o proprietário legado. [Setup](../../../setupOnmyoji.py) · [CLI](../../src/onmyoji_daemon/cli.py) · [MCP](../../src/onmyoji_daemon/mcp/publication/tools.py) · [Diagnóstico](../../src/onmyoji_daemon/publication_diagnostics.py) · [Migração](../../src/onmyoji_daemon/publication_migration.py) |

## Fase 1 Cadastro de hosts em paralelo

O catálogo e seu resolvedor ficam em `onmyoji-daemon/src/onmyoji_daemon/public_hosts/`. O catálogo usa `configs/public-hosts.json`, com versão de esquema, revisão de escrita, hosts e vínculos. O resolvedor reaproveita a normalização HTTPS da Web UI. Um adaptador de leitura do catálogo Cloudflare fornece alias, rota, origem derivada e revisão observada. A resolução retorna alias, origem canônica e motivo de pendência. Uma configuração válida é um endereço cadastrado, ainda sujeito à prova de alcance da fase 2.

O desenho abaixo mostra dois meios de chegar ao mesmo painel. A origem de `painel` vem da rota cadastrada no túnel. A de `painel-direto` é cadastrada pelo operador. O exemplo usa endereços fictícios.

```json
{
  "schema_version": 1,
  "revision": 1,
  "hosts": {
    "painel": {
      "origin": "https://painel.example.com",
      "access": {"type": "tunnel", "tunnel_alias": "painel-web", "route": "painel.example.com"}
    },
    "painel-direto": {
      "origin": "https://[2001:db8::10]:8443",
      "access": {"type": "direct"}
    }
  },
  "bindings": {
    "web-ui": {"hosts": ["painel", "painel-direto"]},
    "callbacks": {"preferred_host": "painel"},
    "mini-apps": {
      "preferred_host": "painel",
      "overrides": {"relatorio": "painel-direto"}
    }
  }
}
```

| Entrega da primeira fase | Alteração proposta |
| --- | --- |
| Cadastro local | Aceitar hostname, IPv4 e IPv6 HTTPS com porta opcional, ou alias e rota de um túnel. Validar referências e colisões. Guardar a origem aprovada e sinalizar vínculo ausente, desativado ou divergente. Para escrita, usar a política compartilhada de arquivos da instância, revisão esperada e gravação atômica. |
| Consulta e importação | Acrescentar à CLI do daemon `public-hosts list`, `inspect`, `save`, `preview-import` e `apply-import`. A aplicação da prévia é explícita e verifica as revisões da fonte e do destino. Os endereços de `hosts.json` e a escolha de `oauth_origin` viram candidatos a hosts e vínculos. Sugerir associação a um túnel só quando a rota corresponder univocamente. Havendo múltiplas origens sem preferência definida, preservar a pendência do OAuth. Listar o hostname do Gateway como dependência legada para as fases seguintes. |
| Compatibilidade | Executar o catálogo em paralelo. A aplicação da importação grava somente o catálogo novo. Durante esta fase, a Web UI, Callbacks e Mini Apps continuam com seus leitores atuais, e as permissões, endereços e recursos ativos seguem sua configuração vigente. |
| Testes | Cobrir endereços diretos válidos e inválidos, normalização e duplicatas, host direto sem configuração Cloudflare, túnel ainda sem rota ou com hostname alterado, importação repetida, conflito de revisão, mais de uma origem, configuração ausente e configuração inválida. Verificar que a importação usa somente arquivos locais e que os fluxos atuais dos consumidores passam com o novo catálogo presente. |

**Aceite da fase 1.** Um operador consegue cadastrar um host direto e um host que referencia um túnel existente, inspecionar a origem resolvida dos dois e comparar a prévia com os endereços já usados. Rodar a importação novamente preserva os mesmos aliases e vínculos. Para reverter, restaurar somente a revisão anterior do catálogo novo.

### Operação pela CLI

Na raiz da instância, use o Python do daemon e o módulo `onmyoji_daemon.cli`. O exemplo parte de um catálogo vazio. Em uma instância existente, obtenha a revisão corrente em `list` antes de escrever.

```powershell
$env:PYTHONPATH = (Resolve-Path 'onmyoji-daemon/src').Path
python -B -m onmyoji_daemon.cli --onmyoji-root . public-hosts list
python -B -m onmyoji_daemon.cli --onmyoji-root . public-hosts tunnel-routes
python -B -m onmyoji_daemon.cli --onmyoji-root . public-hosts save painel --tunnel painel-web --revision 0
python -B -m onmyoji_daemon.cli --onmyoji-root . public-hosts save direto --origin https://direto.example.com --revision 1
python -B -m onmyoji_daemon.cli --onmyoji-root . public-hosts set-default mini-apps --host painel --revision 2
python -B -m onmyoji_daemon.cli --onmyoji-root . public-hosts set-override mini-apps relatorio --host direto --revision 3
python -B -m onmyoji_daemon.cli --onmyoji-root . public-hosts resolve mini-apps --item relatorio
```

Use `--route <hostname>` ao vincular um túnel com várias rotas. Os tipos de serviço são `web-ui`, `mini-apps`, `callbacks` para OAuth remoto e `webhooks`. Use `--clear` com `set-default` ou `set-override` para retirar a escolha. A inspeção informa pendências como túnel desativado ou rota divergente. O campo `reachability` fica em `unverified` nesta fase. As escolhas ficam preparadas no catálogo e entram em uso nas fases de migração dos serviços.

Para importar, execute `public-hosts preview-import`, confira os candidatos e aplique o identificador retornado com `public-hosts apply-import --preview-id <identificador> --confirm`. A prévia preserva aliases já cadastrados e qualquer preferência de OAuth já definida no novo catálogo. Uma mudança nos dados observados exige nova prévia.

## Fase 2 Validação de endereços e rotas

**Configurações → Hosts da aplicação** cadastra origens diretas, vincula rotas de túnel, salva padrões por serviço e apresenta a prévia de importação da Web UI. As preferências ficam preparadas para a migração dos consumidores.

- **Testar do servidor** verifica DNS, conexão, TLS e a chegada ao listener selecionado. O resultado distingue endereço local e endereço público observado pelo servidor. A verificação usa o certificado válido para a autoridade cadastrada, inclusive para IP, e encerra a tentativa em caso de redirecionamento.
- **Gerar link externo** abre uma tentativa de dois minutos. Abra o link em um navegador fora da rede do servidor e confirme a observação na mesma tela. A confirmação exige que o listener da rota tenha recebido o desafio. O uso de uma rede externa é informado pelo operador.
- **Rotas disponíveis para prova** incluem Web UI, Mini Apps sob `/a/` e OAuth sob `/oauth/`. Cada prova verifica o encaminhamento até o listener correspondente. As políticas de acesso dos endpoints de cada integração continuam sob responsabilidade desse serviço. A validação de webhooks fica disponível quando o listener de webhooks for implementado.
- **Validade da observação** é de 24 horas. O daemon guarda em `state/public-hosts/` a rota, a definição verificada e o ponto de observação. Um teste pelo servidor e uma confirmação por navegador têm registros independentes. A mudança da definição ou da revisão observada do túnel invalida a evidência anterior.

O mesmo serviço de validação atende endereços diretos e por túnel. O estado do conector e os testes de ingress ficam em **Túneis**. [Validador](../../src/onmyoji_daemon/public_hosts/validation.py) · [Prova efêmera](../../src/onmyoji_daemon/public_hosts/proof.py)

O listener precisa aceitar a autoridade cadastrada para responder à prova. Durante a transição, usar endereços já aceitos ou uma borda de homologação. Após o corte, a autorização de entrada vem do vínculo, e a divulgação de links exige evidência de alcance para a rota correspondente.

**Aceite da fase 2.** Um endereço direto alcançável e um endereço por túnel validam a mesma classe de rota. Certificado incompatível, endereço que entrega outro serviço, rota OAuth bloqueada e alcance apenas local aparecem como situações distintas.

## Fase 3 Web UI e Callbacks pelo catálogo

1. Fazer o lançador ler a lista de autoridades da Web UI pelos vínculos ativos e usar os mesmos controles de autenticação e sessão para os hosts anteriores. Comparar os dois leitores antes de ativar o catálogo como fonte efetiva. Manter a escuta HTTPS de origem usada pelos túneis da Web UI.
2. Entregar a Callbacks o host padrão para novas autorizações e os hosts válidos para as URIs já registradas. Continuar verificando a URI completa e o estado do broker. Trocar a URI de um perfil após conferir a rota, a política da borda e a configuração do provedor. Preservar o endereço anterior enquanto houver uso ou sessões ativas.
3. Retirar o uso de `oauth_origin` de `hosts.json` depois da comparação e do corte. Conservar a leitura legada para rollback durante a transição.

**Aceite da fase 3.** A Web UI abre pelo túnel configurado e pelo endereço direto validado, com login e CSRF. Um retorno OAuth funciona por cada forma de acesso quando a URI está cadastrada, e perfis antigos continuam autorizando durante o corte.

## Fase 4 Gateway, Mini Apps e revisões

1. Fazer o Supervisor sincronizar a autorização e os listeners locais como hoje, e entregar aos consumidores o host validado para suas rotas. Derivar os hosts e prefixos autorizados do Gateway dos vínculos e das reservas de listeners. O TLS do listener local e a prontidão da rota pública têm estados próprios.
2. Trocar a fonte de `public_origin` e `available` em Mini Apps pelo resolvedor. Atualizar apresentação dos links, validação de Host, políticas de origem, revisões de arquivo e APIs de status. Manter os hosts antigos vinculados durante a transição e preservar o acesso privado quando o endereço público estiver indisponível.
3. Validar com um host de homologação e, em seguida, migrar os vínculos em produção por consumidor. Preparar a reversão de cada vínculo para o host anterior já validado.

**Aceite da fase 4.** Mini Apps e revisões funcionam com o Gateway alcançado por um host direto, sem depender do estado de `cloudflare-tunnel`. A mesma rota funciona via túnel cadastrado. Conferir links antigos, novas revisões, revogação de publicação por app e isolamento do conteúdo privado.

## Fase 5 Transferência do túnel legado

1. Preparar uma prévia por instância. Registrar conta, zona, Tunnel ID, hostname, ingress completo, ID e propriedade do DNS, referências do KeePass, estado desejado do conector, binário e rollback. Registrar também os hosts dependentes e o resultado das sondagens antes do corte. Preservar snapshots e manifestos da migração anterior.
2. Preparar a adoção por identidade confirmada. O encaminhamento para o Gateway usa uma origem HTTPS interna identificada pelo serviço, com apenas sua porta de publicação e CA. A porta padrão do Gateway é bloqueada hoje no encaminhamento genérico. Adicionar um destino local autorizado de serviço ao catálogo, mantendo o bloqueio existente para URLs genéricas e portas administrativas. A escolha de destino usa o mesmo formulário de túnel.
3. Validar uma rota de homologação. Sob exclusão mútua, conferir a prévia e suspender as escritas da reconciliação legada antes de transferir a propriedade. Registrar o Tunnel ID e o DNS comprovado no diário do catálogo e iniciar a operação pelo novo proprietário. Adotar a configuração remota observada antes de aplicar alterações e suspender o corte quando houver divergência de propriedade.
4. Revalidar o túnel e cada rota do host. Se o corte falhar, restaurar o proprietário e os vínculos anteriores a partir do manifesto. Reverter mudanças remotas somente quando ainda corresponderem à revisão aplicada pela migração. Registrar cada passo para retomar após interrupção com um único proprietário de escrita por recurso.

**Aceite da fase 5.** O inventário comum opera o conector e o host continua respondendo pelos mesmos endereços. Os testes exercitam falha parcial, retomada, conflito de DNS ou ingress, restauração dos vínculos e rollback de binário ou conector.

## Fase 6 Retirada da compatibilidade legada

Atualizar as interfaces do setup, CLI, MCP e portal para administrar hosts, vínculos e túneis nos respectivos contratos. Conservar os códigos de erro e projeções legadas enquanto houver clientes ou instalações em transição. Retirar `miniapps_bind` e as reservas especiais e desativar no Supervisor o serviço legado `cloudflare-tunnel` quando a adoção estiver verificada e as dependências antigas tiverem destino definido. Arquivar a configuração e os manifestos conforme o contrato de rollback.

**Aceite da fase 6.** Uma instância sem Cloudflare entrega Web UI, Callbacks e Mini Apps com hosts diretos validados. Outra instância faz o mesmo por túneis do catálogo. A escolha de um host em qualquer funcionalidade preserva as configurações de DNS, ingress, credenciais e conector. Antes de remover um host em uso, o catálogo informa os vínculos que precisam ser alterados.
