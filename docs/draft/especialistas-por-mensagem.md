# Especialista por conversa ou por mensagem?

**Estudo de viabilidade · 23 de dezembro de 2026 · Decisão adotada · [Especialista por mensagem](../../onmyoji-daemon/docs/especialistas-web.md)**

Recomendo escolher o destinatário **por envio**. Um chat pode reunir o pedido, a produção, a revisão e a decisão final. O compositor mantém a escolha até a pessoa trocar ou remover o especialista. A escolha permanece visível e reversível.

A [proposta de especialista fixo](especialistas-web.md) continua útil para entrevistas, diagnósticos e projetos que exigem um interlocutor exclusivo. As duas alternativas compartilham o catálogo BigHeads, o projeto e a atualização das instruções a partir das pastas configuradas.

> [!IMPORTANT]
> Há duas decisões independentes. A interface define **quem recebe cada pedido**. O Gateway decide **qual sessão interna do Codex pode executá-lo**. Os testes locais mostraram que a mesma conversa Web pode precisar de várias sessões internas, inclusive quando um especialista fixo é atualizado.

## A diferença em uma conversa real

Imagine a documentação da API de uma loja. A pessoa já discutiu as operações de pedidos com o Akuma e quer revisar o contrato antes de publicar.

| Etapa | Destinatário e trabalho | O que fica registrado |
| --- | --- | --- |
| Delimitar o pedido | Akuma | Decisão de começar pelas rotas de pedidos. |
| Conferir o YAML | Documentador de APIs REST · `review-openapi` | Parecer, divergências e pedido de autorização para corrigir. |
| Analisar uma consequência | SDD Implementation Analyze · `change-impact` | Avaliação de impacto em leitura, com o recorte e os insumos pertinentes. |
| Voltar ao parecer | Selecionar novamente Documentador de APIs REST · `review-openapi` e indicar o parecer | Resposta à solicitação específica, com autorização limitada às correções indicadas. |
| Resumir as pendências | Akuma | Síntese do que foi analisado, aprovado e efetivamente alterado. |

No modelo fixo, seriam necessárias outras conversas e a transferência dos resultados entre elas. A separação favorece uma revisão independente se o revisor receber apenas as evidências necessárias. No modelo por mensagem, a sequência fica no mesmo histórico. A exposição dos argumentos anteriores pode influenciar o revisor. Para uma segunda opinião independente, iniciar outro chat e selecionar os insumos.

## Comparação das duas alternativas

| Critério | A · Especialista fixo na criação | B · Especialista escolhido no envio |
| --- | --- | --- |
| Unidade de escolha | Uma conversa, com ou sem especialista. | Uma chamada inicial ou uma continuação identificada. |
| Uso em conversas existentes | Exige abrir outro chat para chamar alguém diferente. | Aceita chamadas em qualquer conversa Web que permita enviar mensagens. |
| Trabalho longo | Mantém o interlocutor com pouco esforço. | Mantém o especialista e o trabalho selecionados até a troca ou remoção. |
| Trabalho multidisciplinar | Requer compartilhar decisões e arquivos entre chats. | Reúne entregas e decisões em sequência, com autoria por resposta. |
| Continuidade técnica | Reaproveita a sessão enquanto o contrato for compatível. | Alternar papéis pode exigir reconstruir contexto, com custo de tempo e tokens. |
| Risco de instruções residuais | Aparece quando mudam instruções ou referências. | Também aparece em cada troca de interlocutor, inclusive ao voltar ao Akuma. |
| Falha no catálogo | O chat especializado fica impedido de prosseguir até recuperar o pacote. | A chamada afetada precisa de correção. A pessoa pode escolher outro destinatário para um novo pedido. |
| Busca e ícones | O retrato identifica a conversa inteira. | O retrato identifica cada resposta. A busca encontra participantes, inclusive vários no mesmo chat. |
| Persistência | Par de IDs imutável na conversa e herdado na ramificação. | Destino no envio e autor na execução. O histórico herdado conserva os autores. |
| Complexidade | Menor na interface, fila e retomada. | Maior na fila, respostas vinculadas, histórico, memória e troca de sessão. |
| Evolução | Boa para canais dedicados. | Boa para colaboração sequencial e futuras chamadas entre especialistas. |

**Critério de escolha.** Se a prioridade for preservar sempre o mesmo interlocutor e trabalhar por muitas rodadas seguidas, A é a opção mais simples. Para usar especialistas dentro de conversas já abertas e alternar produção, crítica e síntese, B atende diretamente ao objetivo. Não há necessidade de manter dois sistemas de execução. Em B, a seleção permanece ativa por padrão, com possibilidade de troca. Um bloqueio irrevogável teria de ser uma política adicional se houver demanda real.

