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
| Registro de aplicações, sessões e eventos | `configs/daemon/services/mini-apps/` |
| Material TLS do listener de Mini Apps | `state/daemon/services/mini-apps/tls/` |
| Registro compartilhado de listeners | `configs/daemon/services/gateway/` |
| Material TLS do proxy público | `state/daemon/services/gateway/tls/` |
| Configuração do Cloudflare Tunnel | `configs/daemon/services/cloudflare-tunnel/tunnel.toml` |
| Executáveis gerenciados do Cloudflare Tunnel | `state/daemon/services/cloudflare-tunnel/bin/versions/` |
| Perfis de vault | `configs/mcp/credentials.toml` |

O Gateway rejeita uma raiz fora do workspace, inclusive caminhos que escapem
por link simbólico. O registro de aplicações fica sob `configs/`. Em cada
início, publicação, recarga e atendimento público, a raiz
registrada é conferida novamente contra o workspace vigente. Uma publicação que
deixe de ser válida é marcada com erro e não é servida.

A atualização para o layout de estado v7 move os certificados e chaves existentes
de Mini Apps e Callbacks com o daemon parado, preservando a confiança já configurada.
O atualizador exclui as pastas TLS operacionais da preservação de alterações locais,
inclusive enquanto o `.gitignore` da instância está guardado no stash. Após a migração,
reinicie o lançador HTTPS da Web UI para que ele passe a ler as CAs em `state/`.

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
e o índice operacional, em `configs/daemon/services/mini-apps/file-reviews/`.
Consulte [Revisão de arquivos por Mini App](file-review.md) para o fluxo,
contratos e ferramentas MCP.

## Publicação externa compartilhada

Mini Apps continua funcionando por HTTPS local quando o Gateway compartilhado
ou o Tunnel estão parados. Ele declara o prefixo `a` ao Supervisor,
que os associa ao processo conhecido e sincroniza o Gateway HTTP independente.
O proxy preserva o path completo: as aplicações mantêm `/a/{app_id}/...`.

O serviço não administra Cloudflare nem inicia `cloudflared`. Use **Daemon >
Publicação externa** para configurar a infraestrutura compartilhada. A
credencial do Tunnel é resolvida em memória pelo KeePass interno; sua configuração
guarda somente referências. Consulte [Publicação externa](publicacao-externa.md).

As respostas de publicação distinguem `local_url`, `public_url` configurada e
`public_available`. Uma origem pública configurada pode permanecer consultável
durante uma indisponibilidade. O diagnóstico separa prontidão local da pública.

## Callbacks

As rotas `public_callbacks` registradas por uma Mini App ficam sob
`/a/{app_id}/...`. Cada rota exige o método, o caminho e o cabeçalho
`X-Onmyoji-Callback-Secret` definidos na publicação.

O [serviço Callbacks](../../docs/integrations/mcp-oauth.md) atende ao OAuth
das integrações MCP. O [plano do catálogo](plans/catalogo-mini-apps.md)
descreve a evolução da biblioteca e dos pontos de entrada.
