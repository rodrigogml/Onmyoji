# Publicação externa

**Configurações → Cloudflare → Túneis** administra o cadastro, os conectores e as rotas Cloudflare.
Os destinos **Interface web** e **Mini App** usam a escuta HTTPS anunciada pela
Web UI. Um túnel de redirecionamento usa a origem registrada em seu cadastro.
A aba **Consultas** reúne o inventário da conta e as consultas de DNS. O inventário abre o
cadastro correspondente em Túneis.

**Configurações → Geral → Hosts da aplicação** apresenta os painéis **Hosts da Web UI**,
**OAuth e Callbacks** e **Hosts das Mini Apps**. Cada túnel aparece automaticamente no painel do seu
destino, com acesso ao cadastro pelo ícone de túnel. Use **Vincular host** ou
**Vincular host ao Mini App** para um endereço HTTPS servido por outro proxy ou
pela rede local. O vínculo de Mini App exige uma versão publicada e identifica
qual aplicação atende àquele endereço.

O hostname é exclusivo de um destino. No host da Web UI, o caminho
`/apps/<slug>` exige a sessão do Shikigami. No host dedicado, `/` e os demais
caminhos são entregues apenas à Mini App vinculada, com autenticação definida
por ela. O proxy valida o hostname recebido e mantém as credenciais da Web UI
fora do encaminhamento. A exclusão do host direto ou a desativação do túnel
revoga esse acesso dedicado.

O Gateway HTTP continua registrando os listeners dos serviços que publicam
por prefixo, como Callbacks em `/oauth/`. O Supervisor retira a reserva antiga
de Mini Apps em `/a/`. O runtime de Mini Apps conserva o caminho `/a/` na sua
escuta local para revisões de arquivos e publicações legadas por referência.

## Configuração e operação

1. No portal, cadastre a conta e a zona em **Cloudflare** e confirme o
   executável cloudflared.
2. Em **Túneis**, cadastre o hostname, selecione o destino e ative o túnel.
3. Confira a rota em **Hosts da aplicação**. Cadastre ali um host apenas para
   endereços HTTPS servidos por outro meio.
4. Para OAuth remoto, teste e salve o endereço no painel **OAuth e Callbacks**.
   Confira o serviço ativo e copie a URL do MCP para o provedor.
   [Validação de Callbacks e compatibilidade](../../docs/integrations/mcp-oauth.md#endereços-e-requisitos)

O catálogo persiste em `configs/daemon/services/cloudflare-management/catalog.json`.
A seleção do executável fica em `configs/daemon/services/cloudflare-management/cloudflared.toml`.
Instalações anteriores ainda podem fornecer a seleção anterior do binário até
a primeira gravação nesse arquivo.

## Adotar um túnel existente

Em **Túneis**, abra o formulário de cadastro e informe o **Tunnel ID existente**
junto com a zona, o hostname e o destino já publicados. A adoção confirma na
Cloudflare o Tunnel ID, a zona, o CNAME e o ingress dedicado ao hostname. Ela
registra o túnel ativo no catálogo, preservando o Tunnel ID e o CNAME. Para um
túnel da Web UI, o destino publicado precisa corresponder à porta HTTPS de
loopback da interface em execução.

Para a Web UI e as Mini Apps, o Daemon escolhe um nome coberto pelo certificado
local e mantém o hostname público no cabeçalho `Host`. Uma origem de loopback
pode, por exemplo, usar `localhost` para TLS.

Faça a transferência com o conector antigo parado antes de colocar o
conector do catálogo em operação. Confirme na tela de túneis a conexão e
teste as URLs de cada serviço antes de arquivar a configuração anterior.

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

Os trechos cloudflared → Web UI e Web UI → Mini Apps validam TLS por CAs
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

### Recuperação da origem em túneis cadastrados

Em **Túneis**, o Daemon consulta a origem HTTP(S) e o hostname público
separadamente. Uma recusa de conexão na origem aponta para o serviço que
deveria escutar na porta configurada. O conector pode continuar pronto mesmo
quando o acesso público retorna HTTP 502.

O diagnóstico do túnel mostra o nome TLS escolhido para a Web UI e distingue
divergência de nome, certificado inválido e falha de negociação. A publicação
e a troca dos parâmetros de origem dependem de uma sondagem HTTPS bem-sucedida.
Em túneis ativos, a revalidação atualiza a regra de ingress confirmada quando
ela ainda usa os parâmetros anteriores. O diagnóstico também permite solicitar
essa atualização. Uma regra modificada externamente continua sujeita às
verificações de propriedade do túnel.

Na tabela de túneis, abra **Diagnóstico** para acompanhar a operação e ver a
orientação de cada etapa. **Onmyōji em andamento** indica trabalho ou uma
retentativa da instância. **Aguardando Cloudflare** indica que a API precisa
responder ou confirmar uma alteração. **Aguardando DNS** aparece quando o
CNAME foi confirmado recentemente, mas o hostname ainda não resolve na
sondagem pública. Consulte novamente por **Atualizar diagnóstico** no momento
indicado. O cache de um [registro com proxy](https://developers.cloudflare.com/dns/manage-dns-records/reference/ttl/)
costuma expirar em cinco minutos, e o prazo varia entre resolvedores.
**Ação necessária** indica onde intervir, como ativar o túnel, revisar a
origem ou corrigir uma permissão.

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

O vínculo é opcional e pode ser removido no cadastro. A recuperação por esse
vínculo se limita à partida de um serviço parado. Timeout, erro HTTP e falha
de certificado geram diagnóstico.

### Diagnóstico dos túneis externos

Em **Configurações → Cloudflare → Consultas**, use **Detalhes** em um túnel do inventário sem vínculo
no Onmyōji. A consulta e a verificação de exclusão mostram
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
