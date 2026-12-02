# Guia da interface Web

## Campos e formulários

- Use `disabled` nos campos que a pessoa não pode editar. Isso inclui valores derivados automaticamente e campos que dependem de uma validação anterior. Habilite o controle assim que a edição ficar disponível.
- Mantenha as dependências na ordem em que serão usadas. Deixe a ação de validação junto aos dados que ela verifica e habilite a próxima etapa após a confirmação do servidor.
- Campos desabilitados ficam fora da submissão. O servidor deve recuperar valores protegidos da configuração ou do cofre. Para indicar que uma credencial já existe, use uma máscara fixa em um campo desabilitado, com o valor real mantido no servidor.

## Painéis e ações

- Alinhe à direita, por padrão, os botões do rodapé dos painéis e dos diálogos. Preserve esse alinhamento em telas estreitas e deixe os botões quebrarem em mais de uma linha quando necessário.
- Use as ações AJAX do portal e atualize os blocos afetados pela resposta.
- Ao carregar uma seção, mostre o indicador no corpo da página e mantenha o menu disponível. Quando um painel carregar ou atualizar dados de forma independente, coloque o indicador dentro do próprio painel. Retire o indicador quando a requisição terminar.
- Durante uma ação, mostre o andamento no controle acionado ou perto do conteúdo alterado. Em tarefas que continuam no servidor, mantenha o estado junto da operação entre as consultas. Anuncie estados transitórios em uma região local com `role="status"`.
- Reserve as notificações do portal para avisos, falhas e resultados de ações. Use o diálogo para escolhas ou confirmações que exigem uma decisão antes de continuar.
