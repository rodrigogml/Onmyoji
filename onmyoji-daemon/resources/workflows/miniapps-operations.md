# Autoria e publicação de MiniApps

Use o catálogo do Onmyōji quando o usuário pedir um MiniApp do Shikigami.

1. Consulte `mini_apps.diagnose` para verificar serviço, HTTPS local e workspace. Se o serviço estiver indisponível, informe a pendência concreta. Use `mini_apps.catalog_list` ou `mini_apps.catalog_inspect` para identificar um app existente e evitar duplicidade.
2. Trabalhe em um subdiretório do workspace. Para um app estático, coloque `index.html` e seus arquivos em `app/public/`. Use URLs relativas. Para um app existente, obtenha uma pasta nova de trabalho com `mini_apps.catalog_copy_source`. Faça as alterações nessa cópia.
3. Para rotas no servidor ou dados persistentes, use um backend com uma imagem já aprovada pelo operador. O comando inicia o servidor HTTP em `127.0.0.1:8080` dentro do contêiner. O código fica em `/app`, os dados em `ONMYOJI_APP_DATA` e os temporários em `TMPDIR`. Se a imagem ou o Docker não estiverem prontos, informe o requisito que bloqueia o backend.
4. Valide o app. Para um app novo, chame `mini_apps.catalog_create` com slug, título, caminho absoluto da pasta de trabalho e `confirm=true`. Inclua `kind="backend"`, alias de imagem e comando em argv quando se tratar de backend. Quando o usuário pedir a publicação, chame `mini_apps.catalog_publish` com o slug, a pasta de trabalho quando necessário e `confirm=true`. Use `mini_apps.catalog_inspect` para confirmar a publicação e devolver o caminho privado `/apps/<slug>` no menu Mini Apps.

A publicação do catálogo é privada por padrão. Use `mini_apps.catalog_set_external` para habilitar acesso externo somente quando solicitado. A publicação leva código e manifesto. Dados ativos só entram no workspace por uma operação de cópia autorizada, e a restauração usa a revisão devolvida pela cópia. Veja [MiniApps no MCP interno](../../docs/mcp-mini-apps.md).
