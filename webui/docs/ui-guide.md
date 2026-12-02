# Guia da interface Web

## Campos e formulários

- Use `disabled` nos campos que a pessoa não pode editar. Isso inclui valores derivados automaticamente e campos que dependem de uma validação anterior. Habilite o controle assim que a edição ficar disponível.
- Mantenha as dependências na ordem em que serão usadas. Deixe a ação de validação junto aos dados que ela verifica e habilite a próxima etapa após a confirmação do servidor.
- Campos desabilitados ficam fora da submissão. O servidor deve recuperar valores protegidos da configuração ou do cofre. Para indicar que uma credencial já existe, use uma máscara fixa em um campo desabilitado, com o valor real mantido no servidor.

## Painéis e ações

- Alinhe à direita, por padrão, os botões do rodapé dos painéis e dos diálogos. Preserve esse alinhamento em telas estreitas e deixe os botões quebrarem em mais de uma linha quando necessário.
- Use as ações AJAX do portal. Mostre o andamento durante a requisição e atualize os blocos afetados pela resposta.
- Mostre avisos, erros e resultados de ações por meio das notificações do portal. Use o diálogo para escolhas ou confirmações que exigem uma decisão antes de continuar.
