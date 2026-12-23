# Especialistas nas conversas Web · escolha fixa por conversa

**Alternativa arquivada · 23 de dezembro de 2026**

A implementação adotou [especialistas por mensagem](../../onmyoji-daemon/docs/especialistas-web.md).

Esta é a alternativa A. A [comparação com a escolha por mensagem](especialistas-por-mensagem.md) examina as duas opções, a separação entre identidade e papel e os limites observados no App Server.

O projeto define onde trabalhar e quais convenções seguir. O especialista define como conduzir um trabalho. A pessoa escolhe os dois de forma independente ao começar uma conversa e continua falando com o mesmo Shikigami.

> [!IMPORTANT]
> A escolha vale para a conversa inteira, inclusive quando ela nasce sem especialista. O prompt inicial vira texto livre no rascunho. Editá-lo ou apagá-lo não muda o papel atribuído pelo Gateway.

## Uma revisão de API, do rascunho ao histórico

1. Em **Configurações › Geral › Especialistas**, o administrador habilita o recurso, adiciona a pasta `C:\x\bigheads\catalog`, verifica os pacotes encontrados e salva.
2. Em **Nova conversa**, seleciona o projeto **Loja** e escreve “Confira primeiro a rota de pedidos.” À direita de **Projeto**, antes de **Planejamento**, abre **Especialistas**.
3. Busca “API”, filtra a categoria **TLF** e escolhe **Documentador de APIs REST**. O segundo diálogo mostra as opções de criar, revisar e publicar. Seleciona a revisão `review-openapi`, confere a prévia e clica em **Usar trabalho**.
4. O botão passa a exibir o retrato. O campo de mensagem fica assim, ainda editável e sem envio automático.

   ```text
   Confira primeiro a rota de pedidos.
   Revise a documentação OpenAPI em YAML e entregue o parecer na resposta.
   project_root: .
   api_docs_directory: NULL
   scope: NULL
   permission_mode: NULL
   ```

5. A pessoa pode preencher `scope`, remover linhas ou enviar como está. O ponto indica a pasta efetiva do trabalho. Com `permission_mode` omitido, a revisão apresenta o parecer e pede autorização antes de corrigir. A resposta à pergunta continua no mesmo chat.
6. Ao abrir o histórico, o ícone da Loja conserva o retrato no canto inferior direito. O filtro **Documentador de APIs REST** encontra essa conversa mesmo depois de o pacote sair do catálogo.

## O que o catálogo precisa representar

O levantamento local do BigHeads encontrou **17 especialistas e 24 trabalhos**. Os 17 retratos tinham 300 × 300 pixels e os 41 esquemas JSON passaram na validação estrutural Draft 2020-12. São dados para conferir a integração inicial. Quantidades, nomes e versões devem vir dos pacotes.

| Dimensão | Origem | Resultado no catálogo examinado |
| --- | --- | --- |
| Categoria de navegação | Pasta entre a raiz e o especialista | BH com 2 especialistas e TLF com 15. Pacote direto na raiz aparece em **Sem categoria**. |
| Tipo de trabalho | `[[works]].category` no manifesto | **Produção** tem 17 trabalhos de 15 especialistas. **Auditoria** tem 7 trabalhos de 5 especialistas. Três especialistas aparecem nos dois filtros. |
| Escolha inequívoca | `specialist.id` e `works.id` | 12 especialistas oferecem um só trabalho. Nenhum dos 24 prompts inclui literalmente seu próprio ID de trabalho. |
| Entradas | `startup_prompt` e `input-schema.<work-id>.json` | Todos os prompts usam variáveis `workflow.*`. Em 21 trabalhos, `project_root` é obrigatório na entrada estruturada e admite `.` no esquema. |

### Configuração e descoberta

- Começar desabilitado, sem caminhos predefinidos. Oferecer **Adicionar pasta**, **Verificar**, **Remover**, **Salvar** e **Atualizar catálogo**. Mostrar por raiz o caminho resolvido, os totais de especialistas e trabalhos e problemas com indicação de como corrigir. Verificar simula o resultado. Salvar publica a seleção de raízes. Atualizar relê os pacotes sem reiniciar o serviço.
- Aceitar várias raízes locais de catálogo. Detectar `<id>/specialist.toml` e `<grupo>/<id>/specialist.toml`, as disposições do BigHeads. Encerrar a procura ao encontrar um pacote. Ignorar propostas, links e junções. Deduplicar o mesmo diretório físico em raízes sobrepostas. Se origens distintas declararem o mesmo ID, retirar ambas da seleção e explicar a colisão. Um erro local preserva os outros pacotes válidos.
- Validar o ID contra a pasta, nome, descrição, versão, trabalhos únicos, tipo, descrição, prompt e resultados. Conferir `specialist.md` integral em UTF-8 e a identificação de abertura, `profile.png` quadrado de 300 px, `output-schema.json` e um esquema de entrada por trabalho. Validar os esquemas localmente, sem buscar referências remotas. Separar **pacote válido** de **recursos disponíveis para executar**.
- Atualizar automaticamente o catálogo a partir das raízes autorizadas. **Atualizar catálogo** força a releitura. Se os arquivos mudarem durante a validação, repetir a leitura e sinalizar inconsistências persistentes. Nunca executar scripts durante a descoberta.

