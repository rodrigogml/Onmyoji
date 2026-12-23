# Projetos, conversas e diretórios de trabalho

**Status** A Web UI administra projetos, agrupa as conversas e oferece a seleção no compositor. O Gateway persiste o vínculo, resolve a configuração vigente ao aceitar trabalho e prepara o contexto do Codex. A seção 5 registra as verificações de runtime. [Draft de Projetos](../../draft/20261206-projetos-configuracao-por-conversa.md)

## 1. Requisitos e decisões propostas

| Tema | Comportamento proposto |
| --- | --- |
| Associação | O projeto, ou **Sem projeto**, é escolhido na criação e faz parte da identidade da conversa durante todo o seu ciclo de vida. A conversa, seu histórico e seus links sobrevivem à renomeação do projeto. Uma nova conversa começa com histórico próprio. Uma ramificação conserva o projeto da conversa de origem. |
| Diretório de trabalho | O projeto oferece **Usar pasta padrão da instância**, opção inicial, ou **Usar diretório próprio**, que exige uma pasta local acessível ao daemon. Todas as suas conversas consultam a configuração vigente para os próximos trabalhos. Conversas sem projeto seguem a pasta padrão da instância. |
| Modelo, raciocínio e velocidade | Para conversas vinculadas, aplicar **Conversa → Projeto → Sistema → padrão do Codex**, por propriedade. Preservar os padrões gravados nas conversas existentes que continuem sem projeto. Para conversas novas sem projeto, manter a regra atual de gravar os padrões da criação. |
| Instruções | Acrescentar ao Composer os blocos de projeto e de conversa. O Codex descobre os arquivos nativos do diretório efetivo pelos próprios mecanismos, e o Gateway continua impondo as políticas da instância e os contratos dos canais. |
| Aplicação | Resolver e registrar o contexto na admissão de cada mensagem ou meta. Uma edição posterior vale para novas admissões. Um turno em execução, seus direcionamentos e suas continuações usam o mesmo contexto até terminar. |
| Acesso | Projetos pertencem à mesma conta proprietária das conversas da Web UI. O vínculo exige que ambas pertençam à sessão autenticada. A autorização do diretório segue as permissões da instância. |
| Canais | A primeira entrega oferece seleção e gerenciamento de Projetos na Web UI. O Gateway recebe um `project_id` opcional na criação e concentra autorização, persistência e resolução de contexto para que futuras interfaces reutilizem o contrato. |

### O que o diretório próprio deve entregar

