# Lista de tarefas

**Status:** concepção definida para a primeira entrega

**Data:** 2026-12-10

## Objetivo

Explorar uma área de tarefas no Onmyōji para registrar, organizar e acompanhar tanto o trabalho do usuário quanto o trabalho delegado ao agente. O Todoist é a referência funcional inicial. O item **Tarefas** fica no menu logo abaixo de **Conversas** e acima de **Notas**.

## Funcionalidades de referência no Todoist

- **Captura.** A Adição rápida aceita datas, horários e recorrência em linguagem natural. A Entrada recebe tarefas que ainda não foram organizadas em um projeto. [Adição rápida](https://www.todoist.com/pt-BR/help/todoist/features/use-task-quick-add-in-todoist-va4Lhpzz) · [Entrada](https://www.todoist.com/pt-BR/help/todoist/get-started/use-the-inbox-in-todoist-HwHvYErS)
- **Organização.** Tarefas podem ter descrição, prioridade e etiquetas. Projetos e seções agrupam o trabalho, e subtarefas dividem uma tarefa maior em passos. [Recursos do Todoist](https://www.todoist.com/pt-BR/features)
- **Planejamento.** Datas de execução, prazos, lembretes e recorrência ajudam a planejar tarefas. As visões **Hoje** e **Em breve** mostram o trabalho programado, e filtros salvos reúnem tarefas que atendem aos critérios escolhidos. [Recursos do Todoist](https://www.todoist.com/pt-BR/features) · [Adição rápida](https://www.todoist.com/pt-BR/help/todoist/features/use-task-quick-add-in-todoist-va4Lhpzz)
- **Visualização.** Há layouts de lista, painel, calendário e tabela. [Central de ajuda do Todoist](https://www.todoist.com/pt-BR/help/todoist/features)
- **Colaboração e acompanhamento.** Projetos compartilhados permitem atribuir tarefas. As tarefas podem receber comentários e anexos, e há consulta às tarefas concluídas. [Adição rápida](https://www.todoist.com/pt-BR/help/todoist/features/use-task-quick-add-in-todoist-va4Lhpzz) · [Central de ajuda do Todoist](https://www.todoist.com/pt-BR/help/todoist/features)

## Fluxo inicial do Onmyōji

1. **Capturar.** Adicionar uma tarefa informando apenas o título. A descrição e a data são opcionais. A captura usa **Usuário** como responsável e prioridade **4** quando esses campos não forem preenchidos. Ao criar sem escolher uma pasta, a tarefa é criada na **Inbox**.
2. **Organizar.** Mover uma tarefa entre pastas e adicionar ou remover tags. Uma tarefa pode ser agendada enquanto está na **Inbox**. As visões por data mostram a mesma tarefa em qualquer pasta.
3. **Agendar.** Definir uma data única ou uma regra de recorrência. Para tarefas delegadas, o agendador inicia a execução automaticamente na data atual da tarefa. A régua de datas permite ver as tarefas de hoje, de outro dia ou de um período com vários dias. É possível reagendar ou remover a data sem mudar a pasta da tarefa.
4. **Concluir.** Marcar a tarefa como concluída diretamente da lista de tarefas da pasta ou da visão por data. Uma tarefa de data única fica disponível em **Concluídas** e pode ser reaberta. A tarefa recorrente apresenta a conclusão no histórico e segue com sua próxima data.

Por exemplo, o usuário cria **Revisar orçamento** na **Inbox**, move para a pasta **Financeiro** e agenda para sexta-feira. Ao selecionar a sexta-feira na régua, a tarefa aparece na lista. Ao concluí-la, o usuário ainda pode consultá-la em **Concluídas**.

## Visualização de tarefas por período

Uma única tela de Tarefas reúne a consulta de hoje e dos próximos dias. No cabeçalho, uma régua horizontal e rolável apresenta os dias em sequência. Ao entrar, a régua mostra o dia atual selecionado e dias vizinhos disponíveis para seleção.

- **Selecionar um dia.** Um clique ou toque simples seleciona apenas aquela data e redefine o início da seleção.
- **Selecionar um período.** Selecione o primeiro dia, role a régua até encontrar a outra data e mantenha o clique ou toque sobre ela. Esse gesto oferece a ação **Até esta data**, que seleciona o intervalo incluindo as duas datas. Rolar a régua preserva o primeiro dia selecionado. A seleção estendida também deve ter uma ação equivalente por teclado.
- **Consultar as tarefas.** A lista se atualiza com as tarefas agendadas para os dias selecionados. Os controles de filtro, agrupamento e ordenação continuam valendo quando o período muda. O filtro determina quais tarefas aparecem. O agrupamento reúne as tarefas por um critério, e a ordenação define sua sequência. A seleção muda a visualização, preservando as datas das tarefas.

Por exemplo, selecione terça-feira e pressione sexta-feira até aparecer **Até esta data**. A lista passa a mostrar as tarefas de terça a sexta, inclusive. É possível filtrar pelo responsável **Agente**, agrupar por **Pasta** e ordenar por **Prioridade**.

Ao selecionar somente **Hoje**, as tarefas abertas com data anterior aparecem no grupo **Atrasadas**. A consulta **Sem data** mostra tarefas sem data de execução. A visualização por pasta mostra suas tarefas abertas, com ou sem data. **Concluídas** reúne as tarefas que permanecem concluídas. O histórico de recorrências fica no detalhe da própria tarefa, mesmo que ela já tenha uma nova data.

Os filtros podem combinar pasta, Projeto, tag, responsável, prioridade e estado. A lista pode ser agrupada por data, pasta, Projeto, responsável ou prioridade. A ordenação pode usar data e hora, prioridade ou título. Por padrão, a visualização por período agrupa por data e ordena por horário e depois prioridade. As tarefas sem hora explícita aparecem antes das tarefas com hora definida no mesmo grupo.

As visões temporais, os filtros, o agrupamento e a ordenação do Todoist servem de referência funcional. [Hoje](https://www.todoist.com/pt-BR/help/todoist/get-started/plan-your-day-with-the-today-view-UVUXaiSs) · [Em breve](https://www.todoist.com/pt-BR/help/todoist/get-started/plan-your-week-with-the-upcoming-view-OKOg1mR8) · [Agrupamento e ordenação](https://www.todoist.com/pt-BR/help/todoist/features/sort-or-group-tasks-in-todoist-WFWD0hrb)

## Criação rápida

O campo de criação rápida reconhece datas e recorrências em linguagem natural, em português e em inglês, independentemente do idioma da interface. A data ou a regra pode ser digitada ou ditada. Por exemplo, **toda terça às 9h** e **every Tuesday at 9 am** expressam a mesma regra.

No próprio campo, o usuário pode preencher os vínculos da tarefa por prefixos:

- **Projeto (`#`).** Selecionar um Projeto existente como contexto de trabalho. No compositor de Conversas, o Projeto é escolhido pelo seletor de Projeto. [Guia de Conversas](../webui/docs/ui-guide.md)
- **Pasta (`\`).** Indicar a pasta por um caminho com contrabarras, como `\Trabalho\Financeiro`. Cada contrabarra separa um nível de pasta. A tarefa fica na pasta indicada pelo caminho completo. Sem indicar pasta, a tarefa vai para a **Inbox**.
- **Tag (`@`).** Selecionar uma tag existente ou criar uma nova enquanto se digita.
- **Responsável (`+`).** Escolher **Usuário** ou **Agente**, com especialistas previstos para uma etapa futura.

## Campos da tarefa e instruções

A tarefa tem título, responsável e prioridade de 1 a 4, com **1** como a mais alta e **4** como a padrão. Os responsáveis iniciais são **Usuário** e **Agente**. A tarefa pode ter data única ou regra de recorrência e pode ser vinculada a um Projeto.

A tela de edição apresenta as instruções em dois blocos:

- **Instruções de execução.** Explicam como o agente deve trabalhar. Podem indicar Skills a usar, arquivos a consultar e etapas a seguir.
- **Regras de aceite.** Definem o que o agente deve verificar para confirmar que o trabalho foi concluído, incluindo a validação pelo usuário quando ela for exigida.

Ao iniciar a execução, o sistema reúne as duas partes, com seus títulos, em um único bloco no prompt do agente.

## Organização, Projetos e delegação

A área de Tarefas pertence à instância. Toda tarefa pertence a uma **pasta** e pode ser movida para outra. A instância tem uma pasta inicial chamada **Inbox**, protegida contra exclusão. Qualquer tarefa criada sem pasta explícita fica na **Inbox**.

Ao excluir uma pasta, a confirmação informa que as tarefas dela e de suas subpastas serão movidas para a **Inbox**. A exclusão remove as pastas e preserva as tarefas, suas datas, tags, vínculos e históricos.

As **tags** servem à organização do usuário. Uma tarefa pode ter várias tags ou nenhuma. O usuário pode adicionar e remover tags e localizar tarefas com a mesma tag em pastas diferentes.

O usuário também pode selecionar um **Projeto** existente do Onmyōji para indicar o contexto em que o trabalho será feito. A tarefa permanece na pasta escolhida para organizá-la.

Uma tarefa pode ser para o próprio usuário ou ser delegada ao agente. Outros tipos de responsável, como especialistas, ficam para uma etapa futura. Para uma tarefa delegada vinculada a um Projeto, o vínculo identifica o contexto em que o responsável deve trabalhar.

Por exemplo, **Revisar orçamento** pode ficar na pasta **Financeiro**, estar vinculada ao Projeto **Expansão** e ser delegada ao agente.

## Execução automática de tarefas delegadas

A data atual da tarefa dispara a execução automática quando o trabalho foi delegado ao agente. A integração usa o agendador do daemon para o disparo correspondente à data atual. A área de Tarefas calcula o próximo disparo de uma tarefa recorrente após a baixa. [Agendador do Onmyōji](../docs/eventos-agendamentos.md)

Uma tarefa recorrente mantém a mesma identidade. Enquanto estiver aberta, inclusive se estiver atrasada ou aguardando validação, ela mantém sua data atual, salvo se o usuário mudar a data explicitamente. Datas intermediárias passam sem gerar outra tarefa, outra execução ou uma fila de ocorrências. A baixa registra a conclusão no histórico e aplica a regra de recorrência a partir da data em que o trabalho foi realmente concluído. A mesma tarefa volta a ficar aberta na primeira data seguinte prevista pela regra.

Por exemplo, uma tarefa de **toda terça-feira às 9h** executa na primeira terça. Se continuar aberta na terça seguinte, segue atrasada. Se for concluída na quarta, a mesma tarefa é reagendada para a primeira terça depois dessa quarta, às 9h.

Uma tarefa delegada sem data fica disponível para início manual pela ação **Executar agora**. A ação também fica disponível para uma nova tentativa após uma falha confirmada. Uma execução em andamento ou com resultado incerto precisa ser resolvida antes de outra tentativa.

Nas configurações da área de Tarefas, o usuário pode alterar o horário padrão de execução. Para uma tarefa delegada com data ou recorrência e sem horário explícito, o agendador usa esse horário padrão. O valor padrão é **06h00**, no fuso horário da instância.

## Adiamento

A ação **Adiar** (*postpone*) muda a data atual da mesma tarefa e preserva sua regra de recorrência. Se a tarefa estiver delegada, a data escolhida substitui o disparo pendente no agendador. Depois da baixa, a próxima data é calculada pela regra de recorrência a partir da data efetiva de conclusão.

Por exemplo, uma tarefa de **toda terça-feira** é adiada para uma sexta-feira daqui a três semanas.

- Se continuar aberta até a nova data, a tarefa delegada será executada naquela sexta. Se a baixa for dada na sexta, a mesma tarefa será reagendada para a terça seguinte.
- Se o usuário der baixa hoje, antes da sexta adiada, o disparo daquela sexta é cancelado. A regra calcula a próxima terça a partir de hoje, quando a tarefa foi concluída.

## Acompanhamento e estados de execução

O detalhe da tarefa oferece **Acompanhamento** para ver o estado, o resultado e o link da conversa de cada execução, e **Histórico de conclusões** para consultar as baixas da mais recente para a mais antiga. Cada nova execução abre uma conversa com o contexto do Projeto vinculado, quando houver. Se o agente pedir informação ou validação, o usuário pode abrir a conversa daquela execução e responder ali.

A tarefa informa o que foi delegado. Cada execução registra seu andamento e seu resultado no histórico da mesma tarefa. Na tarefa recorrente, a próxima data só é programada após a baixa.

- **Agendada.** Tem data e hora definidas e aguarda o início.
- **Em execução.** O agente está realizando a tarefa.
- **Aguardando o usuário.** O trabalho depende de uma informação, decisão ou validação do usuário.
- **Finalizada.** A execução terminou com sucesso e seu resultado fica disponível na tarefa. A tarefa pode continuar aberta para validação.
- **Falhou.** A execução terminou com erro e apresenta o motivo, quando conhecido.
- **Resultado incerto.** O sistema perdeu a confirmação do resultado e precisa verificar o que aconteceu antes de repetir a execução. [Regras de retomada do agendador](../docs/eventos-agendamentos.md#agendamentos)

Depois de verificar as regras de aceite, o agente dá baixa explicitamente pelo MCP de Tarefas, conforme as instruções. Entregar um resultado ou terminar a execução com sucesso, por si só, mantém o estado da tarefa. Se as instruções pedirem validação, o responsável deixa a tarefa aberta, aguardando o usuário. Em uma tarefa recorrente, essa baixa dispara o cálculo da próxima data da mesma tarefa.

## Histórico de conclusões

Ao pedir a baixa pelo MCP de Tarefas, o agente deve informar o campo `summary`, um texto curto e não vazio que descreve as ações realizadas para concluir o trabalho. Uma chamada sem resumo não dá baixa na tarefa. O limite é de **300 caracteres**.

Cada baixa confirmada acrescenta à própria tarefa um registro datado com o resumo daquela conclusão. Em uma tarefa recorrente, os resumos ficam acumulados na mesma tarefa conforme ela é concluída e reagendada. O histórico de conclusões reúne somente as baixas confirmadas. Os estados, as tentativas e os erros de execução são registrados no acompanhamento da execução.

## Persistência e integração

Os dados de Tarefas ficam em um SQLite próprio por instância, em `state/daemon/services/tasks/tasks.sqlite3`. A área de Tarefas mantém a data vigente e a regra de recorrência. O agendador recebe o disparo da data vigente da tarefa delegada. Adiar substitui o disparo pendente. Na baixa, o serviço registra a conclusão e a próxima data da mesma tarefa ou encerra seu agendamento quando ela for de data única. Repetir o registro da mesma baixa deve preservar o histórico e a data já calculada.

## Escopo da primeira entrega

A primeira entrega cobre o fluxo completo do usuário e do agente. Inclui criação e edição, Inbox, pastas e tags, prioridades, vínculo a Projeto e criação rápida com datas e recorrências digitadas ou ditadas em português e inglês. A régua de datas, as visualizações e os controles descritos neste rascunho fazem parte da consulta.

Inclui também execução manual e agendada pelo agente, adiamento, recorrência a partir da baixa, acompanhamento na conversa da execução e baixa pelo MCP com resumo obrigatório. Especialistas ficam para uma entrega posterior.