> [!CAUTION]
> Quem controla o conteúdo de uma raiz pode fornecer instruções de desenvolvedor. Restringir o cadastro a fontes confiáveis, verificar permissões reais de leitura do daemon e do ambiente de execução e recusar caminhos internos da instância ou de rede. A seleção não concede escrita, não registra MCPs e não muda o diretório de trabalho.

### Os dois diálogos

**Especialistas** abre uma galeria com busca por nome e ID sem distinguir acentos ou maiúsculas, filtro de categoria com contagem e filtro opcional de tipo de trabalho. Cada cartão apresenta retrato, nome, descrição curta, categoria e quantidade de trabalhos compatíveis. Um especialista aparece uma única vez. Diferenciar catálogo vazio, falha de leitura e busca sem resultados.

**Escolher trabalho** mantém o retrato e mostra os trabalhos compatíveis pelo texto de `description`, com tipo e ID em segundo plano. O manifesto não traz um título separado. Permitir exibir os demais trabalhos e conferir o prompt renderizado antes de confirmar. Mesmo com um único trabalho, manter esta etapa e deixá-lo pré-selecionado. **Voltar** restaura filtros, posição e foco. **Cancelar** ou Escape preserva o rascunho e a escolha anterior.

Aplicar a [linguagem visual do painel](../../webui/docs/ui-guide.md). No celular, usar uma coluna e manter **Projeto** e **Especialistas** juntos. Se faltar espaço, distribuir os controles em duas linhas, com envio acessível. O nome acessível do botão selecionado informa especialista e trabalho. O nome e a descrição também devem estar disponíveis por toque e teclado.

### Editar o rascunho sem perder conteúdo

| Ação | Efeito proposto |
| --- | --- |
| Confirmar um trabalho | Acrescentar o prompt ao fim do texto atual. Inserir uma quebra de linha apenas se houver texto e a fronteira ainda não tiver uma quebra. Preservar espaços, linhas, anexos, voz, menções de skills e preferências. Mover o cursor para o fim. |
| Restaurar o rascunho ou confirmar a mesma escolha | Manter o texto como estiver, inclusive se a pessoa apagou o prompt. Evitar inserção duplicada. |
| Trocar antes da criação | Anexar o novo prompt e avisar se o anterior continua no texto. Oferecer substituir o trecho anterior somente por escolha explícita e se ainda estiver intacto e identificável. |
| Remover antes da criação | Limpar o vínculo e preservar todo o texto. Oferecer remover apenas o trecho inserido, nas mesmas condições da troca. |
| Mudar de projeto | Seguir os rascunhos separados por conta e projeto, inclusive **Sem projeto**. Ao voltar, restaurar a seleção e o texto daquele rascunho. |
| Ultrapassar 16.000 caracteres | Indicar o excesso e impedir o envio da mensagem até o ajuste. Não truncar nem criar o chat por esse envio. |

Renderizar apenas variáveis reconhecidas do modelo do trabalho, uma vez, antes da inserção. Para `workflow.project_root`, sugerir `.` relativo ao `cwd` efetivo do projeto ou da instância. Isso evita gravar um caminho absoluto obsoleto no rascunho. Mostrar a pasta efetiva na prévia. Se for uma subpasta ou contiver vários projetos, confirmar a raiz correta antes da etapa que depende dela. O valor informado no texto não altera o `cwd` do Gateway.

Para as demais variáveis sem valor, usar `NULL`, que o BigHeads trata como omissão. Sinalizar entradas obrigatórias pendentes na prévia. Em linguagem natural, o especialista pode obtê-las na conversa. Preservar o texto prévio literalmente, inclusive se contiver chaves de modelo.

### Quando a escolha se torna definitiva

O marco é a criação aceita pelo Gateway. Hoje o primeiro envio de texto, arquivo ou áudio e a ação **Criar conversa e iniciar meta** passam por essa criação. A meta recebe o papel selecionado, usa o objetivo informado e mantém o rascunho para envio posterior.

Uma recusa confirmada conserva um rascunho editável. Se a resposta se perder, repetir a criação com o mesmo `client_creation_id` e a seleção original antes de liberar alterações. Uma falha no upload depois da criação deixa o vínculo fixo e permite repetir o envio.

