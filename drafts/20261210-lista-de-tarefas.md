# Lista de tarefas

**Status:** rascunho de concepção

**Data:** 2026-12-10

## Objetivo

Explorar uma área de tarefas no Onmyōji para registrar, organizar e acompanhar tanto o trabalho do usuário quanto o trabalho delegado ao agente. O Todoist é a referência funcional inicial. O item **Tarefas** fica no menu logo abaixo de **Conversas** e acima de **Notas**. O escopo da primeira entrega ainda será definido.

## Funcionalidades de referência no Todoist

- **Captura.** A Adição rápida aceita datas, horários e recorrência em linguagem natural. A Entrada recebe tarefas que ainda não foram organizadas em um projeto. [Adição rápida](https://www.todoist.com/pt-BR/help/todoist/features/use-task-quick-add-in-todoist-va4Lhpzz) · [Entrada](https://www.todoist.com/pt-BR/help/todoist/get-started/use-the-inbox-in-todoist-HwHvYErS)
- **Organização.** Tarefas podem ter descrição, prioridade e etiquetas. Projetos e seções agrupam o trabalho, e subtarefas dividem uma tarefa maior em passos. [Recursos do Todoist](https://www.todoist.com/pt-BR/features)
- **Planejamento.** Datas de execução, prazos, lembretes e recorrência ajudam a planejar tarefas. As visões **Hoje** e **Em breve** mostram o trabalho programado, e filtros salvos reúnem tarefas que atendem aos critérios escolhidos. [Recursos do Todoist](https://www.todoist.com/pt-BR/features) · [Adição rápida](https://www.todoist.com/pt-BR/help/todoist/features/use-task-quick-add-in-todoist-va4Lhpzz)
- **Visualização.** Há layouts de lista, painel, calendário e tabela. [Central de ajuda do Todoist](https://www.todoist.com/pt-BR/help/todoist/features)
- **Colaboração e acompanhamento.** Projetos compartilhados permitem atribuir tarefas. As tarefas podem receber comentários e anexos, e há consulta às tarefas concluídas. [Adição rápida](https://www.todoist.com/pt-BR/help/todoist/features/use-task-quick-add-in-todoist-va4Lhpzz) · [Central de ajuda do Todoist](https://www.todoist.com/pt-BR/help/todoist/features)

## Fluxo inicial proposto para o Onmyōji

1. **Capturar.** Adicionar uma tarefa informando apenas o título. A descrição e a data são opcionais. Ao criar sem escolher uma pasta, a tarefa é criada na **Inbox**.
2. **Organizar.** Mover uma tarefa entre pastas e adicionar ou remover tags. Uma tarefa pode ser agendada enquanto está na **Inbox**. As visões por data mostram a mesma tarefa em qualquer pasta.
3. **Agendar.** Definir uma data única ou uma regra de recorrência. Para tarefas delegadas, o agendador inicia a execução automaticamente na data atual da tarefa. A régua de datas permite ver as tarefas de hoje, de outro dia ou de um período com vários dias. É possível reagendar ou remover a data sem mudar a pasta da tarefa.
4. **Concluir.** Marcar a tarefa como concluída diretamente da lista de tarefas da pasta ou da visão por data. Ela fica disponível em **Concluídas**, com a data da conclusão, e pode ser reaberta.

Por exemplo, o usuário cria **Revisar orçamento** na **Inbox**, move para a pasta **Financeiro** e agenda para sexta-feira. Ao selecionar a sexta-feira na régua, a tarefa aparece na lista. Ao concluí-la, o usuário ainda pode consultá-la em **Concluídas**.

## Visualização de tarefas por período

Uma única tela de Tarefas reúne a consulta de hoje e dos próximos dias. No cabeçalho, uma régua horizontal e rolável apresenta os dias em sequência. Ao entrar, a régua mostra o dia atual selecionado e dias vizinhos disponíveis para seleção.

- **Selecionar um dia.** Um clique ou toque simples seleciona apenas aquela data e redefine o início da seleção.
- **Selecionar um período.** Selecione o primeiro dia, role a régua até encontrar a outra data e mantenha o clique ou toque sobre ela. Esse gesto oferece a ação **Até esta data**, que seleciona o intervalo incluindo as duas datas. Rolar a régua preserva o primeiro dia selecionado. A seleção estendida também deve ter uma ação equivalente por teclado.
- **Consultar as tarefas.** A lista se atualiza com as tarefas agendadas para os dias selecionados. Os controles de filtro, agrupamento e ordenação continuam valendo quando o período muda. O filtro determina quais tarefas aparecem. O agrupamento reúne as tarefas por um critério, e a ordenação define sua sequência. A seleção muda a visualização, preservando as datas das tarefas.

Por exemplo, selecione terça-feira e pressione sexta-feira até aparecer **Até esta data**. A lista passa a mostrar as tarefas de terça a sexta, inclusive. É possível filtrar pelo responsável **Agente**, agrupar por **Pasta** e ordenar por **Prioridade**.

As visões temporais, os filtros, o agrupamento e a ordenação do Todoist servem de referência funcional. [Hoje](https://www.todoist.com/pt-BR/help/todoist/get-started/plan-your-day-with-the-today-view-UVUXaiSs) · [Em breve](https://www.todoist.com/pt-BR/help/todoist/get-started/plan-your-week-with-the-upcoming-view-OKOg1mR8) · [Agrupamento e ordenação](https://www.todoist.com/pt-BR/help/todoist/features/sort-or-group-tasks-in-todoist-WFWD0hrb)

## Criação rápida

O campo de criação rápida reconhece datas e recorrências em linguagem natural, em português e em inglês, independentemente do idioma da interface. A data ou a regra pode ser digitada ou ditada. Por exemplo, **toda terça às 9h** e **every Tuesday at 9 am** expressam a mesma regra.

No próprio campo, o usuário pode preencher os vínculos da tarefa por prefixos:

- **Projeto (`#`).** Selecionar um Projeto existente como contexto de trabalho. No compositor de Conversas, o Projeto é escolhido pelo seletor de Projeto. [Guia de Conversas](../webui/docs/ui-guide.md)
- **Pasta (`\`).** Indicar a pasta por um caminho com contrabarras, como `\Trabalho\Financeiro`. Cada contrabarra separa um nível de pasta. A tarefa fica na pasta indicada pelo caminho completo. Sem indicar pasta, a tarefa vai para a **Inbox**.
- **Tag (`@`).** Selecionar uma tag existente ou criar uma nova enquanto se digita.
- **Responsável (`+`).** Prefixo proposto para escolher **Usuário** ou **Agente**, com especialistas previstos para uma etapa futura.

## Campos da tarefa e instruções

A tarefa tem título, responsável e prioridade de 1 a 4. Os responsáveis iniciais são **Usuário** e **Agente**. A tarefa pode ter data única ou regra de recorrência e pode ser vinculada a um Projeto.

A tela de edição apresenta as instruções em dois blocos:

- **Instruções de execução.** Explicam como o agente deve trabalhar. Podem indicar Skills a usar, arquivos a consultar e etapas a seguir.
- **Regras de aceite.** Definem o que o agente deve verificar para confirmar que o trabalho foi concluído, incluindo a validação pelo usuário quando ela for exigida.

Ao iniciar a execução, o sistema reúne as duas partes, com seus títulos, em um único bloco no prompt do agente.

## Organização, Projetos e delegação

A área de Tarefas pertence à instância. Toda tarefa pertence a uma **pasta** e pode ser movida para outra. A instância tem uma pasta inicial chamada **Inbox**, protegida contra exclusão. Qualquer tarefa criada sem pasta explícita fica na **Inbox**.

As **tags** servem à organização do usuário. Uma tarefa pode ter várias tags ou nenhuma. O usuário pode adicionar e remover tags e localizar tarefas com a mesma tag em pastas diferentes.

O usuário também pode selecionar um **Projeto** existente do Onmyōji para indicar o contexto em que o trabalho será feito. A tarefa permanece na pasta escolhida para organizá-la.

Uma tarefa pode ser para o próprio usuário ou ser delegada ao agente. Outros tipos de responsável, como especialistas, ficam para uma etapa futura. Para uma tarefa delegada vinculada a um Projeto, o vínculo identifica o contexto em que o responsável deve trabalhar. As demais regras de delegação e acompanhamento serão detalhadas depois.

Por exemplo, **Revisar orçamento** pode ficar na pasta **Financeiro**, estar vinculada ao Projeto **Expansão** e ser delegada ao agente.

## Execução automática de tarefas delegadas

A data atual da tarefa dispara a execução automática quando o trabalho foi delegado ao agente. A integração usa o agendador do daemon para o disparo correspondente à data atual. A área de Tarefas calcula o próximo disparo de uma tarefa recorrente após a baixa. [Agendador do Onmyōji](../docs/eventos-agendamentos.md)

Uma tarefa recorrente mantém a mesma identidade. Enquanto estiver aberta, inclusive se estiver atrasada ou aguardando validação, ela mantém sua data atual, salvo se o usuário mudar a data explicitamente. Datas intermediárias passam sem gerar outra tarefa, outra execução ou uma fila de ocorrências. A baixa registra a conclusão no histórico e aplica a regra de recorrência a partir da data em que o trabalho foi realmente concluído. A mesma tarefa volta a ficar aberta na primeira data seguinte prevista pela regra.

Por exemplo, uma tarefa de **toda terça-feira às 9h** executa na primeira terça. Se continuar aberta na terça seguinte, segue atrasada. Se for concluída na quarta, a mesma tarefa é reagendada para a primeira terça depois dessa quarta, às 9h.

Nas configurações da área de Tarefas, o usuário pode alterar o horário padrão de execução. Para uma tarefa delegada com data ou recorrência e sem horário explícito, o agendador usa esse horário padrão. O valor inicial proposto é **06h00**.

## Adiamento

A ação **Adiar** (*postpone*) muda a data atual da mesma tarefa e preserva sua regra de recorrência. Se a tarefa estiver delegada, a data escolhida substitui o disparo pendente no agendador. Depois da baixa, a próxima data é calculada pela regra de recorrência a partir da data efetiva de conclusão.

Por exemplo, uma tarefa de **toda terça-feira** é adiada para uma sexta-feira daqui a três semanas.

- Se continuar aberta até a nova data, a tarefa delegada será executada naquela sexta. Se a baixa for dada na sexta, a mesma tarefa será reagendada para a terça seguinte.
- Se o usuário der baixa hoje, antes da sexta adiada, o disparo daquela sexta é cancelado. A regra calcula a próxima terça a partir de hoje, quando a tarefa foi concluída.

## Estados de execução propostos

A tarefa informa o que foi delegado. Cada execução registra seu andamento e seu resultado no histórico da mesma tarefa. Na tarefa recorrente, a próxima data só é programada após a baixa.

- **Agendada.** Tem data e hora definidas e aguarda o início.
- **Em execução.** O agente está realizando a tarefa.
- **Aguardando o usuário.** O trabalho depende de uma informação, decisão ou validação do usuário.
- **Concluída.** A execução terminou com sucesso e seu resultado fica disponível na tarefa.
- **Falhou.** A execução terminou com erro e apresenta o motivo, quando conhecido.
- **Resultado incerto.** O sistema perdeu a confirmação do resultado e precisa verificar o que aconteceu antes de repetir a execução. [Regras de retomada do agendador](../docs/eventos-agendamentos.md#agendamentos)

Depois de verificar as regras de aceite, o agente dá baixa explicitamente pelo MCP de Tarefas, conforme as instruções. Entregar um resultado ou terminar a execução com sucesso, por si só, mantém o estado da tarefa. Se as instruções pedirem validação, o responsável deixa a tarefa aberta, aguardando o usuário. Em uma tarefa recorrente, essa baixa dispara o cálculo da próxima data da mesma tarefa.

## Histórico de conclusões

Ao pedir a baixa pelo MCP de Tarefas, o agente deve informar o campo `summary`, um texto curto e não vazio que descreve as ações realizadas para concluir o trabalho. Uma chamada sem resumo não dá baixa na tarefa. O limite é de **300 caracteres**.

Cada baixa confirmada acrescenta à própria tarefa um registro datado com o resumo daquela conclusão. Em uma tarefa recorrente, os resumos ficam acumulados na mesma tarefa conforme ela é concluída e reagendada. O histórico de conclusões reúne somente as baixas confirmadas. Os estados, as tentativas e os erros de execução são registrados no acompanhamento da execução.

## Pontos em aberto

- **Visualizações e histórico.** Definir onde mostrar tarefas atrasadas ou sem data, confirmar os critérios de filtro, agrupamento e ordenação disponíveis e definir onde consultar os sumários de conclusão, inclusive quando uma tarefa recorrente já tem nova data.
- **Acompanhamento da execução.** Confirmar os estados, distinguir o término da execução da baixa da tarefa e decidir onde o usuário vê o resultado e responde quando o agente pede informação ou validação.
- **Regras operacionais.** Definir a prioridade padrão na captura, como executar uma tarefa delegada sem data e para onde vão as tarefas ao excluir uma pasta que as contém.
- **Primeira entrega.** Definir quais recursos da concepção entram na versão inicial.