## O que o App Server efetivamente entregou

Em Windows com `codex-cli 0.179.0`, o estudo utilizou o App Server local real, o provedor determinístico em loopback do [laboratório de delegação](../../onmyoji-daemon/tools/validate_codex_delegation.py) e o [laboratório de Projetos](../../onmyoji-daemon/tools/validate_codex_projects.py). Os dados, as pastas, os marcadores de papel e as respostas eram sintéticos. A medição comparou o pedido de RPC do Gateway com os blocos recebidos pelo provedor.

| Experimento | Observação |
| --- | --- |
| Alternar Akuma → A → B → Akuma com `thread/resume` | O marcador original permaneceu nos quatro pedidos. Descarregar a thread e aguardar a liberação não resolveu. Reiniciar o processo e retomar a mesma thread também manteve o marcador original. |
| Trocar somente as instruções de um especialista, de V1 para V2 | A retomada conservou V1. Uma ramificação com outra instrução também conservou a original no teste. |
| Usar `collaborationMode.settings.developer_instructions` por turno | Os marcadores foram se acumulando em mensagens de desenvolvedor. Isso cria instruções concorrentes em vez de isolar a chamada. |
| Alterar `baseInstructions` | Mudou o bloco nativo de base e preservou o marcador de desenvolvedor antigo. Substituir as regras nativas comprometeria a composição. |
| Iniciar nova thread e usar `thread/inject_items` com falas visíveis | Cada um dos cinco pedidos continha apenas o marcador de papel esperado. O último recebeu as quatro respostas anteriores e as regras do diretório de teste. |

**Conferência no Gateway.** Como a seleção de especialistas ainda não existe, o teste usou o campo de instruções do projeto para variar o marcador sem mudar de pasta. O Gateway enviou cinco composições sucessivas, mas o provedor recebeu sempre a inicial na mesma thread. Em um segundo ensaio, o laboratório simulou incompatibilidade da versão das ferramentas para acionar o caminho existente de abertura de nova thread. Os cinco marcadores chegaram na ordem correta, os dez registros permaneceram no chat e o repositório reconheceu as cinco respostas como pontos de ramificação.

> [!WARNING]
> Esta constatação também afeta a confiança na troca de instruções de projeto em conversas retomadas. A prévia e o hash do Gateway demonstram o que ele preparou. Para verificar o que chegou ao modelo é preciso inspecionar a entrada do provedor. O ensaio mede transporte de contexto em uma versão local. Qualidade da resposta, latência de produção, Linux, metas, anexos e conversas extensas ainda precisam de validação.

### Como repetir a verificação

1. Usar uma instalação de laboratório em `tmp/` com `CODEX_HOME` próprio, sem credenciais, e o provedor local de teste. Criar um projeto de teste com um marcador constante no `AGENTS.md`.
2. Manter o projeto e a pasta. Mudar apenas o marcador das instruções adicionais entre os envios. Observar `thread/start`, `thread/resume` e os itens de papel `developer` efetivamente recebidos a cada chamada.
3. Repetir abrindo uma thread nova a cada alteração e transferindo apenas as falas públicas anteriores em ordem. Conferir que só existe o marcador de papel atual, que as regras do projeto continuam presentes e que a mensagem atual aparece uma vez.
4. Repetir no runtime de destino sempre que mudar a versão do Codex. Se uma versão futura substituir as instruções de maneira comprovada, poderá ser qualificada para reutilizar a thread durante a troca.

## Como funcionaria a opção por mensagem

### Escolher, trocar e continuar