- Iniciar ou retomar a sessão com o `cwd` efetivo para o trabalho admitido e usar esse diretório nos turnos correspondentes, inclusive para resolver caminhos relativos, ferramentas e diffs. Quando o usuário altera a pasta, o Gateway entende que o projeto mudou de local e aplica a configuração a todas as suas conversas. Cabe ao usuário manter a coerência do conteúdo da pasta com o histórico. Um `cwd` inválido gera um erro antes do envio ao runtime, e o histórico permanece acessível.
- A descoberta nativa de `AGENTS.md` e `AGENTS.override.md` segue a cadeia da raiz do repositório até o `cwd`. As skills locais vêm de `.agents/skills` nos escopos que o Codex percorre. O agente pode abrir o `README.md` durante o trabalho ou por orientação do `AGENTS.md`. Para incluí-lo na descoberta nativa de instruções, a configuração oferece `project_doc_fallback_filenames`. [Instruções com AGENTS.md](https://learn.chatgpt.com/docs/agent-configuration/agents-md) · [Descoberta de skills](https://learn.chatgpt.com/docs/build-skills#where-codex-loads-local-skills)
- O Codex carrega `.codex/config.toml` conforme a confiança registrada no runtime e sua precedência. Perfis em `.codex/agents/` e outras capacidades locais entram na validação da versão suportada. Mostrar no diagnóstico o que o runtime conseguiu confirmar. [Configuração do Codex](https://learn.chatgpt.com/docs/config-file/config-basic) · [Perfis do Shikigami](../developer-instructions.md)

## 2. Navegação e telas

### Conversas

**Conversas** abre o catálogo e **Projetos**, no menu principal, abre o cadastro. O painel **Configurações → Codex CLI** reúne os padrões da instância, inclusive a pasta padrão e as permissões globais.

```text
Conversas                         Nova conversa
Buscar conversas                  Todas   Fixadas   Projeto ▾   Arquivadas

▾ Onmyōji · 2                     Nova conversa neste projeto
  Fixada   Planejar migração de conversas
           Revisar o script de instalação
▸ Pesquisa · 1                    Nova conversa neste projeto
▾ Sem projeto · 1
           Revisar notas da reunião
```

| Área | Fluxo |
| --- | --- |
| Cabeçalho do catálogo | Busca de título e conteúdo, filtros **Todas**, **Fixadas** e por projeto ou **Sem projeto**, e acesso a **Conversas arquivadas**. A busca atua no escopo escolhido e cobre todas as páginas. |
| Seções por projeto | Cada projeto ativo com conversas tem uma seção recolhível com nome, contagem no escopo atual e ação **Nova conversa neste projeto**. Mostrar as fixadas primeiro dentro da seção e ordenar as demais por atividade recente. Ordenar as seções pela atividade mais recente, com desempate estável. **Sem projeto** tem seção própria. Cada conversa aparece uma vez. |
| Carregamento | Obter do servidor os resumos e contagens das seções independentemente da página de conversas. Usar prévias limitadas e **Ver todas** para abrir o catálogo do projeto com paginação própria. A busca global mantém paginação de resultados e agrupa os cartões da página carregada. Um projeto vazio pode abrir pelo seletor ou pelo gerenciador. |
| Compositor novo | **Nova conversa** abre o compositor com **Sem projeto** ou com o projeto selecionado no filtro. A ação da seção já seleciona seu projeto. O botão antes da meta abre o popover e exibe o símbolo do projeto selecionado com fundo destacado. Criar o registro no primeiro envio de texto, anexo ou voz, ou ao iniciar uma meta. Manter rascunhos distintos por projeto e conta, incluindo o rascunho existente em **Sem projeto**. |
| Conversa aberta | Mostrar o projeto no cabeçalho e o diretório efetivo para o próximo envio. Atualizar quando a configuração do projeto mudar, indicando em separado a pasta de um turno em andamento se for diferente. Em **Modelo, raciocínio e velocidade**, mostrar a origem por campo e a ação **Voltar a herdar**. |
| Mobile e teclado | Usar o mesmo catálogo agrupado na vista móvel, com ações visíveis sem passar o mouse. Cabeçalhos expansíveis têm foco, estado acessível e ação própria. A busca revela seções com resultados. Ao voltar da conversa ou depois de atualizar o catálogo, restaurar seção, foco e posição de rolagem. |

### Projetos

- A tela **Projetos** lista nome, descrição, situação e contagem de conversas, com **Abrir conversas** e **Nova conversa**. Uma vista de arquivados permite localizar ou reativar um projeto. No catálogo de conversas, o filtro **Projetos arquivados** dá acesso a seus históricos, inclusive conversas que continuem ativas. **Conversas arquivadas** segue sendo um filtro separado.
- O formulário agrupa **Identificação**, **Diretório de trabalho**, **Padrões do Codex** e **Instruções adicionais**. No modo de pasta própria, o campo recebe um caminho local do servidor e tem a ação **Verificar diretório**. A verificação informa o caminho efetivo, o acesso da conta do daemon e o modo de acesso esperado no sandbox do Codex. Mostrar separadamente leitura, escrita e verificações que dependam do runtime. Ao editar a pasta, informar que o novo caminho será usado nos próximos trabalhos de todas as conversas do projeto, incluindo as existentes.
- Arquivar preserva os vínculos e permite continuar as conversas existentes no mesmo contexto. O projeto sai da seleção de novas conversas e ramificações até ser reativado. A exclusão é restrita a projetos sem conversas vinculadas, incluindo as arquivadas. Para um projeto com histórico, a ação de administração é **Arquivar**.

As superfícies de entrada são o menu e o roteamento em `webui/public/index.php` e `webui/src/view.php`, o catálogo e os menus em `webui/src/chat-view.php`, e os estados de navegação, rascunho e catálogo nos módulos `chat-navigation.js`, `chat-live.js` e `chat-draft-attachments.js`. Seguir os componentes, ícones, foco e pontos de quebra do portal. [Guia visual do painel](../../webui/docs/ui-guide.md) · [Catálogo atual](web-ui-conversas-gateway.md)

## 3. Persistência e contratos HTTP

1. Migrar o SQLite operacional `gateway.sqlite3` pelo `GatewayStore` em `telegram_persistence.py`. Registrar projetos com ID estável, proprietário, nome, descrição, estado, revisão, modo de diretório, caminho canônico e campos opcionais de execução e instruções. A conversa referencia o projeto pelo `project_id` anulável em `web_conversations`, com vínculo que preserve o mesmo proprietário também no banco. A pasta configurada é um dado do projeto. Indexar por proprietário, projeto, estado, fixação, atividade e ID conforme as consultas. Usar a mesma transação e o mesmo mutex de escrita das conversas.
2. Conservar IDs, histórico, preferências explícitas, defaults gravados, anexos, gerações e filas existentes. Uma conversa legada inicia em **Sem projeto**. Os itens de fila anteriores à migração seguem a configuração legada e conservam seus recibos. Identificar e testar os formatos velho e novo antes de gravar entradas que dependam dos novos campos.
3. Propor `GET/POST /api/projects`, `GET/PATCH/DELETE /api/projects/{id}` e `POST /api/projects/workspace/validate`, com revisões nas alterações. Para `GET /api/conversations`, acrescentar o filtro `project` com ID ou `none` e incluir esse filtro no escopo do cursor. A resposta de catálogo leva `project_id`; os resumos de seção devem vir de consulta agregada, sem percorrer o histórico por projeto. As opções do compositor recebem o projeto da conversa autenticada ou o ID do projeto selecionado para um rascunho. O diretório vem do registro autorizado pelo Gateway.
4. `POST /api/conversations` recebe o `project_id` opcional junto de `client_creation_id`. O Gateway valida proprietário, estado e diretório efetivo do projeto e grava o vínculo ao criar a conversa. Uma repetição com o mesmo projeto devolve a conversa já criada, inclusive se a configuração do projeto tiver mudado. Com outro projeto ou com **Sem projeto** em lugar de um projeto já gravado, devolver conflito. `PATCH /api/conversations/{id}` rejeita `project_id`, inclusive `null`. Somente a criação e a ramificação no contexto de origem podem definir o vínculo.
5. Registrar as rotas no proxy local `webui/start.py`, no router do PHP e na lista aceita por `webui/src/conversations.php`. Conservar a validação de método, sessão, CSRF, identidade autenticada e token em loopback no `web_conversations/service.py`. Projeto de outra conta retorna `404`. Estado incompatível, edição concorrente ou trabalho pendente retornam `409` com código específico. Caminho inválido e combinação de modelo incompatível retornam erro de campo. A UI conserva os dados digitados em qualquer falha recuperável.
6. Resolver a revisão vigente do projeto e seu diretório na mesma admissão que grava o trabalho aceito. Guardar no contexto durável da execução o ID e a revisão do projeto, os valores e suas origens, o diretório usado e a revisão das instruções. Esse registro permite recuperar o trabalho e interpretar seus diffs e anexos depois de uma edição de pasta. A próxima admissão consulta o projeto novamente. Persistir versões de instruções referenciadas por trabalhos aceitos, com retenção pelo histórico operacional. Expor ao catálogo e à telemetria pública somente a projeção necessária.

## 4. Resolução no Gateway e execução no Codex

### Configuração, instruções e permissões

1. Centralizar a resolução de contexto no Gateway e reutilizá-la no catálogo de opções, na admissão Web e nos demais caminhos que receberem um vínculo autenticado. `settings.project` e `project_directory` já representam a pasta padrão da instância. Introduzir o diretório efetivo como dado do trabalho, sem mudar `settings.project`, o `cwd` do processo do Gateway ou o `CODEX_HOME` da instância.
2. Reusar a resolução de `model/list` e o suporte a esforço e velocidade de `web_conversations/service.py`. Distinguir **Herdar** de **Padrão do Codex** onde esse valor explícito já existe. Validar a combinação contra o modelo efetivo, inclusive quando um override de modelo torna incompatível um valor herdado. Nesse caso, indicar o padrão usado e sua origem na UI, preservando o valor salvo. Reportar seleções explícitas inválidas na edição. Reavaliar quando a conta ou o executável mudar.
3. Em `InstructionComposer`, acrescentar as instruções declarativas de projeto e conversa ao conjunto que hoje inclui Onmyōji, Shikigami e contribuições MCP. Manter o contrato obrigatório no overlay do canal e aplicar os limites de tamanho, hash e rastreabilidade existentes. Níveis superiores continuam valendo quando o projeto ou a conversa têm instruções adicionais. Conferir a ordem e a precedência também na thread já carregada. O arquivo da pasta é lido pelo Codex e suas fontes podem ser diagnosticadas por `instructionSources` quando suportado. [App Server](https://learn.chatgpt.com/docs/app-server#threads)
4. Validar o caminho no Gateway sob a identidade do daemon, inclusive em instalações isoladas. Aceitar pastas existentes em armazenamento local, dentro ou fora do workspace padrão, conforme as permissões do serviço e a política da instância. Canonicalizar o caminho absoluto e verificar o destino de links, junctions e pontos de montagem. Rejeitar compartilhamentos UNC, unidades mapeadas de rede e montagens de rede. Adaptar a lógica de `writable_directory_relation` para impedir concessões que atinjam os dados internos da instância ou o `CODEX_HOME`. Revalidar na criação e antes da execução, incluindo mudança no destino do caminho e perda de acesso.
5. Calcular o sandbox por execução a partir da política ativa da instância. Em `workspace-write`, usar a pasta selecionada como `cwd` e garantir que esteja coberta pela política enviada ao App Server. O Gateway atual já inclui explicitamente o workspace global em `writableRoots`. Ao usar esse contrato, partir da pasta efetiva do projeto como raiz de escrita e incluir as raízes adicionais autorizadas e as pastas operacionais estritamente necessárias para o turno. Validar acesso de escrita da conta do daemon quando o modo permitir escrita. Para perfis com leitura restrita, garantir que a pasta esteja coberta pelas raízes de leitura autorizadas, quando suportado pelo runtime. Em `read-only`, manter a execução somente para leitura. A aplicação da política conserva as permissões do sistema operacional e o modo de aprovação da instância. [App Server, opções de sandbox por turno](https://learn.chatgpt.com/docs/app-server#turns) · [Sandbox na instalação do Onmyōji](../setup.md#configuração-e-manutenção)

### Thread, fila e mudanças de contexto

- Entregar o mesmo contexto em `thread/start` e `thread/resume` em `_app_web_thread` (`telegram.py`), em `turn/start` (`execution_gateway/execution.py`) e na criação de metas (`execution_gateway/web_goals.py`). Fazer `thread/fork` herdar o vínculo da conversa de origem e usar o diretório vigente do projeto, inclusive ao ramificar a partir de uma resposta produzida na pasta anterior. Um único App Server pode permanecer iniciado na pasta global com contextos por thread.
- Vincular ao registro da execução o diretório efetivo, as revisões relevantes e o contrato da thread. O compilador de eventos, a recuperação após reinício, a compactação e as continuações de trabalho relacionado precisam recuperar esse contexto. `turn/steer` usa o contexto do turno ativo, inclusive para skills e anexos adicionados. Quando muda o contexto do projeto durante uma meta nativa, o Gateway solicita a pausa, deixa o turno em curso concluir e readmite a meta com a configuração vigente. Cada turno mantém seu próprio diretório de artefatos dentro da raiz exclusiva da ativação da meta.
- Ao retomar uma conversa após mudar a pasta ou as instruções do projeto, aplicar o novo `cwd`, a revisão de instruções e o sandbox correspondente. Se o App Server mantiver o contexto de uma thread carregada, descarregar apenas essa thread pelo ciclo de `thread/unsubscribe` e reabri-la com o mesmo histórico. Confirmar o diretório e a configuração antes do próximo turno. Informar quando o runtime não puder confirmar o novo contexto e preservar os dados da conversa para uma nova tentativa. A mudança de pasta mantém o vínculo e o histórico da conversa.

### Dependências que usam a pasta padrão hoje

| Dependência | Alteração necessária |
| --- | --- |
| Skills do compositor e seleção por `$` | Em `web_conversations/skills.py`, consultar `skills/list` para o diretório efetivo. Isolar cache por pasta e por época do App Server, invalidar ao trocar contexto ou receber `skills/changed`, ignorar respostas atrasadas e revalidar ID, origem e conteúdo antes do turno. Se o rascunho mudar de projeto ou a pasta do projeto for editada, manter o texto e indicar as escolhas que precisam ser refeitas. |
| Skills e agentes do Shikigami | O App Server registra as cópias de skills habilitadas e identificadas pelo manifesto do Shikigami usando `skills/extraRoots/set` nos runtimes que oferecem essa operação. O Codex descobre as skills, instruções e perfis locais pelo `cwd` de cada projeto. Perfis gerenciados do Shikigami continuam sujeitos ao escopo certificado pelo Gate G4. |
| Anexos, voz, staging e outbox | Separar o armazenamento operacional `WebAttachmentFiles` do diretório de trabalho. Manter blobs e mídia já armazenados legíveis e preparar o material de entrada e a saída em pastas exclusivas por execução da instância, com as permissões mínimas do modo ativo. Revisar `_serialize_attachments`, `web_attachments.py`, `outbound.py`, a retomada e o coletor. Todo recurso deve ser localizado e limpo pelo contexto original, inclusive após reiniciar o Gateway. |
| Arquivos enviados e log de alterações | Resolver caminhos relativos a partir do `cwd` do turno e usar a mesma raiz para normalizar diffs e mudanças. Validar a origem de anexos enviados pelo agente com base nas raízes efetivamente permitidas. Reservar tratamento próprio para o outbox e restringir o acesso aos arquivos internos do serviço. Pesquisa, downloads, histórico, exportação e ramificações devem seguir a propriedade da conversa. |
| Título automático e serviços auxiliares | O título já roda em ambiente temporário próprio e processa a mensagem para rotulá-la. Preservar sua execução auxiliar. Diagnóstico, autenticação, conta e atualização do Codex continuam operações da instância. Renovar capacidades e caches quando a versão mudar. |
| Telegram, CLI e eventos | Nessa entrega esses pontos de entrada continuam usando o contexto da instância. Uma integração futura poderá informar o projeto em uma criação autorizada pelo Gateway e usar o mesmo resolvedor de contexto e o mesmo contrato de execução. |

`POST /api/projects/workspace/browse` recebe `workspace` nulo para apresentar as raízes locais ou um caminho para listar suas subpastas. A resposta traz a pasta atual, o pai, a possibilidade de seleção e o cursor `after` para carregar a próxima página. A escolha exige as permissões do modo de sandbox ativo. A gravação do projeto revalida o caminho.

O campo `icon` do projeto aceita um inteiro de 1 a 206. A Web UI consulta o símbolo pelo `project_id` da conversa. Alterar o símbolo atualiza a identificação visual de todas as conversas vinculadas e do botão de projeto no compositor.

> [!IMPORTANT]
> A posição no [catálogo de ícones](../../webui/public/assets/project-icons.js) é o identificador persistido. A migração 41 do Gateway preserva as posições 1 a 31 e libera as opções 32 a 206 para todos os projetos. Em futuras ampliações, acrescente os desenhos ao final da coleção e atualize a validação e a restrição do banco com uma nova migração.

## 5. Sequência de implementação e critérios de aceite

| Etapa | Entrega e verificação |
| --- | --- |
| 1. Qualificar o runtime e o isolamento | Em Windows e Linux, usar duas pastas locais com `AGENTS.md`, skills e configurações distintas. Confirmar `thread/start`, `thread/resume`, `thread/fork`, `turn/start` e `skills/list` com o `cwd` diferente da pasta do processo. Mudar a pasta do mesmo projeto e confirmar que threads com histórico voltam a executar no novo diretório, inclusive após reinício e com meta nativa. Executar turnos em paralelo em instalação isolada e verificar leitura e escrita na pasta autorizada, com recusa de escrita na pasta anterior quando estiver fora das raízes explicitamente autorizadas. Cobrir ACL que recusa acesso, modo de leitura, pasta local fora do workspace, raízes adicionais e pasta de rede. |
| 2. Persistência, resolução e execução | Entregar migração, APIs de Projeto, `project_id` na criação do Gateway, validação de pasta, defaults e instruções na execução Web. Cobrir duas conversas existentes que passam a usar a nova pasta do mesmo projeto, ramificação, histórico anterior, edição durante fila e turno ativo e revalidação ao voltar para a pasta padrão da instância. Verificar que a edição afeta apenas a revisão do projeto e que o contexto dos trabalhos aceitos continua disponível para retomada, diffs e anexos. Cobrir também rejeição a alterações de vínculo, reenvio idempotente e acesso entre contas. |
| 3. Interface Web completa | Entregar gerenciador, seções, busca e filtros, seletor no novo compositor e consulta da configuração efetiva. Cobrir desktop e mobile, teclado e foco, rascunhos isolados, paginação, contagens, arquivamento, alteração em duas abas, abertura por link e estados de erro e vazio. Testar o roteamento via PHP e HTTPS local e a API do Gateway. Verificar que os pontos de entrada fora da Web continuam usando o contexto da instância. |

Usar as suítes existentes `test_web_conversation_repository.py`, `test_web_conversations_http.py`, `test_web_conversations_browser.py`, `test_web_codex_speed_browser.py`, `test_codex_app_server.py`, `test_codex_execution.py` e `test_instructions.py`. Acrescentar os casos específicos da migração, do contexto e dos componentes de Projetos. Executar com `python -B -m pytest`, com artefatos em `tmp/`. Antes de disponibilizar, testar upgrade de uma base populada e documentar recuperação com backup consistente do SQLite e dos metadados de arquivos. Atualizar o guia da Web UI, o contrato do Gateway e a documentação de instruções junto de cada entrega.

Para reproduzir a validação nativa, execute da raiz em Windows ou Linux com o Codex local no `PATH` e um diretório de saída novo em `tmp/`. O laboratório usa repositórios de teste, um provedor local em loopback e um `CODEX_HOME` próprio.

```sh
python -B onmyoji-daemon/tools/validate_codex_projects.py --output tmp/projetos-app-server
```

> [!NOTE]
> O roteiro passou com `codex-cli 0.173.0` no Windows, com sandbox `unelevated`, e no Ubuntu 24.04, com namespaces de usuário habilitados na VM de teste. O Gateway abriu turnos paralelos em projetos distintos e o App Server aplicou as instruções, a configuração confiável e as skills de cada pasta, junto com as skills habilitadas do Shikigami. A troca de pasta preservou o histórico e a meta. Também foram verificadas a retomada depois de reiniciar o Codex e a ramificação no mesmo projeto.
>
> Em `workspace-write`, o sandbox permitiu escrever na pasta vigente e na raiz adicional autorizada e recusou a escrita na pasta anterior. Em `read-only`, permitiu leitura e recusou as duas escritas. A verificação de diretório reconheceu a restrição de escrita da conta do daemon nos dois sistemas.
