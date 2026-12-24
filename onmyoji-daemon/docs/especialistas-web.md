# Especialistas do BigHeads nas conversas Web

O operador escolhe um especialista no compositor e pode associar um trabalho ao pedido. Cada envio usa a seleção atual daquela conversa. O Shikigami e o especialista escolhido também podem [delegar trabalhos pelo MCP](#delegação-pelo-mcp). Quem conduz a conversa conserva a autoria da resposta final e a seleção do compositor permanece como o operador a deixou. O projeto continua definindo o diretório de trabalho e suas convenções.

## Habilitar o catálogo

Em **Configurações › Geral › Especialistas**, marque **Habilitar especialistas nas conversas Web**. Para compartilhar especialistas com todas as conversas, informe uma pasta global, como `C:\x\bigheads\catalog`, e clique em **Adicionar pasta**. Use **Verificar** para inspecionar os pacotes e **Salvar configurações** para ativar o recurso. A configuração inicial fica desabilitada e sem origens. A ativação geral pode ser salva sem pastas globais para habilitar só catálogos de projeto. **Atualizar catálogo** refaz a consulta. O Gateway valida as fontes novamente no despacho de cada chamada, inclusive quando o pedido aguardou na fila.

> [!CAUTION]
> Quem controla uma pasta cadastrada pode fornecer instruções de desenvolvedor. Escolha apenas fontes locais confiáveis. Verifique a leitura das referências pelo ambiente de execução. A configuração mantém as permissões, o sandbox e o diretório de trabalho do projeto.

A descoberta aceita `<id>/specialist.toml` e `<categoria>/<id>/specialist.toml`. O primeiro nível opcional define a categoria de navegação. O tipo de trabalho vem de `works.category`. Dentro de cada catálogo, pacotes diferentes com o mesmo ID ficam indisponíveis até a correção. Entre o catálogo global e o de projeto, o mesmo ID pode identificar dois especialistas. A mesma pasta física aparece uma vez, com a identidade global. Links, junções e arquivos de proposta ficam fora da descoberta.

Cada pacote precisa de manifesto válido, identificação de abertura em `specialist.md`, retrato PNG quadrado de 300 px, `output-schema.json` e `input-schema.<work-id>.json` por trabalho. A validação local confere os esquemas Draft 2020-12. Há limites de 32 raízes, 1.024 arquivos por pacote, 4 MiB por arquivo e 32 MiB por pacote. O catálogo apresenta falhas por origem e conserva os pacotes válidos.

As preferências ficam em [specialists.toml](../../docs/state-layout.md) no diretório de configuração do Gateway. O salvamento compara a revisão recebida com a do arquivo e publica as novas preferências atomicamente. A desativação preserva a autoria e impede novas execuções especializadas.

## Catálogo de um projeto

O esquema 42 do Gateway inclui `web_projects.specialists_folder`, uma subpasta opcional relativa ao diretório de trabalho próprio ou herdado. O valor inicial é nulo para manter os projetos existentes com o catálogo global. O seletor e a leitura ficam limitados à pasta de trabalho da conta. O caminho relativo acompanha mudanças do diretório. A consulta de outro projeto não deve reaproveitar os resultados de uma consulta anterior.

Por exemplo, ao configurar `equipe/especialistas`, o manifesto `equipe/especialistas/Arquitetura/revisor/specialist.toml` fornece o especialista `revisor` na categoria **Arquitetura**. Se o catálogo global já oferecer outro `revisor`, a busca e a galeria exibem as duas origens. A subpasta não muda o diretório em que o Codex executa o pedido.

O Gateway resolve o projeto autorizado da conversa ao receber a mensagem. Para uma seleção local, registra a subpasta e o diretório efetivo daquele envio. No despacho, valida de novo o acesso e lê os arquivos atuais da origem original. Mudar o projeto de pasta afeta os novos envios. Uma falha de leitura do catálogo local preserva o acesso aos especialistas globais.

> [!IMPORTANT]
> O identificador do projeto acompanha a seleção local no rascunho, na fila, nas metas, nas continuações, nas respostas e nos filtros. A ausência desse identificador representa a origem global, inclusive nos registros anteriores à migração. Uma falha de resolução não transfere pedidos entre origens. Se a fila pausar, restaurar a pasta original permite retomar a mensagem. Editar e reenviar usa o contexto atual.

## Utilização manual

1. Selecione o projeto, se necessário. Para fazer um pedido livre, digite `@api` e escolha uma sugestão. A escolha pelo `@`, inclusive em **Ver galeria e categorias**, ativa o especialista sem abrir a tela de trabalhos. Só o trecho de busca sai do rascunho.
2. Se preferir escolher um trabalho desde o início, abra o botão **Especialistas** e selecione o cartão. Confira a prévia e clique em **Usar trabalho** para acrescentar o prompt ao fim do rascunho, com quebra de linha quando necessária. **Usar sem trabalho** permite seguir sem o modelo.
3. Escreva sua mensagem ou complete o modelo e envie. `workflow.project_root` sugere `.` no diretório efetivo e os outros parâmetros sem valor recebem `NULL`. Uma entrada obrigatória pode ser esclarecida em linguagem natural.
4. Continue escrevendo para o mesmo especialista. Para passar de uma conversa livre a um trabalho do catálogo, clique no retrato e em **Escolher trabalho**. Para fazer o caminho inverso, use **Trocar trabalho** e **Usar sem trabalho**. Clique no retrato para trocar de especialista ou trabalho. Escolha **Remover especialista** para voltar ao Shikigami. Um trecho editado permanece no rascunho.

A lista de conversas sinaliza a ativação antes da leitura completa do catálogo. O botão e o `@` ficam disponíveis enquanto os cartões carregam. Se a consulta falhar, use **Tentar novamente** na galeria ou nas sugestões sem descartar o rascunho.

O navegador guarda a seleção junto ao rascunho de cada conta e conversa, mesmo após um envio que limpa o texto. Alternar entre conversas ou recarregar a página recupera a escolha local. Uma conversa nova começa sem especialista. O histórico de autoria nunca seleciona um destinatário automaticamente.

A fila mantém o destino de cada pedido. Recuperar uma mensagem de outro destinatário exige confirmar a troca antes de alterar o rascunho ou retirar a mensagem da fila. O título e a lista mantêm os ícones originais. Cada resposta guarda nome, identificação, trabalho, versão e revisão usados na execução. O retrato acompanha o pacote atual. As iniciais identificam autores indisponíveis. A lista de chats filtra pela participação histórica antes de paginar.

Cada envio manual seleciona o responsável pelo turno. **Direcionar** exige destinatário, trabalho e configuração compatíveis com a atividade corrente. Uma resposta a formulário herda o autor de origem. Uma aprovação vale para a ação e o escopo discutidos. Mudanças de efeito requerem nova decisão.

## Instruções e execução

A [prévia administrativa](../../docs/developer-instructions.md) permite conferir as instruções com ou sem um trabalho selecionado. As regras gerais, as capacidades habilitadas e as orientações operacionais Web permanecem compartilhadas. A chamada comum usa a identidade e o `instructions.md` da instância. A chamada profissional usa o `specialist.md` integral e o caminho absoluto do pacote. Com um trabalho selecionado, recebe também o ID exato. Sem trabalho, as instruções orientam o especialista a responder ao pedido livre e tratam os trabalhos como referências. Nenhum contrato de trabalho é aplicado automaticamente. As referências são lidas conforme a necessidade.

> [!IMPORTANT]
> Revise o `instructions.md` local antes de habilitar o recurso. Se houver orientações operacionais que todos devam seguir, coloque-as em `operations.md` na raiz da instância. A separação das fontes é explícita. O Gateway preserva os arquivos existentes e jamais extrai a personalidade por heurística.

No turno público, projeto, conversa e contrato de entrega Web completam a composição, incluindo Tarefas quando aplicáveis. O limite final é 96 KiB. As regras nativas do diretório continuam sob responsabilidade do Codex. O especialista deve expor conflitos e interromper a etapa afetada. O texto editável permanece uma entrada do operador. A entrega pública utiliza o formato do canal Web. A execução privada recebe os esquemas JSON do trabalho e devolve uma resposta estruturada ao solicitante.

A assinatura profissional considera o conteúdo dos pacotes válidos da raiz, inclusive referências entre especialistas. Essa decisão conservadora cobre caminhos citados em texto livre. Uma mudança em outro pacote da mesma raiz pode antecipar a troca de sessão. Alterações exclusivamente visuais no perfil têm revisão separada. Recursos externos à raiz dependem das permissões e da leitura durante a execução.

### Sessões e contexto da conversa pública

O Gateway mantém uma única conversa pública. Ao mudar participante, trabalho ou contrato efetivo, abre uma thread pelo App Server e injeta falas públicas anteriores. A simples retomada pode conservar instruções antigas em determinadas versões do Codex. A nova associação é feita após a preparação do contexto. A mesma revisão permite reutilizar a sessão corrente.

O recorte inicial usa até 40 mensagens, 8.000 caracteres por registro e um orçamento de 60.000 bytes. A continuação prioriza a resposta de origem e seu pedido. A informação transferida inclui autoria e referências aos anexos. A ferramenta interna `web_gateway.read_history` recupera o conteúdo anterior por ID, sequência ou página. Ela valida a sessão ativa, o proprietário e o intervalo da conversa. A leitura de anexos continua sob responsabilidade das ferramentas de anexos.

Ao entrar ou sair do modo Isolado, o Gateway registra uma fronteira durável. As trocas de sessão posteriores respeitam essa fronteira. Na migração de históricos antigos, o contexto sem vínculo comprovado fica fora da transferência automática. O histórico visível continua disponível ao operador. As chamadas profissionais e os prompts retidos ao remover a seleção ficam fora da aprendizagem de preferências. O ensino explícito obedece ao modo de memória.

### Falhas, metas e ramificações

- Se o catálogo mudar antes do envio, o operador conserva o rascunho. Uma falha de resolução ou de preparação antes do turno pode pausar a fila. Corrija a origem e tente novamente, edite a solicitação ou descarte-a. A fila preserva os demais pedidos.
- A meta guarda a thread responsável e o destinatário. Aguarde a confirmação de pausa antes de alternar participantes. A retomada sincroniza o intervalo público ausente. Se as regras deixarem de ser compatíveis ou a sincronização ficar incerta, confirme a recriação da meta com reinício dos contadores.
- A ramificação copia o histórico até a resposta escolhida, remapeia referências e conserva a autoria. A nova conversa começa com seleção livre, sem a fila ou a meta anterior.

## Contratos de integração

| Interface | Contrato |
| --- | --- |
| `GET/POST /api/specialists/settings` | Preferências, revisão, totais e diagnósticos |
| `POST /api/specialists/browse`, `validate` e `refresh` | Navegação local, simulação e nova consulta |
| `POST /api/projects` e `PATCH /api/projects/{id}` | `specialists_folder` recebe o caminho relativo ou `null` para limpar |
| `POST /api/projects/workspace/browse` e `/validate` | Com `specialists_folder`, navegam nas subpastas ou verificam o catálogo do diretório de trabalho informado |
| `GET /api/specialists`, `/{id}` e `/{id}/profile` | Na lista, `project_id` agrega o catálogo autorizado. Em detalhes e retratos, identifica a origem local |
| `POST /api/conversations/{id}/messages` | `specialist_id` para um pedido livre, com `work_id` opcional, ou `continue_from_message_id` |
| `POST /api/conversations/{id}/messages?goal=1` | A ação `set` admite `specialist_id` com ou sem `work_id` |
| `GET /api/conversations` | Filtros alternativos `specialist_id` e `has_specialist`, participantes e ativação do catálogo |

Inclua `specialist_project_id` com `specialist_id` para definir um destinatário local em mensagens e metas ou filtrar a participação desse especialista. Por exemplo, `{"specialist_id":"revisor","specialist_project_id":"<id do projeto>"}` seleciona o revisor daquele projeto sem trabalho. O servidor recusa uma origem que não corresponda à conversa.

No envio manual a um especialista, omitir `work_id` ou enviar `null` indica um pedido livre. No histórico, essa escolha fica registrada com `work_id` nulo. Um ID de trabalho isolado, vazio ou inexistente é recusado. O Gateway valida a identidade e o escopo antes da resolução. O registro de entrada conserva o destino escolhido. O esquema 40 do SQLite acrescenta autoria por resposta e estado de continuidade por conversa. A identificação da tentativa considera o destino e a continuação. Reenviar a mesma tentativa depois de editar o catálogo recupera o recibo original. Instruções profissionais, caminhos e permissões são determinados no servidor.

## Delegação pelo MCP

Com o catálogo habilitado, o participante principal pode usar `onmyoji_specialists` para consultar outro especialista e executar um trabalho automaticamente. A delegação exige o ID do trabalho. A conta, a conversa, o projeto, o solicitante e as permissões vêm da execução autorizada pelo Gateway. Os scripts do BigHeads não precisam estar instalados.

| Ferramenta | Parâmetros | Resultado |
| --- | --- | --- |
| `list_specialists` | Nenhum | Especialistas do seletor da conversa com nome, ID, origem, categoria, descrição, versão e revisão |
| `get_specialist` | `source_id`, `specialist_id` | Trabalhos com descrição, esquemas de entrada e saída, resultados possíveis, variáveis de saída, `delegatable` e `manual_reason` |
| `call_specialist` | `source_id`, `specialist_id`, `work_id`, `inputs` | Resposta JSON do trabalho ou falha estruturada em `error` |

Use o `source_id` da listagem. A origem global é `global`. A origem local é o ID do projeto desta conversa. O par de identificadores evita que um homônimo receba o pedido quando uma pasta desaparecer.

Por exemplo, ao criar um especialista, o Architect pode solicitar um retrato ao Profile Designer. Os argumentos de `call_specialist` seriam os seguintes.

```json
{
  "source_id": "global",
  "specialist_id": "bh-profile-designer",
  "work_id": "create-profile",
  "inputs": {
    "destination_directory": "especialistas/revisor",
    "theme": "Revisor técnico em tons de azul, sem vermelho",
    "overwrite": false
  }
}
```

Somente o conteúdo de `inputs` chega como mensagem à sessão privada. Inclua as restrições relevantes nos campos aceitos. O histórico da conversa e o prompt de uso manual ficam fora da entrada. Uma resposta válida para o exemplo poderia ser a seguinte.

```json
{
  "summary": "Retrato criado e conferido em 300 × 300 pixels.",
  "result": {
    "status": "completed",
    "outcome": "profile_created",
    "outputs": {"profile_path": "/projeto/especialistas/revisor/profile.png"}
  }
}
```

### Diagnóstico e validação por trabalho

**Verificar** identifica os trabalhos de **Somente uso manual** (`manual_only`) com o motivo. Os demais trabalhos continuam disponíveis para delegação. Um pacote com arquivo obrigatório ausente ou esquema inválido continua fora do catálogo inteiro.

- Declare os campos do objeto de entrada em `properties`. Para um trabalho sem entradas, use um objeto fechado com `additionalProperties: false`. As referências devem usar ponteiros locais no mesmo documento, como `#/$defs/texto`. A resolução local exige uma versão do validador com suporte a `referencing`.
- Exija `summary` textual e `result` estruturado na saída. Declare `status` obrigatório e uma conclusão com `outcome` compatível com o trabalho. Um mesmo `output-schema.json` pode descrever vários trabalhos por meio de alternativas em `result.anyOf` ou `result.oneOf`.
- O Gateway relê a origem, confere o trabalho e valida `inputs` antes de iniciar a rodada. Uma falha de entrada identifica o campo e a regra violada. Consulte os detalhes atuais e corrija a entrada.
- O contrato vigente no início da rodada vale até a validação da saída. Em `completed`, o `outcome` e as chaves de `outputs` precisam pertencer ao trabalho escolhido. Uma conclusão pode dispensar `outputs` se o esquema permitir. Os demais estados reconhecidos são `continue`, `needs_creator` com `message_to_creator` e `failed`.

> [!WARNING]
> `invalid_output` indica uma resposta incompatível com o contrato. O trabalho pode ter produzido efeitos, como a gravação do retrato. O Gateway devolve a falha imediatamente, sem corrigir a saída nem repetir o trabalho. Confira os efeitos antes de autorizar outra execução. Uma resposta válida com `result.status` igual a `failed` preserva o relato do especialista.

### Limites e proteção

Em **Configurações › Geral › Especialistas › Chamadas entre especialistas**, ajuste as preferências abaixo. Configurações anteriores usam os valores padrão.

| Preferência | Padrão | Efeito |
| --- | --- | --- |
| Níveis de delegação (`max_depth`) | 3 | De 1 a 32. O participante principal ocupa o nível 0. Uma cadeia A → B → C usa dois níveis. Uma chamada seguinte de A para D volta ao nível 1. |
| Chamadas por pedido (`max_calls`) | 16 | De 1 a 1.000. Todas as execuções iniciadas compartilham o limite, inclusive as continuações e as que falharem. |
| Proteção das interações (`protection`) | Desligada (`off`) | Mostra os dados integrais. Use `sensitive` para ocultar dados sensíveis ou `hidden` para ocultar todos os valores, inclusive o resumo. |

Cada rodada iniciada renova o prazo de execução da cadeia. Consultar o catálogo, pedir detalhes e rejeitar uma entrada antes da execução preservam a contagem e o prazo. Uma tentativa de chamar um especialista que já aguarda na cadeia é recusada para evitar ciclos.

> [!CAUTION]
> A proteção controla a apresentação do histórico e novas exportações. Os dados originais são preservados. A detecção de dados sensíveis pode deixar valores visíveis em texto livre. Uma alteração da preferência não altera arquivos já exportados.

### Sessões, permissões e continuidade

O Gateway publica as três ferramentas no servidor stdio `onmyoji_specialists` da sessão Web. O App Server aguarda sua inicialização quando o catálogo está habilitado. O canal HTTP local aceita uma capacidade vinculada à sessão e verifica se o turno da conta e da geração continua ativo. A ferramenta consulta o resultado de uma chamada longa sem ocupar uma conexão HTTP durante toda a execução. As chamadas de cada solicitante são serializadas. Uma cadeia usa a vaga do pedido original, inclusive quando a instância admite uma única conversa simultânea.

O destinatário recebe como mensagem apenas o objeto `inputs`. As instruções de desenvolvedor incluem as regras operacionais, o projeto e o contrato do especialista. A sessão privada não recebe a personalidade do Shikigami, o histórico do chat nem as ferramentas de publicação da conversa. O diretório, o sandbox, a política de aprovação e os recursos compatíveis seguem a autorização do solicitante. O modo Planejamento permite consultar o catálogo, mas impede iniciar trabalhos com efeitos externos.

O esquema 44 do banco do Gateway registra as chamadas e os participantes da cadeia. O pedido e a resposta aparecem na sequência do chat como interações independentes do Log do Trabalho. O histórico enviado ao modelo continua usando o registro nativo da ferramenta. Uma ramificação copia a interação visível e conserva as sessões privadas na conversa original. A remoção da conversa inclui as sessões no fluxo de limpeza de threads.

O solicitante pode avançar depois de `continue` ou `needs_creator` chamando a mesma origem, especialista e trabalho. A retomada consulta a sessão privada anterior. Se ela foi removida, o Gateway só reconstrói o contexto com entradas e resultados confirmados da própria delegação quando o contrato e as permissões permanecem compatíveis. Uma mudança de escopo ou um efeito incerto exige conferência. Depois de uma conclusão, uma nova chamada abre uma sessão independente.

Quando faltam fatos verificáveis, o solicitante deve consultar as fontes autorizadas e preencher os campos aceitos. Somente o operador decide sobre uma aprovação. Se a decisão permanecer pendente ao fim do turno, o Gateway associa uma pergunta à cadeia e suspende a fila local. O tempo de espera humana não ocupa vaga. A resposta vinculada tem prioridade, preserva o saldo do pedido e permite continuar antes das outras mensagens. A pausa manual tem controle independente. Uma resposta tardia não reabre um pedido cancelado.

## Verificação local

Execute os testes de catálogo, repositório, Gateway, metas e interface com `python -B -m pytest`. Os laboratórios abaixo usam o App Server instalado, uma instância descartável em `tmp/` e um provedor sintético em loopback.

```powershell
python -B onmyoji-daemon/tools/validate_codex_specialists.py
python -B onmyoji-daemon/tools/validate_codex_specialists.py --goals
python -B onmyoji-daemon/tools/validate_codex_specialist_mcp.py
python -B onmyoji-daemon/tools/validate_codex_specialist_mcp.py --slow
```

O primeiro laboratório verifica o conteúdo recebido pelo provedor após alternância de participantes, compactação, atualização de pacote, reinício e ramificação, com e sem projeto. O segundo cobre a retomada de metas. O terceiro usa o mesmo Python do comando para abrir o MCP stdio. Ele consulta o catálogo e os esquemas, chama um especialista global que aciona outro do projeto e confere o isolamento dos dados com uma única vaga de conversa. A opção `--slow` acrescenta seis segundos de espera no segundo nível.

O diagnóstico do Gateway registra reutilizações e novas sessões, duração da preparação e volume transferido. A validação sintética cobre transporte e autoria. A qualidade das respostas profissionais depende do modelo, dos insumos e dos recursos efetivamente disponíveis.
