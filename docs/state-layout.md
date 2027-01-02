# Armazenamento da instância

Escolha o destino pelo ciclo de vida do arquivo. A exclusão pelo Git protege a publicação, mas o código que grava e o que lê precisam usar o mesmo caminho.

| Local | Conteúdo |
| --- | --- |
| `configs/` | Preferências, perfis, credenciais privadas e insumos escolhidos pelo operador. Exemplos incluem TOMLs de MCP, cofre KeePass, `known_hosts` aprovado e agendamentos escritos pelo operador. |
| `state/` | Bancos e arquivos associados do SQLite, registros de execução, pareamentos, índices, locks operacionais, arquivos gerados pelo sistema e dependências instaladas que sobrevivem a reinícios. |
| `tmp/` | Staging, downloads de instalação, diagnósticos descartáveis, caches de desenvolvimento e todos os artefatos de testes criados dentro do checkout. |
| `venv/` | Ambiente Python central criado pelo setup, quando a instância usa ambiente virtual. |
| Workspace configurado | Arquivos de trabalho, anexos e saídas do Shikigami. |

O Codex usa `state/sessions/codex/` para o seu armazenamento nativo. Cada MiniApp segue o layout próprio de dados e estado. [Armazenamento de MiniApps](miniapp.md)

## Layout v9

O atualizador migra a instalação com o daemon parado. Ele verifica os destinos antes de mover, mantém juntos os componentes conhecidos do SQLite e preserva as duas origens se houver conflito. Uma instalação que encontrar estado legado pede a migração antes de abrir um segundo banco ou runtime. A atualização pode ser repetida quando o conflito for resolvido.

Se o PHP legado estiver em execução no Windows e bloquear a mudança da pasta, encerre o painel que usa esse executável. Reabra o painel com um PHP compatível fora da pasta antiga e conclua a atualização em **Atualização do sistema**.

| Recurso | Caminho |
| --- | --- |
| Navegador e dependências instaladas | `state/mcp/browser-runtime/` |
| PHP instalado pela Web UI no Windows | `state/web-runtime/php/` |
| Ferramentas, dependências Gradle e modelo de voz persistentes do Android | `state/android/toolchain/`, `state/android/gradle-home/` e `state/android/models/` |
| Compilação, candidata, publicação ativa e versões do Shikigami | `state/android/`, com arquivos imutáveis de cada versão em `releases/<versionCode>/` |
| Preferências e identidade privada de assinatura da instância | `configs/android-instance/settings.json` e `configs/android-instance/identity.json` |
| CSS e imagens públicas da Skin, gerados por conteúdo | `state/web-ui/public-skin/` |
| Bancos de memória, tabelas e BTG | `state/mcp/memory/`, `state/mcp/data-tables/` e `state/mcp/btg-empresas/` |
| Modelo e pacotes da busca híbrida local | `state/mcp/memory/encoder/` |
| Registro de reconciliação do Codex | `state/mcp/codex-registration.json` |
| Última preparação do Python ou de bibliotecas pela WebUI, inclusive PDF, OCR e Excel, e trava compartilhada | `state/mcp/document-installation.json` e `state/mcp/document-installation.lock` |
| [Especialistas das conversas Web](../onmyoji-daemon/docs/especialistas-web.md) | `configs/daemon/services/gateway/specialists.toml` |
| [Execução das conversas](daemon.md#execução-das-conversas) | `configs/daemon/services/gateway/execution.toml` |
| Registro do Gateway e contatos Telegram | `state/daemon/services/gateway/` e `state/daemon/services/telegram/` |
| [Notificações Web](../webui/docs/ui-guide.md#notificações-de-conversas-por-e-mail) | Inscrições e entregas no banco do Gateway. Chave privada VAPID em `state/daemon/services/gateway/web-push-vapid.pem`, gerada no primeiro acesso à configuração de push. |
| Sessões OAuth de Callbacks | `state/daemon/services/callbacks/oauth/` |
| Disparos gerados de Tarefas e e-mail | `state/daemon/services/tasks/schedules/` |

Diários legados de recuperação do Cloudflare ficam em `state/daemon/services/cloudflare-tunnel/legacy-publication-recovery/`. Ambientes Python isolados do daemon e do MCP de versões antigas ficam arquivados em `state/python/legacy/`. A execução usa o ambiente central preparado pelo setup.

Ao adicionar um gravador operacional, use `state_path()` em `onmyoji_daemon.state_layout`. Se uma versão anterior já gravava em outro local, registre a migração, alinhe o leitor e o gravador e valide com dados legados em `tmp_path`. Teste também a recusa de colisão e a ausência de gravação em `configs/`. [Layout e migrações](../onmyoji-daemon/src/onmyoji_daemon/state_layout.py)

## Versão do banco de memória

A atualização pela Web e a instalação conferem o esquema SQLite mesmo com o layout de diretórios atualizado. Uma base nova é criada no primeiro acesso ao catálogo. O serviço recusa a abertura de um esquema legado ou desconhecido.

Depois de uma atualização manual do código, o painel **MCP → Memória** oferece a migração assistida. A consulta não inicializa o banco. O assistente pode transferir a pasta antiga da memória de `configs/mcp/memory/` para `state/mcp/memory/` com o serviço parado. Se as duas existirem, ele preserva ambas e interrompe o procedimento. A fila temporária em `tmp/web-ui/update/daemon-job.json` compartilha a trava de operação do painel com o controle do daemon e as atualizações. A tarefa registra a fase e o resultado sem copiar o texto das instruções.

Com o daemon parado, a migração copia a base original, incluindo as páginas do WAL, para `state/mcp/memory/instructions-before-v1-<identificador>.sqlite3`. A atualização verifica a integridade, preserva IDs e textos e recria o índice de busca. As regras anteriores recebem escopo global e origem legada, sem inventar a data de criação. Uma falha reverte a transação.

A [busca híbrida](../onmyoji-daemon/docs/mcp-memory.md#busca-híbrida-local) armazena vetores derivados na tabela `instruction_vectors` de `instructions.sqlite3`. Cada linha acompanha uma versão de regra e um modelo. Os vetores recebem a mesma proteção do texto. Use **MCP → Memória → Configurações → Reconstruir índice** para gerá-los novamente. A preparação valida os downloads em `tmp/memory-install/` e publica o pacote em `state/mcp/memory/encoder/` por meio de `installed.json`. Os arquivos do modelo são independentes dos dados da instância.

Para recuperação, mantenha o daemon e os clientes da memória parados. Preserve a base atual com seus arquivos auxiliares em outro diretório privado. Restaure uma cópia íntegra do backup como `instructions.sqlite3`, sem misturar arquivos WAL ou SHM de versões diferentes. Confira a versão do banco no painel Web antes de retomar o daemon. O backup contém o conhecimento anterior à atualização e deve receber a mesma proteção do banco original.