Na conversa aberta, retirar o seletor. No cabeçalho e em cada cartão da lista, sobrepor o retrato circular no canto inferior direito do símbolo do projeto ou do balão de conversa. Quando não houver projeto, exibir também o balão no cabeçalho. Usar contorno na cor da superfície, manter visível o estado de leitura e oferecer iniciais se a imagem falhar. A consulta do vínculo mostra nome, trabalho e versão em modo de leitura.

Na lista de conversas, combinar o filtro atual e a busca com **Todos**, **Com especialista**, **Sem especialista** ou um especialista do histórico da conta. Preservar o agrupamento por projeto, inclusive nas arquivadas. Aplicar a escolha antes da paginação e incluí-la nas contagens e no cursor. Filtrar a lista não pré-seleciona um especialista para outro chat.

## Composição de instruções

Usar o agente principal da conversa e a modalidade em linguagem natural do BigHeads. O Gateway mantém a sessão, o histórico e o formato das respostas. A seleção dispensa criar um perfil de subagente, iniciar outro Codex ou instalar o executor do BigHeads.

| Ordem proposta na Web | Responsabilidade |
| --- | --- |
| 1. Onmyōji, identidade e instruções locais do Shikigami | Preservar nome, regras da instância, autonomia, aprovações e limites operacionais. |
| 2. Contribuições MCP habilitadas | Descrever as ferramentas e rotas efetivamente disponíveis para a conversa. |
| 3. Projeto e conversa | Aplicar convenções e instruções adicionais vigentes. O projeto continua determinando a pasta e a herança de modelo, raciocínio e velocidade. O Codex descobre as instruções nativas da pasta. |
| 4. Especialista e trabalho | Inserir o conteúdo integral de `specialist.md`, seguido do ID exato do trabalho e da base absoluta do pacote para localizar referências. Esclarecer que o papel é profissional, limitado ao trabalho escolhido. Ler sob demanda as referências pertinentes, conforme as condições do especialista. |
| 5. Contrato Web e eventual tarefa delegada | Preservar entrega por blocos, anexos, ferramentas de publicação e regras de Tarefas quando aplicáveis. |

O pedido, o prompt editado, as mensagens seguintes e os anexos são entradas do turno. Nunca promover esses textos a instruções de desenvolvedor. O ID do trabalho vem da seleção validada no servidor, mesmo quando o texto inicial foi reescrito.

**Como resolver conflitos.** A posição de um trecho no texto não estabelece autoridade. Explicitar no bloco de integração os limites abaixo e fazer valer no Gateway as restrições verificáveis.

- **Identidade e papel.** “Sou o Shikigami da instância e estou atuando como Documentador de APIs REST.” A frase de abertura do BigHeads atribui uma função ao mesmo interlocutor. Uma regra genérica de estilo cede ao formato técnico necessário dentro da resposta.
- **Permissões e método.** Respeitar simultaneamente os limites da instância, do projeto e do trabalho. Uma proibição de escrita ou delegação restringe a etapa. A categoria Auditoria, sozinha, não decide a permissão. O SDD Implementation Analyze exige somente leitura. Já `review-openapi` admite correções autorizadas. Se houver exigências incompatíveis, suspender a etapa afetada, identificar as fontes e solicitar apenas a decisão que a pessoa puder tomar.
- **Saída e retomada.** Deixar explícito que o `outputSchema` da Web, quando fornecido, organiza o transporte da resposta. O trabalho está em linguagem natural, sem aplicar o `output-schema.json` do BigHeads. Comunicar o andamento (`continue`), o resultado e seu `outcome` (`completed`), a pergunta (`needs_creator`) ou o impedimento (`failed`). Uma pergunta aguarda a próxima mensagem na mesma conversa. Não reinserir o prompt nem disparar continuações automáticas.

### Como atualizar o especialista em conversas existentes

Fixar somente **os IDs do especialista e do trabalho**. Ao preparar uma nova execução, inclusive de uma mensagem que já aguardava na fila, localizar e validar os arquivos atuais. Aplicar mudanças em conversas novas e antigas sem exigir publicação manual do catálogo. A versão declarada em `specialist.version` e a assinatura do conteúdo usado servem para diagnóstico. O projeto continua sendo resolvido na admissão. O texto já digitado ou enviado permanece intacto.

As referências exigem um cuidado adicional. O SDD Implementation Analyze consulta arquivos de outros especialistas por caminhos relativos. Há também pacotes que dependem de modelos, exemplos, imagens ou recursos externos, como a especificação do BigHeads e seu executor.

