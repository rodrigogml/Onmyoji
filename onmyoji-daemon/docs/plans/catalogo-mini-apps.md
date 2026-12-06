# Catálogo e publicação de Mini Apps

O agente publica minisites, painéis e ferramentas a partir de diretórios do workspace. A Web UI tem **Mini Apps** no menu principal, com o catálogo da instância para a conta autenticada. A configuração do serviço, do hostname e do túnel fica em **Serviços > Mini Apps**.

## Endereços e acesso

Cada app tem um identificador interno e um slug único por instância. A página em `/apps/<slug>` exige a sessão do portal e abre a versão ativa em um iframe. O catálogo mostra título, descrição, tipo, estado e disponibilidade externa.

Crie o registro como rascunho e publique uma versão para abrir pelo menu. A URL externa, `https://<host-da-publicação>/a/catalog/<slug>/`, é desabilitada por padrão. Ative-a por app pelo menu ou pelo MCP, com confirmação. O endereço usa a publicação integrada que a instância já administra pelo Gateway e pelo túnel. Quem alcança essa URL pode acessar todas as rotas que o app oferecer publicamente. Desabilitar o endereço preserva o acesso autenticado pelo menu.

O catálogo é próprio de cada Shikigami. A Web UI consulta os metadados necessários e autoriza cada abertura. O caminho privado tem o mesmo alcance de rede do painel. Quando o painel só está disponível na rede interna, a abertura também fica restrita a essa rede. Quando o painel estiver publicado em um hostname fixo ou túnel, a abertura funciona pelo mesmo hostname e exige a sessão autorizada. A URL externa independente é opcional e tem sua própria política de acesso.

## Pasta e publicação do app

Cada MiniApp instalado ocupa `shikigami-miniapps/<slug>/` no repositório do Shikigami.

| Caminho relativo à raiz do app | Responsabilidade |
| --- | --- |
| `miniapp.toml` | Definição versionável da aplicação. |
| `app/` | Única árvore ativa de código, assets e migrações. Para estáticos, `source_path` seleciona a saída servida, normalmente `public/`. |
| `data/` | Dados locais duráveis, como SQLite e uploads. |
| `tmp/` | Área local de trabalho descartável do backend. |
| `state/` | Cópias de segurança e recuperação administradas pelo gateway. |

O agente edita uma cópia no workspace. A publicação valida os arquivos em `shikigami-miniapps/.tmp/` e atualiza o manifesto e a pasta `app/`, preservando as áreas operacionais do app. O Git mantém o histórico de código. Para recuperar um commit anterior, materialize suas fontes no workspace e publique a cópia. Use a pasta instalada como destino gerenciado do MCP.

O catálogo compartilhado da instância fica em `shikigami-miniapps/.state/catalog.sqlite3`. MiniApps de um catálogo anterior preservam IDs, URLs e opções de acesso. O daemon reconhece a publicação anterior até que o app seja republicado na pasta canônica. Dados de um volume Docker legado são importados para `data/` no primeiro uso do backend ou na primeira operação de dados aplicável. O volume antigo é preservado durante a migração. [Padrão de armazenamento](../../../docs/miniapp.md)

## Servir o conteúdo

O modo estático serve HTML, CSS, JavaScript, imagens e outros assets da versão ativa. A publicação exige `index.html` e rejeita arquivos ocultos, elos e formatos fora da lista permitida. Use URLs relativas e o ponto de entrada `index.html` nos diretórios navegáveis.

> [!IMPORTANT]
> A Web UI abre a versão com uma credencial de 30 minutos vinculada à ativação do app. Republicar ou despublicar invalida os endereços de conteúdo anteriores. Use `/apps/<slug>` para reabrir a aplicação após expirar a sessão de acesso.

O iframe e o cabeçalho de resposta aplicam sandbox ao conteúdo servido. Scripts e formulários funcionam com origem opaca. O app usa URLs relativas à sua publicação e pode fazer requisições com `Origin: null` pelas rotas do seu backend. Cookies e autorização administrativa do portal ficam fora do encaminhamento. Para estado persistente, use dados do próprio backend. [Sandbox do navegador](https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Content-Security-Policy/sandbox)

## Aplicações com código de servidor

