# Gateway Mini Apps

O serviço atende o [catálogo de Mini Apps](plans/catalogo-mini-apps.md) e o fluxo
legado por referência, usado também pela revisão de arquivos. O catálogo oferece
versões estáticas ou backends isolados, com abertura privada na Web UI. O fluxo
por referência recebe `root_path`, `entrypoint` e políticas de publicação.

## Publicações por referência

## Separação de responsabilidades

| Conteúdo | Localização |
| --- | --- |
| Código e assets publicados | Um subdiretório do workspace configurado do Shikigami (`codex.project_directory`) |
| Registro, catálogo, configuração local e TLS do listener de Mini Apps | `shikigami-miniapps/.state/` |
| Registro compartilhado de listeners | `configs/daemon/services/gateway/` |
| Material TLS do proxy público | `state/daemon/services/gateway/tls/` |
| Executáveis gerenciados do Cloudflare Tunnel | `state/daemon/services/cloudflare-tunnel/bin/versions/` |
| Perfis de vault | `configs/mcp/credentials.toml` |

O Gateway rejeita uma raiz fora do workspace, inclusive caminhos que escapem
por link simbólico. Em cada
início, publicação, recarga e atendimento público, a raiz
registrada é conferida novamente contra o workspace vigente. Uma publicação que
deixe de ser válida é marcada com erro e não é servida.

O layout v8 consolida o estado operacional do gateway de Mini Apps na árvore
`shikigami-miniapps/`. A migração move o material TLS com o daemon parado e
preserva a CA existente. Reinicie o lançador HTTPS da Web UI após a migração para
carregar o novo caminho. [Padrão de armazenamento](../../docs/miniapp.md)

Alterações no diretório publicado são consumidas diretamente pelo Gateway; não
há sincronização de arquivos. Para mover uma Mini App, atualize sua publicação
com a nova raiz e entrypoint válidos dentro do workspace.

## Modelo de revisão de arquivos

O modelo reutilizável `file_review` abre uma revisão de um original e de sua
proposta `.proposed.md`, com comparação por blocos, rascunho editável e aplicação
confirmada pelo usuário. Ele mantém o modelo de claim e sessões de Mini Apps.
Os cookies de sessão são isolados por publicação, permitindo abrir várias
revisões no mesmo navegador; sessões com o cookie legado continuam aceitas.
Snapshots e rascunho ficam no workspace,
e o índice operacional, em `shikigami-miniapps/.state/file-reviews/`.
Consulte [Revisão de arquivos por Mini App](file-review.md) para o fluxo,
contratos e ferramentas MCP.

## Hosts dedicados e compatibilidade local

O catálogo sempre oferece `/apps/<slug>` nos hosts autenticados da Web UI.
Um host dedicado entrega a Mini App na raiz usando a mesma escuta HTTPS da
Web UI. Configure o endereço direto em **Hosts da aplicação** ou selecione a
Mini App publicada como destino em **Configurações → Cloudflare → Túneis**. A autenticação
do host dedicado pertence à Mini App. [Publicação externa](publicacao-externa.md)

O Gateway HTTP desativa a publicação compartilhada sob `/a/`. Revisões de
arquivos, sessões e callbacks legados por referência continuam na escuta HTTPS
local de Mini Apps. Links remotos antigos e a comprovação de alcance sob `/a/`
dependem da migração dos consumidores para endereços dedicados.

## Callbacks

As rotas `public_callbacks` registradas por uma Mini App ficam sob
`/a/{app_id}/...`. Cada rota exige o método, o caminho e o cabeçalho
`X-Onmyoji-Callback-Secret` definidos na publicação.

O [serviço Callbacks](../../docs/integrations/mcp-oauth.md) atende ao OAuth
das integrações MCP. O [plano do catálogo](plans/catalogo-mini-apps.md)
descreve a evolução da biblioteca e dos pontos de entrada.
