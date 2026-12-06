# Publicação externa

**Túneis** administra o cadastro, os conectores e as rotas Cloudflare. O tipo
**Interface web** usa a escuta HTTPS de loopback anunciada pela Web UI. Os
destinos de encaminhamento usam a origem registrada no próprio túnel.

**Configurações → Hosts da aplicação** lista os endereços HTTPS da Web UI em
**Endereços cadastrados**. Use **Cadastrar host** para informar um alias e
uma URL HTTPS que já abre o painel. Em **Vincular túnel**, escolha uma rota do
catálogo de **Túneis** com destino **Interface web**. O vínculo usa o próprio alias
do túnel e o endereço da rota. Cada alias e cada origem HTTPS canônica identificam
um único host no catálogo, mesmo entre cadastros de tipos diferentes.

**Editar host** troca o alias de um cadastro direto e preserva o endereço HTTPS,
as validações vigentes e as referências de serviço. Vínculos de túnel têm alias fixo.
**Excluir host** pede confirmação e remove o cadastro. O túnel continua gerenciado
em **Túneis**. Se o host estiver vinculado a algum serviço, altere o vínculo antes da
exclusão.

Mini Apps e Callbacks consultam o padrão do serviço no catálogo. Use
`public-hosts set-default` para definir essa escolha pela CLI. Callbacks mantém
também a origem aceita pela Web UI durante a transição de endereços.

**Daemon → Gateway HTTP** administra a porta HTTPS local e os listeners por
prefixo. A porta inicial é `127.0.0.1:39390`. O Supervisor sincroniza os
listeners declarados por Mini Apps e Callbacks. Na publicação pela Web UI, o
proxy da própria interface recebe os caminhos que ela suporta.

## Configuração e operação

1. No portal, cadastre a conta e a zona em **Cloudflare** e confirme o
   executável cloudflared.
2. Em **Túneis**, cadastre o hostname, selecione o destino e ative o túnel.
3. Em **Hosts da aplicação**, vincule a rota ou cadastre um endereço HTTPS
   servido por outro meio. Confira o acesso pelo endereço cadastrado.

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
