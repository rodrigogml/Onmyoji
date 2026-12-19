# Tarefas

Cada instância mantém uma lista de tarefas pessoais e delegadas. Pastas e tags organizam a lista. O Projeto vinculado fornece o workspace, as instruções e as preferências de execução da conversa. A pasta **Inbox** recebe tarefas sem pasta escolhida. A exclusão de uma pasta move para a Inbox as tarefas da pasta e de toda a sua subárvore.

## Uso no painel

Abra **Tarefas** logo abaixo de **Conversas**. Para criar, basta informar o título. **Usuário** e prioridade **4** são os padrões. Pela régua, escolha um dia ou mantenha o clique ou toque sobre o outro extremo até aparecer **Até esta data**. Pelo teclado, navegue com as setas e use **Shift+Enter** para abrir a mesma ação.

A criação rápida mostra uma prévia editável. Aceita datas como **amanhã**, **em 3 dias**, **15 de dezembro**, **2027-01-15**, **tomorrow** e **January 15, 2027**. Recorrências incluem **todo dia**, **toda terça às 9h**, **todo mês dia 15** e **every year on February 29**. O formato numérico com barras pede revisão quando as duas ordens de dia e mês forem possíveis. Datas inexistentes, como dia 31 em um mês de 30 dias, são puladas no cálculo da próxima recorrência.

Use `#Projeto`, `\Pasta\Subpasta`, `@tag` e `+Agente` na criação rápida. Nomes com espaços podem ir entre aspas depois do prefixo. O botão de ditado grava no navegador e usa o perfil selecionado em **EccoVox › Gateway › Web**. O texto transcrito passa pela mesma prévia.

## Execução e conclusão

Tarefas delegadas com data futura usam o agendador. O fuso IANA da instância e a hora padrão de **06h00** podem ser ajustados em **Configurações**. Ao cadastrar ou editar uma data cujo horário efetivo já passou, o usuário escolhe entre **Executar agora** e **Adiar**. Disparos já armados podem ser recuperados após uma parada. A tentativa requer o Gateway de execução com Conversas Web e App Server habilitados.

Cada tentativa tem uma conversa e pode pedir informações ali. O MCP interno oferece `tasks.await_user` para registrar a espera e `tasks.complete` para apresentar a baixa. A ferramenta de baixa exige um `summary` de 1 a 300 caracteres. Com validação obrigatória, a baixa depende da confirmação na tarefa. A mesma solicitação de baixa pode ser repetida com segurança. Uma recorrência mantém a data atual até a baixa e usa o dia local da conclusão para calcular a próxima data.

Em **Acompanhamento**, abra a conversa para ver o resultado e responder ao agente. Um resultado incerto bloqueia novas tentativas. A ação **Registrar resultado verificado** permite registrar o desfecho após conferir a conversa. Somente o resultado de falha libera uma nova tentativa pela ação **Executar agora**.

## Persistência e operação

O daemon guarda tarefas, configurações, tentativas e histórico em `state/daemon/services/tasks/tasks.sqlite3`. O Gateway reconcilia a intenção de disparo com os TOMLs gerenciados `onmyoji-tasks-*.toml` em `state/daemon/services/tasks/schedules/`. Na primeira reconciliação, o Gateway publica os disparos ativos e remove as cópias gerenciadas do diretório legado em `configs/`. O identificador do disparo permite repetir sua admissão após uma falha de transporte sem abrir outra conversa. O estado da tentativa é observado na fila Web existente e o resultado fica na tarefa mesmo depois da conclusão.

Para diagnosticar um disparo, confira **Serviços > Eventos e agendamentos** e o **Acompanhamento** da tarefa. Se o disparo for aceito pelo agendador e a conversa falhar por Projeto arquivado ou workspace indisponível, corrija o vínculo e solicite outra tentativa. [Eventos e agendamentos](../../docs/eventos-agendamentos.md)