- Ler na origem, usando a base absoluta do pacote e respeitando o acesso do runtime. O turno ativo conserva as instruções que já recebeu. Uma referência lida durante o turno pode refletir uma alteração em disco. A retomada de uma meta pelo Gateway aplica as definições atuais.
- Se o contrato efetivo mudar, verificar a substituição das instruções na entrada do provedor. No runtime estudado, usar uma nova sessão interna e transferir o contexto autorizado da mesma conversa Web. Ver os [ensaios de troca de sessão](especialistas-por-mensagem.md#o-que-o-app-server-efetivamente-entregou).
- Se o recurso for desabilitado ou faltar o pacote, o trabalho ou uma dependência indispensável, preservar o vínculo, histórico e filtros. Impedir a execução afetada e oferecer nova tentativa após a correção. Uma ramificação herda os IDs e consulta as definições vigentes.

**Teste decisivo.** Criar uma conversa de análise e mudar apenas uma referência compartilhada do especialista de planejamento. Tanto uma conversa nova quanto a próxima execução da original devem usar o conteúdo atualizado. Remover a raiz, reiniciar o Gateway e verificar que o histórico continua acessível. Restaurar a pasta e retomar o mesmo chat com os arquivos vigentes.

## Integração e critérios de aceite

| Frente | Alteração proposta e evidência de aceite |
| --- | --- |
| Catálogo e configuração | Manter preferências em `configs/` conforme o [layout da instância](../state-layout.md). Listar resumos e servir retratos por identificador autorizado. Verificar raízes repetidas, colisões, pacote inválido, leitura real pelo sandbox, referência irmã e dependência externa ausente. |
| Criação e histórico | Estender `POST /api/conversations` com `specialist_id` e `work_id`, ambos presentes ou ambos ausentes. O cliente não envia Markdown, permissões ou caminhos como parte do vínculo. Validar os IDs antes de criar e preservar o rascunho em caso de indisponibilidade. |
| Persistência | No [repositório de conversas](../../onmyoji-daemon/src/onmyoji_daemon/web_conversations/repository.py), proteger o vínculo inclusive nulo no SQLite e na API. Migrar conversas legadas sem especialista. Para a mesma conta e `client_creation_id`, devolver a criação original antes de consultar o catálogo atual. Recusar combinações divergentes com HTTP 409. Testar duas abas, repetição, ramificação e isolamento entre contas. |
| Execução | Preservar o par de IDs junto com `web_project` e `web_instructions` na fila, metas, direcionamento, retomada, compactação e recuperação. Cobrir `thread/start`, `thread/resume` e `thread/fork` com e sem projeto. Alterar a pasta do projeto e verificar que apenas o próximo trabalho usa o novo diretório. |
| Composição e inspeção | Incluir o bloco em [InstructionComposer](../../onmyoji-daemon/src/onmyoji_daemon/instructions.py) antes de calcular `baseline_hash`. Validar os 96 KiB também após os blocos de [canal](../../onmyoji-daemon/src/onmyoji_daemon/channel_instructions.py), sem cortes. Restringir a filtragem da memória isolada ao bloco MCP. A prévia de **Developer Instructions** deve mostrar o mesmo contexto efetivo, com origem e revisão somente para leitura e segredos ocultos. |
| Painel e busca | Integrar [compositor](../../webui/src/chat-view.php), [rascunhos e criação](../../webui/public/assets/chat-live.js), seletor, filtros e rotas do HTTPS, PHP e [Gateway](../../onmyoji-daemon/src/onmyoji_daemon/web_conversations/service.py). Testar os quatro pares com e sem projeto e especialista, restauração, cancelamento, troca, edição, sobreposição, paginação, teclado e tela de 320 px. |

**Sequência sugerida.** Primeiro confirmar em Windows e Linux que o runtime lê as referências vigentes sem adquirir escrita nem alterar a pasta do projeto. Depois entregar descoberta e diagnóstico, vínculo imutável e composição com prévia. Por fim integrar as telas e validar o fluxo completo. Usar pacotes sintéticos nos testes para a suíte continuar independente dos repositórios vizinhos.

A primeira entrega se limita às conversas Web iniciadas pela pessoa. Telegram, CLI, notificações, geração de títulos e aprendizado auxiliar mantêm seus próprios contratos. Execução de workflows, seleção automática por texto e chamadas encadeadas entre especialistas ficam fora deste escopo.

## Bases da análise

- Onmyōji — [Projetos e diretórios](projetos-e-workspaces-web.md), [Developer instructions](../developer-instructions.md), [respostas por blocos](../../onmyoji-daemon/docs/respostas-por-blocos.md) e [interface Web](../../webui/docs/ui-guide.md).
- BigHeads — `README.md`, `docs/specialist-structure.md`, `scripts/call-specialist.py` e pacotes de `catalog/`. O exemplo usa `catalog/TLF/tlf-documentador-api-rest/specialist.toml` e `references/review-openapi.md`.
- The Last Fool — `docs/specialists.md` e `UI/assets/specialists.js`, como referência de apresentação, busca e distinção entre pasta e tipo de trabalho. A escolha em dois diálogos e o vínculo permanente seguem o ciclo da conversa do Onmyōji.