Use `kind: backend` quando o app tiver rotas HTTP, formulários, API ou dados persistentes. Instale e disponibilize ao daemon um Docker local com contêineres Linux. O operador prepara e aprova imagens locais em `shikigami-miniapps/.state/backend-images.toml`. Use o identificador imutável apontado por `docker image inspect --format '{{.Id}}' <imagem-local>`. Cada imagem inclui `python3` para a ponte HTTP e as dependências do app. Uma publicação vincula o identificador aprovado à versão. Se o Docker estiver em outro local, configure `docker_executable` com o caminho absoluto no início do arquivo, antes de `[images]`. Em Docker rootless, habilite a delegação de cgroups para aplicar os limites do runtime.

```toml
[images]
python = "sha256:<id-completo-da-imagem-local>"
```

O registro do app usa o alias `image: "python"` e o comando em argv, como `command: ["python3", "-B", "server.py"]`. O comando é iniciado em `/app` e deve escutar em `127.0.0.1:8080` dentro do contêiner. Sirva as páginas e rotas da aplicação sob a raiz interna e use links e formulários relativos. O proxy remove o prefixo público ao encaminhar a requisição e fornece o prefixo em `X-Forwarded-Prefix`.

O código é montado para leitura. O processo roda com limites de CPU, memória e processos e sem capacidades administrativas. A ponte chama somente o listener interno, sem publicar portas, com a rede do contêiner desabilitada. As pastas do app são montadas em `/data` e `/tmp`. Use `ONMYOJI_APP_DATA` para bancos e uploads persistentes e `TMPDIR` para temporários. Cabeçalhos de autenticação administrativa ficam no Onmyōji. [Isolamento de rede do Docker](https://docs.docker.com/engine/network/drivers/none/)

O backend administra seu SQLite dentro de `data/` e carrega as migrações do Git. O MCP faz uma cópia somente após interromper gravações do backend. A restauração compara o conteúdo atual com a revisão obtida na cópia e guarda o estado anterior em `<slug>/state/backups/` antes da troca. O próximo acesso ao app volta a iniciar o backend. [Operações de dados](../mcp-mini-apps.md#dados-do-app)

A interface aceita HTTP com respostas em buffer e limite de 8 MiB para o corpo. WebSocket e respostas contínuas ficam para uma evolução do runtime. O fluxo existente de revisão de arquivos segue o contrato de aplicação operacional confiável. [Revisão de arquivos](../file-review.md)

## Callbacks

Callbacks recebe OAuth das integrações no hostname da Web UI e preserva o caminho legado pelo Gateway integrado enquanto estiver disponível. Cada integração conserva o caminho e o contrato com seu provedor. Os Mini Apps atuais também podem declarar `public_callbacks` sob `/a/{id}/...`. A migração desses endpoints depende de inventário de uso e de compatibilidade com quem os chama. [OAuth remoto](../../../docs/integrations/mcp-oauth.md) · [Gateway Mini Apps](../mini-apps.md)

Uma etapa posterior pode registrar webhooks de integrações em `/callbacks/integracoes/<integracao>/<nome>`, callbacks criados sob demanda por agentes em `/callbacks/agentes/<agente>/<nome>` e callbacks vinculados a Mini Apps em `/callbacks/apps/<app>/<nome>`. A identidade e a permissão de escrita pertencem ao dono de cada rota. Integrações registram suas rotas pelo próprio código e agentes administram as suas pelo RPC autorizado. Cada cadastro define método, dono, estado, verificação de autenticidade e handler interno permitido. OAuth usa a sessão do broker. Webhooks podem exigir assinatura, limites, deduplicação e retentativas conforme o contrato. Renomear um app no catálogo preserva a URL do callback cadastrado no provedor.

## Entregas e aceite

| Entrega | Critério de aceite |
| --- | --- |
| Callbacks OAuth | Autorizar com Mini Apps parado, mantendo a URI já cadastrada. |
| Catálogo privado e publicação estática | Criar pelo MCP, abrir pelo menu após login e republicar fontes de uma revisão Git. |
| Publicação externa por app | Ativar o endereço pelo túnel e revogá-lo sem perder o acesso privado. |
| Backend | Atender HTTP em contêiner isolado, preservar data/ na publicação e restaurar dados somente sobre a revisão conferida. |
| Webhooks | Planejar o cadastro por dono quando houver um consumidor com contrato conhecido. |
