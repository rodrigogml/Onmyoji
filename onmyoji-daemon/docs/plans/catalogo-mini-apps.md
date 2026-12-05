# Catálogo e publicação de Mini Apps

O agente publica minisites, painéis e ferramentas a partir de diretórios do workspace. A Web UI tem **Mini Apps** no menu principal, com o catálogo da instância para a conta autenticada. A configuração do serviço, do hostname e do túnel fica em **Serviços > Mini Apps**.

## Endereços e acesso

Cada app tem um identificador interno e um slug único por instância. A página em `/apps/<slug>` exige a sessão do portal e abre a versão ativa em um iframe. O catálogo mostra título, descrição, tipo, estado e disponibilidade externa.

Crie o registro como rascunho e publique uma versão para abrir pelo menu. A URL externa, `https://<host-da-publicação>/a/catalog/<slug>/`, é desabilitada por padrão. Ative-a por app pelo menu ou pelo MCP, com confirmação. O endereço usa a publicação integrada que a instância já administra pelo Gateway e pelo túnel. Quem alcança essa URL pode acessar todas as rotas que o app oferecer publicamente. Desabilitar o endereço preserva o acesso autenticado pelo menu.

O catálogo é próprio de cada Shikigami. A Web UI consulta os metadados necessários e autoriza cada abertura. O caminho privado tem o mesmo alcance de rede do painel. Quando o painel só está disponível na rede interna, a abertura também fica restrita a essa rede. Quando o painel estiver publicado em um hostname fixo ou túnel, a abertura funciona pelo mesmo hostname e exige a sessão autorizada. A URL externa independente é opcional e tem sua própria política de acesso.

## Fonte e versão publicada

| Elemento | Responsabilidade |
| --- | --- |
| Diretório de origem | O agente edita as fontes em um subdiretório do workspace configurado. |
| Diretório publicável | O agente indica a saída estática, como `public/` ou `dist/`. O serviço valida os arquivos publicáveis e os limites da publicação. |
| Versão ativa | O serviço copia a origem validada para `.onmyoji/mini-apps/releases/` no workspace e troca a versão inteira. A interface permite voltar à versão anterior. |
| Registro operacional | O serviço guarda metadados, estado, versões e opção externa em `configs/daemon/services/mini-apps/catalog.sqlite3`. |

A edição da origem passa a valer quando uma nova versão é ativada. Uma falha de validação ou cópia deixa a versão ativa disponível. O rollback troca a versão do código. Dados persistentes gravados pelo backend têm seu próprio ciclo de vida. Registros e snapshots históricos ficam disponíveis no disco para inspeção. A remoção automática dessas cópias depende de uma política de retenção.

## Servir o conteúdo

O modo estático serve HTML, CSS, JavaScript, imagens e outros assets da versão ativa. A publicação exige `index.html` e rejeita arquivos ocultos, elos e formatos fora da lista permitida. Use URLs relativas e o ponto de entrada `index.html` nos diretórios navegáveis.

> [!IMPORTANT]
> A Web UI abre a versão com uma credencial de 30 minutos vinculada à ativação do app. Uma nova publicação, rollback ou despublicação invalida os endereços de conteúdo anteriores. Use `/apps/<slug>` para reabrir a aplicação após expirar a sessão de acesso.

O iframe e o cabeçalho de resposta aplicam sandbox ao conteúdo servido. Scripts e formulários funcionam com origem opaca. O app usa URLs relativas à sua publicação e pode fazer requisições com `Origin: null` pelas rotas do seu backend. Cookies e autorização administrativa do portal ficam fora do encaminhamento. Para estado persistente, use dados do próprio backend. [Sandbox do navegador](https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Content-Security-Policy/sandbox)

## Aplicações com código de servidor

Use `kind: backend` quando o app tiver rotas HTTP, formulários, API ou dados persistentes. Instale e disponibilize ao daemon um Docker local com contêineres Linux. O operador prepara e aprova imagens locais em `configs/daemon/services/mini-apps/backend-images.toml`. Use o identificador imutável apontado por `docker image inspect --format '{{.Id}}' <imagem-local>`. Cada imagem inclui `python3` para a ponte HTTP e as dependências do app. Uma publicação vincula o identificador aprovado à versão. Se o Docker estiver em outro local, configure `docker_executable` com o caminho absoluto no início do arquivo, antes de `[images]`. Em Docker rootless, habilite a delegação de cgroups para aplicar os limites do runtime.

```toml
[images]
python = "sha256:<id-completo-da-imagem-local>"
```

O registro do app usa o alias `image: "python"` e o comando em argv, como `command: ["python3", "-B", "server.py"]`. O comando é iniciado em `/app` e deve escutar em `127.0.0.1:8080` dentro do contêiner. Sirva as páginas e rotas da aplicação sob a raiz interna e use links e formulários relativos. O proxy remove o prefixo público ao encaminhar a requisição e fornece o prefixo em `X-Forwarded-Prefix`.

O código é montado para leitura. O processo roda sem privilégios, com limites de CPU, memória e processos. A ponte chama somente o listener interno, sem publicar portas, com a rede do contêiner desabilitada. O volume em `/data` pertence ao app e permanece após publicar, fazer rollback ou despublicar. Use-o para arquivos e bancos como SQLite. Cabeçalhos de autenticação administrativa ficam no Onmyōji. [Isolamento de rede do Docker](https://docs.docker.com/engine/network/drivers/none/)

A interface aceita HTTP com respostas em buffer e limite de 8 MiB para o corpo. WebSocket e respostas contínuas ficam para uma evolução do runtime. O fluxo existente de revisão de arquivos segue o contrato de aplicação operacional confiável. [Revisão de arquivos](../file-review.md)

## Callbacks

Callbacks recebe OAuth das integrações no hostname da Web UI e preserva o caminho legado pelo Gateway integrado enquanto estiver disponível. Cada integração conserva o caminho e o contrato com seu provedor. Os Mini Apps atuais também podem declarar `public_callbacks` sob `/a/{id}/...`. A migração desses endpoints depende de inventário de uso e de compatibilidade com quem os chama. [OAuth remoto](../../../docs/integrations/mcp-oauth.md) · [Gateway Mini Apps](../mini-apps.md)

Uma etapa posterior pode registrar webhooks de integrações em `/callbacks/integracoes/<integracao>/<nome>`, callbacks criados sob demanda por agentes em `/callbacks/agentes/<agente>/<nome>` e callbacks vinculados a Mini Apps em `/callbacks/apps/<app>/<nome>`. A identidade e a permissão de escrita pertencem ao dono de cada rota. Integrações registram suas rotas pelo próprio código e agentes administram as suas pelo RPC autorizado. Cada cadastro define método, dono, estado, verificação de autenticidade e handler interno permitido. OAuth usa a sessão do broker. Webhooks podem exigir assinatura, limites, deduplicação e retentativas conforme o contrato. Renomear um app no catálogo preserva a URL do callback cadastrado no provedor.

## Entregas e aceite

| Entrega | Critério de aceite |
| --- | --- |
| Callbacks OAuth | Autorizar com Mini Apps parado, mantendo a URI já cadastrada. |
| Catálogo privado e publicação estática | Criar pelo MCP, abrir pelo menu após login e trocar ou restaurar uma versão. |
| Publicação externa por app | Ativar o endereço pelo túnel e revogá-lo sem perder o acesso privado. |
| Backend | Atender HTTP em contêiner isolado e preservar o volume em uma troca de versão. |
| Webhooks | Planejar o cadastro por dono quando houver um consumidor com contrato conhecido. |
