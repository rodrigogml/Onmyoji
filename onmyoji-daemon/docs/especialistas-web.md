# Especialistas do BigHeads nas conversas Web

O operador escolhe um especialista no compositor e pode associar um trabalho ao pedido. Cada envio usa a seleção atual daquela conversa. A conversa reúne as contribuições de vários participantes. O projeto continua definindo o diretório de trabalho e suas convenções. A decisão de produto está no [estudo das alternativas](../../docs/draft/especialistas-por-mensagem.md).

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

## Utilização

1. Selecione o projeto, se necessário. Para fazer um pedido livre, digite `@api` e escolha uma sugestão. A escolha pelo `@`, inclusive em **Ver galeria e categorias**, ativa o especialista sem abrir a tela de trabalhos. Só o trecho de busca sai do rascunho.
2. Se preferir escolher um trabalho desde o início, abra o botão **Especialistas** e selecione o cartão. Confira a prévia e clique em **Usar trabalho** para acrescentar o prompt ao fim do rascunho, com quebra de linha quando necessária. **Usar sem trabalho** permite seguir sem o modelo.
3. Escreva sua mensagem ou complete o modelo e envie. `workflow.project_root` sugere `.` no diretório efetivo e os outros parâmetros sem valor recebem `NULL`. Uma entrada obrigatória pode ser esclarecida em linguagem natural.
4. Continue escrevendo para o mesmo especialista. Para passar de uma conversa livre a um trabalho do catálogo, clique no retrato e em **Escolher trabalho**. Para fazer o caminho inverso, use **Trocar trabalho** e **Usar sem trabalho**. Clique no retrato para trocar de especialista ou trabalho. Escolha **Remover especialista** para voltar ao Shikigami. Um trecho editado permanece no rascunho.

A lista de conversas sinaliza a ativação antes da leitura completa do catálogo. O botão e o `@` ficam disponíveis enquanto os cartões carregam. Se a consulta falhar, use **Tentar novamente** na galeria ou nas sugestões sem descartar o rascunho.

O navegador guarda a seleção junto ao rascunho de cada conta e conversa, mesmo após um envio que limpa o texto. Alternar entre conversas ou recarregar a página recupera a escolha local. Uma conversa nova começa sem especialista. O histórico de autoria nunca seleciona um destinatário automaticamente.

A fila mantém o destino de cada pedido. Recuperar uma mensagem de outro destinatário exige confirmar a troca antes de alterar o rascunho ou retirar a mensagem da fila. O título e a lista mantêm os ícones originais. Cada resposta guarda nome, identificação, trabalho, versão e revisão usados na execução. O retrato acompanha o pacote atual. As iniciais identificam autores indisponíveis. A lista de chats filtra pela participação histórica antes de paginar.

Uma chamada representa um único turno. **Direcionar** exige destinatário, trabalho e configuração compatíveis com a atividade corrente. Uma resposta a formulário herda o autor de origem. Uma aprovação vale para a ação e o escopo discutidos. Mudanças de efeito requerem nova decisão.

## Instruções e execução

A [prévia administrativa](../../docs/developer-instructions.md) permite conferir as instruções com ou sem um trabalho selecionado. As regras gerais, as capacidades habilitadas e as orientações operacionais Web permanecem compartilhadas. A chamada comum usa a identidade e o `instructions.md` da instância. A chamada profissional usa o `specialist.md` integral e o caminho absoluto do pacote. Com um trabalho selecionado, recebe também o ID exato. Sem trabalho, as instruções orientam o especialista a responder ao pedido livre e tratam os trabalhos como referências. Nenhum contrato de trabalho é aplicado automaticamente. As referências são lidas conforme a necessidade.

> [!IMPORTANT]
> Revise o `instructions.md` local antes de habilitar o recurso. Se houver orientações operacionais que todos devam seguir, coloque-as em `operations.md` na raiz da instância. A separação das fontes é explícita. O Gateway preserva os arquivos existentes e jamais extrai a personalidade por heurística.

Projeto, conversa e contrato de entrega Web completam a composição, incluindo Tarefas quando aplicáveis. O limite final é 96 KiB. As regras nativas do diretório continuam sob responsabilidade do Codex. O especialista deve expor conflitos e interromper a etapa afetada. O texto editável permanece uma entrada do operador. A entrega utiliza o formato do canal Web.

A assinatura profissional considera o conteúdo dos pacotes válidos da raiz, inclusive referências entre especialistas. Essa decisão conservadora cobre caminhos citados em texto livre. Uma mudança em outro pacote da mesma raiz pode antecipar a troca de sessão. Alterações exclusivamente visuais no perfil têm revisão separada. Recursos externos à raiz dependem das permissões e da leitura durante a execução.

### Sessões e contexto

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

Com um especialista, omitir `work_id` ou enviar `null` indica um pedido livre. No histórico, essa escolha fica registrada com `work_id` nulo. Um ID de trabalho isolado, vazio ou inexistente é recusado. O Gateway valida a identidade e o escopo antes da resolução. O registro de entrada conserva o destino escolhido. O esquema 40 do SQLite acrescenta autoria por resposta e estado de continuidade por conversa. A identificação da tentativa considera o destino e a continuação. Reenviar a mesma tentativa depois de editar o catálogo recupera o recibo original. Instruções profissionais, caminhos e permissões são determinados no servidor.

### Evolução para MCP

O domínio `specialists` resolve a chamada e mantém os esquemas, resultados e saídas do trabalho em memória. O Gateway fornece o proprietário, a correlação com a execução, as entradas autorizadas e os limites de operação. A interface atual admite a escolha manual pela Web. Ela não registra um servidor ou uma ferramenta de delegação e não executa scripts do BigHeads.

Uma futura delegação deverá identificar o chamador e devolver um resultado ao agente principal, que conservará a autoria da resposta pública. Será necessário limitar o contexto, propagar permissões, detectar ciclos, definir prazos e orçamento e permitir cancelamento coordenado. O agendamento de filhos deverá evitar a espera pela própria vaga da conversa principal quando o paralelismo for um. Até essa evolução, uma dependência de outro especialista exige uma chamada manual.

## Verificação local

Execute os testes de catálogo, repositório, Gateway, metas e interface com `python -B -m pytest`. Os laboratórios abaixo usam o App Server instalado, uma instância descartável em `tmp/` e um provedor sintético em loopback.

```powershell
python -B onmyoji-daemon/tools/validate_codex_specialists.py
python -B onmyoji-daemon/tools/validate_codex_specialists.py --goals
```

O primeiro laboratório verifica o conteúdo recebido pelo provedor após alternância de participantes, compactação, atualização de pacote, reinício e ramificação, com e sem projeto. O segundo cobre a retomada de metas. O diagnóstico do Gateway registra reutilizações e novas sessões, duração da preparação e volume transferido. A validação sintética cobre transporte e autoria. A qualidade das respostas profissionais depende do modelo, dos insumos e dos recursos efetivamente disponíveis.