1. O botão **Especialistas** fica à direita de Projeto no compositor novo e permanece disponível em conversas abertas. Digitar `@` no início de uma palavra abre os mesmos cartões filtrados por nome ou ID, com acesso às categorias e tipos de trabalho. Integrar ao [controle de comandos e skills](../../webui/public/assets/chat-skills.js), respeitando teclado, toque, acentos, Escape, endereços de e-mail e trechos de código.
2. Escolher um cartão pelo `@` ativa o especialista sem trabalho e remove só o trecho da busca. O cursor permanece nesse ponto. Pelo botão **Especialistas**, o cartão abre a escolha de trabalho. **Usar trabalho** acrescenta o prompt ao fim do texto, com quebra de linha quando necessária. **Usar sem trabalho** seleciona o especialista para um pedido livre. O retrato permite escolher o trabalho depois. Cancelar preserva texto e seleção. Digitar, colar ou receber uma menção não autoriza uma chamada.
3. O botão recebe o retrato. A dica do botão e o nome acessível identificam o especialista e o trabalho. Um envio admite um único destinatário. Outra escolha oferece trocar. Remover volta ao Akuma. Preservar texto manual, anexos, voz e skills. Oferecer substituir ou retirar o trecho gerado se ainda estiver intacto. Quando editado, conservar o trecho e avisar para evitar pedidos contraditórios.
4. Manter o especialista e o trabalho daquela conversa até a pessoa remover ou trocar. Nunca inserir o prompt automaticamente a cada mensagem. Guardar a escolha junto ao rascunho, separada por conta e conversa ou projeto.
5. Para retomar uma decisão, indicar a proposta e os insumos pertinentes. Se outra sessão assumir, reapresentar a solicitação original, as entradas relevantes e a resposta da pessoa, como prevê o BigHeads para `needs_creator`. Um “sim” solto não deve ser interpretado como aprovação de uma proposta anterior de outro agente.

Para formulários e perguntas interativas, o servidor obtém o destinatário da mensagem de origem. Se o trabalho tiver mudado desde o pedido de aprovação, revalidar a proposta e o alcance da autorização antes de agir. Uma alteração que muda os efeitos exige nova decisão.

### Autoria, recuperação e fila

- Enviar `specialist_id` para chamar o especialista e incluir `work_id` apenas quando houver um trabalho selecionado. Uma continuação informa o ID da resposta de origem, validado na mesma conversa e conta. O servidor resolve o par e rejeita divergências. Ausência de seleção em envio comum chama o Shikigami. Incluir o destino e a continuação na identidade de cada tentativa de envio.
- Gravar a escolha no contexto de entrada e o autor efetivo na execução. Projetar nome usado, ID, trabalho e versão informativa nas mensagens. Usar o retrato atual pelo ID, com iniciais se indisponível. Não guardar cópias executáveis antigas. Manter `role=assistant` e diferenciar as autorias em parciais, resposta final, log, mídia, exportação e ramificação. Uma falha de infraestrutura deve ser identificada como tal.
- Exibir **Para [especialista]** no pedido e na fila. Na resposta, substituir o nome e retrato do Akuma pelos do especialista. Na lista, filtrar por quem participou com consulta antes da paginação. Manter o ícone do projeto ou da conversa. O retrato aparece no compositor e nas respostas do respectivo autor.
- O [Gateway agrupa envios compatíveis](../../onmyoji-daemon/src/onmyoji_daemon/web_conversations/repository.py). Separar cada chamada especializada, inclusive duas consecutivas para o mesmo trabalho. Ao editar a fila, preservar o rascunho de outro destinatário separadamente. **Direcionar** só pode acrescentar dados ao mesmo turno e trabalho, após nova verificação no despacho. Troca de papel inicia outra execução.
- Se o pacote desaparecer ou ficar ambíguo, manter o pedido e mostrar o motivo. Pausar a fila afetada para preservar a ordem e oferecer **Tentar novamente**, **Editar** e **Descartar**. Nenhum outro agente assume silenciosamente. Desativar o recurso impede chamadas especializadas futuras e conserva o histórico.
- A meta possui destinatário próprio, confirmado ao iniciá-la. As continuações automáticas e os direcionamentos mantêm o papel da ativação. Uma retomada pelo Gateway revalida os arquivos. Para trocar de agente, pausar a meta e iniciar outra chamada. Manter o controle de pausa e o cancelamento disponíveis mesmo se o pacote falhar.

## Pilha de instruções e continuidade

O [compositor](../../onmyoji-daemon/src/onmyoji_daemon/instructions.py) injeta hoje a identidade do Shikigami. O [modelo de instruções da instância](../../shikigami-template/instructions.md) reúne tom, humor e figurinhas com orientações sobre leitura, autonomia e ambiente. Excluir o arquivo inteiro sem separar suas responsabilidades poderia retirar regras necessárias ao trabalho.

| Composição | Chamada comum | Chamada especializada |
| --- | --- | --- |
| Operação do Onmyōji, políticas, ferramentas e instruções locais compartilhadas | Preservar | Preservar |
| Nome, personalidade, estilo social e instruções particulares do Akuma | Incluir | Omitir |
| Projeto, diretório, regras do repositório e instruções da conversa | Preservar | Preservar e sinalizar conflitos |
| Identidade profissional, método, referências e critérios do trabalho | Ausentes | `specialist.md` integral, ID exato do trabalho e base absoluta do pacote |
| Contrato de entrega Web, aprovações e Tarefas aplicáveis | Preservar | Preservar |

