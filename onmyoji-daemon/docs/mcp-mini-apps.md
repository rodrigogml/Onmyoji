# MiniApps no MCP interno

O módulo `mini_apps` administra publicações do Gateway Mini Apps e sua infraestrutura local. O MCP usa o RPC autenticado do daemon para validar e copiar arquivos locais entre o workspace e a instalação.

## Configuração

Use **Daemon > MiniApps** para preparar aplicações e HTTPS local. O catálogo, o TLS e a configuração de imagens aprovadas ficam em `shikigami-miniapps/.state/`. Cadastre o endereço em **Hosts da aplicação** e use `public-hosts set-default` para escolhê-lo como padrão de Mini Apps. Use **Túneis** para administrar conexões da Cloudflare. [Padrão de armazenamento](../../docs/miniapp.md) · [Publicação externa](publicacao-externa.md)

O módulo não tem perfis MCP independentes. Suas ferramentas administrativas são publicadas pelo servidor MCP; executar as operações depende da disponibilidade do daemon e da configuração do serviço. `mini_apps.status` e `mini_apps.diagnose` ajudam a verificar essa preparação.

## Ferramentas e dados

| Grupo | Ferramentas |
| --- | --- |
| Diagnóstico | `status`, `diagnose`, `list`, `inspect` e `events`. |
| Publicações | `create`, `update`, `publish`, `unpublish`, `reload` e `delete`. |
| TLS local | `tls_status` e `tls_install_trust`. |
| Compatibilidade OAuth BTG | `oauth_callback_url`, `oauth_info`, `oauth_active`, `oauth_start`, `oauth_status`, `oauth_cancel` e `oauth_cancel_active`. |

Todos os nomes usam o prefixo `mini_apps.`. Operações que alteram estado exigem `confirm=true`.

> [!IMPORTANT]
> A administração antiga `mini_apps.tunnel_*` foi removida. Use as ferramentas
> `cloudflare_tunnel.*` e `gateway.*`; não há aliases de compatibilidade.

Uma publicação informa `root_path`, `entrypoint` e as políticas de autenticação e duração. A raiz deve ser um diretório dentro do workspace; o entrypoint deve ser um arquivo Python dessa raiz que exporte `create_app`. O gateway valida novamente essas referências ao publicar e atender a aplicação.

## Catálogo por instância

Pedidos em linguagem natural para criar, alterar ou publicar um MiniApp acionam
o roteiro `miniapps-operations`, entregue sob demanda por `workflows.read`.
O Shikigami recebe a rota na composição de instruções do Onmyōji, inclusive
quando a memória MCP está desabilitada.

Use `mini_apps.catalog_create` com `slug`, `title`, `root_path` e `confirm=true`. Para estáticos, a origem servida é `app/public/` por padrão e pode ser indicada com `source_path` relativo a `app/`. Para backends, informe `kind="backend"`, o alias de `image` aprovado e `command` em argv.

- `catalog_copy_source` com `slug`, um `target_path` absoluto e inexistente e `confirm=true` cria uma pasta com `miniapp.toml` e `app/` no workspace indicado por `diagnose`. A resposta fornece o `root_path` a editar e a `revision` que identifica a publicação copiada.
- `catalog_publish` com `slug` e `confirm=true` atualiza `app/` e `miniapp.toml`. Na republicação, envie `root_path` da cópia editada e a `revision` daquela cópia em `expected_revision`. `release_changed` indica que é preciso reaplicar as alterações em uma cópia atualizada. A publicação preserva `data/`, `tmp/` e `state/`.
- `catalog_check_backend` lista aliases aprovados e verifica a disponibilidade do Docker. Informe `image` para conferir a imagem local antes de editar ou publicar. A publicação valida novamente esses pré-requisitos. `catalog_inspect` mostra em `backend_status` o estado da última requisição da revisão ativa, quando houver.
- `catalog_list` e `catalog_inspect` retornam o caminho privado do portal e o estado da URL externa. `catalog_update` registra metadados para a próxima publicação. `catalog_unpublish` encerra os dois acessos.

Para abrir, envie ao usuário o caminho `/apps/<slug>`. Para disponibilizar uma URL externa de um app publicado, use `catalog_set_external` com `slug`, `enabled=true` e `confirm=true`. O endereço usa o túnel integrado da instância. Volte a `enabled=false` para revogar a exposição externa. [Catálogo e runtime de Mini Apps](plans/catalogo-mini-apps.md)

Após publicar, revise `app/` e `miniapp.toml` no painel Git da instância. Use **Commit** para guardar a alteração localmente ou **Commit e push** para enviá-la ao remoto quando solicitado. Para recuperar um commit anterior, edite uma pasta de trabalho a partir das fontes desejadas e publique com a revisão atual conferida. Verifique a compatibilidade do código com o banco ativo.

## Dados do app

O backend executa os scripts versionados em `app/` para criar ou migrar seu banco em `data/`. As duas ferramentas abaixo operam sobre arquivos de dados. [Exemplo de criação de SQLite](../../docs/miniapp.md#sqlite-em-um-backend)

- `catalog_copy_data` recebe `slug`, `target_path` e `confirm=true`. Informe uma pasta nova dentro do workspace. O serviço pausa o backend para copiar a árvore `data/` e devolve `data_revision`.
- `catalog_restore_data` recebe `slug`, `source_path`, `expected_revision` e `confirm=true`. Use `source_path` para indicar a cópia a restaurar e passe como `expected_revision` a `data_revision` obtida ao copiar o estado ativo. O serviço pausa o backend, confere essa revisão e guarda o conjunto anterior sob `shikigami-miniapps/<slug>/state/backups/` antes de substituir `data/`.

Uma revisão divergente exige obter outra cópia ou aplicar a alteração de dados pelo próprio aplicativo. Para os backends cuja publicação ainda está no formato anterior, a importação usa o volume legado após a pausa do contêiner. O app volta a iniciar quando recebe uma nova requisição.

## Revisão de arquivos

O grupo `file_review` oferece `create`, `status` e `cancel` para abrir e acompanhar
o modelo reutilizável de revisão de um original e de sua proposta `.proposed.md`.
Criação e cancelamento exigem `confirm=true`. A criação devolve `claim_url` com
o segredo existente de Mini Apps; a consulta de estado não retorna esse segredo
nem os conteúdos revisados. A aplicação do resultado pertence ao usuário na
interface, sem ferramenta de aprovação pelo agente. Consulte
[Revisão de arquivos por Mini App](file-review.md) para os argumentos e o ciclo
de aprovação.

## Publicações e callbacks

As publicações legadas por referência refletem alterações nos arquivos do workspace. Remover ou despublicar uma Mini App altera seu registro e disponibilidade, sem apagar seu código. URLs de claim e segredos de callback retornados na criação devem ser tratados como credenciais de acesso.

As ferramentas legadas `mini_apps.oauth_*` continuam encaminhando as operações
BTG ao serviço [Callbacks](../../docs/integrations/mcp-oauth.md). Os callbacks
configurados por uma Mini App seguem o contrato em [Gateway Mini Apps](mini-apps.md).