Separar explicitamente as orientações operacionais locais em uma fonte compartilhada. O arquivo particular continua integral nas chamadas comuns. A migração exige revisar as instruções locais, sem deduzir personalidade por títulos ou expressões regulares. Mostrar na prévia os blocos efetivos de cada destinatário e validar o tamanho da composição final. Restrições técnicas permanecem no Gateway. Um conflito substantivo interrompe a etapa afetada e deve identificar as orientações incompatíveis.

O prompt padrão é texto de usuário editável. A linguagem natural do BigHeads convive com o formato de transporte da Web. Evitar que a [memória automática](../../onmyoji-daemon/src/onmyoji_daemon/mcp/memory/learning_queue.py) transforme o prompt, a personalidade ou as regras profissionais em preferências gerais da pessoa. Enquanto a origem dos trechos não for distinguível, excluir chamadas especializadas do aprendizado automático, inclusive como contexto de extração. Preservar ensino explícito e consultas autorizadas conforme o modo de memória.

### Sessões internas

Reutilizar a sessão enquanto papel, trabalho, instruções efetivas e permissões continuarem compatíveis. Ao mudar o contrato, abrir uma sessão nova para a mesma conversa Web. Na volta ao Akuma, incluir também o que ocorreu durante a participação dos especialistas. Manter o vínculo com sessões anteriores para ramificação, recuperação e descarte. Evitar alternar entre sessões antigas que desconhecem as decisões mais recentes.

Antes de iniciar ou retomar uma execução, resolver o pacote vigente inclusive para mensagens em fila. Uma atualização com os mesmos IDs também deve alcançar chats existentes. Reler referências aplicáveis, inclusive de pastas irmãs. A versão declarada do pacote pode continuar igual após uma edição. Mudanças nas referências relevantes devem invalidar o contexto reutilizável. Separar a atualização puramente visual do retrato da troca de instruções. Nunca promover o histórico a instruções de desenvolvedor.

O [mecanismo atual de transferência](../../onmyoji-daemon/src/onmyoji_daemon/web_conversations/outbound.py) considera até 40 mensagens, 8.000 caracteres por mensagem e 60.000 bytes no total. Transfere texto e papel básico. Uma conversa longa pode perder parte do contexto disponível ao modelo, embora permaneça íntegra na tela. Antes da entrega, acrescentar autoria, decisões relevantes, resposta de origem, referências aos anexos recuperáveis e resumo dos blocos essenciais. Indicar lacunas e recuperar o original antes de decidir. Respeitar isolamento de memória e não transportar credenciais, tokens, raciocínio interno ou resultados privados de ferramentas.

## Evolução e critérios para decidir

1. **Validar o mecanismo de sessão primeiro.** Repetir a sequência de papéis e atualização no Windows e Linux, com e sem projeto, incluindo reinício, compactação, metas e ramificação. Medir tempo até a primeira resposta e volume de contexto transferido. A conversa visível deve permanecer única.
2. **Validar continuidade e atribuição.** Testar duas abas, fila com destinos distintos, perda de resposta HTTP, cancelamento, edição, resposta a formulário e retomada depois de outra chamada. Verificar anexos, áudio, autoria na exportação e ausência de aprendizado indevido. Uma atualização de catálogo não deve reescrever rascunhos nem alterar o histórico de autoria.
3. **Conferir a experiência.** Comparar uma entrevista longa com o mesmo especialista e um fluxo de vários especialistas. Testar a seleção com `@`, o botão, acessibilidade, largura de 320 px e a remoção sem perda de texto. Verificar que a pessoa sempre sabe quem responderá.
4. **Considerar delegação MCP em etapa própria.** O BigHeads já oferece `call_specialist` em `scripts/call-specialist.py`. A chamada manual muda o autor da resposta. Uma delegação deixa o autor principal responsável e entrega o resultado do especialista como insumo identificado. Exigir contexto mínimo autorizado, controle de profundidade e ciclos, limites de tempo e custo, cancelamento e rastreabilidade. Propagar restrições e devolver decisões à pessoa. A ferramenta não recebe autorização geral para publicar, editar ou chamar outros agentes.

O ganho principal de B é reunir as decisões em um lugar. O custo principal é reconstruir contexto quando o responsável muda. O ensaio confirma um caminho técnico para essa troca. A decisão de implementação deve considerar a fidelidade da transferência em conversas longas e o custo medido no runtime de destino.
