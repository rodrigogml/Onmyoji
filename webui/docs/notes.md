# Notas

Abra **Notas** no menu principal para acessar a biblioteca da instância. **Nova nota** cria uma página no nível principal. Na página aberta, use **Nova subpágina** para criar uma filha e **Renomear ou mover** para reorganizar a árvore. Em telas estreitas, **Voltar à biblioteca** reabre a árvore e a busca.

- **Editar** abre o editor Markdown. **Salvar** grava o texto e as imagens anexadas. Ao sair com alterações pendentes, escolha **Salvar**, **Descartar** ou **Cancelar**. Se outra aba gravar primeiro, **Comparar com a versão atual** permite compor e salvar o resultado.
- Em **Inserir link**, escolha uma nota existente ou digite seu título. Ao abrir um link por título pela primeira vez, o portal procura entre as filhas da nota atual e depois na biblioteca. Se houver várias correspondências, escolha pelo caminho. Se o título ainda não existir, o portal cria uma filha. Abra links com clique na leitura ou `Ctrl`/`⌘` + clique, toque prolongado ou **Abrir link** no editor. O destino mantém o mesmo identificador após renomeações e movimentos.
- **Buscar nas notas** consulta título e conteúdo, inclusive dentro de blocos recolhidos, sem distinguir acentos ou maiúsculas. A busca usa todas as palavras digitadas. Os resultados abrem as páginas pelo caminho mostrado.
- **Histórico** mostra o texto vigente e as versões anteriores por até 120 dias após a substituição. Restaurar um texto diferente gera uma nova versão. Renomear e mover alteram a organização da árvore.
- **Mover para a lixeira** recolhe a nota e suas subpáginas ativas. Em **Lixeira**, restaure uma nota no local original ou escolha um destino disponível. A exclusão definitiva acontece após 30 dias ou por confirmação manual. Uma nota enviada à lixeira separadamente mantém seu prazo próprio.

O editor usa a mesma base de [Arquivos de Skills](skills.md#arquivos). Notas recebe imagens PNG, JPEG, WebP e GIF de até 5 MiB e 20 megapixels. Imagens inseridas no rascunho ficam disponíveis para salvar durante 24 horas.

## Acesso pelo agente

Em **Notas › MCP de Notas**, configure a instância. Ela começa em **Desativado**. **Somente leitura** habilita busca e leitura das notas autorizadas. **Leitura e propostas** encaminha toda edição à revisão. **Permitir gravação direta** permite que o agente atualize uma nota com **Leitura e edição** e revisão desligada, desde que a versão lida ainda esteja vigente.

Na própria nota, **Acesso do agente** oferece **Sem acesso**, **Somente leitura** e **Leitura e edição**. As notas começam sem acesso e com revisão ligada. A autorização vale para cada página e não é herdada pelas subpáginas. Desativar o MCP ou revogar o acesso de uma nota vale também para chamadas de sessões já abertas. As propostas existentes continuam disponíveis no portal.

## Propostas pendentes

Selecione **Propostas pendentes** na nota e abra uma proposta. Compare as linhas removidas e adicionadas e escolha **Aceitar proposta**, **Manter texto vigente**, **Editar resultado** ou **Deixar pendente**. **Aplicar decisões** confirma os trechos escolhidos. A busca e o histórico refletem o resultado gravado.

Se o usuário e o agente alterarem o mesmo trecho, a tela mostra a versão-base junto ao texto vigente e ao proposto. Use **Editar resultado** para compor o texto definitivo, ou mantenha o vigente. Em caso de nova gravação durante a revisão, a tela mantém as escolhas dos trechos iguais e indica que os demais precisam ser conferidos. Quando o texto vigente já contém a sugestão, confirme o trecho para encerrá-lo no fluxo de revisão.

A biblioteca e a nota mostram a quantidade de propostas pendentes. A lista mostra o início do identificador retornado ao agente para distinguir propostas da mesma data e versão. Cada nova edição para revisão abre uma proposta separada, até o limite de dez por nota. Elas permanecem até a revisão humana ou a exclusão definitiva da nota. Na lixeira, a revisão fica suspensa e volta a ficar disponível após a restauração. O histórico identifica gravações diretas do agente e alterações aplicadas por revisão.

### Ferramentas MCP

Use `notes.search` com `query` para localizar as notas autorizadas. `notes.get` recebe o `id` e devolve o Markdown vigente e a versão. `notes.edit` recebe `id`, `base_version`, `body` com todo o Markdown resultante e `request_id`. Use a mesma chave ao repetir a mesma edição após uma falha de comunicação. Uma resposta `pending` informa o identificador da proposta, e `applied` confirma uma versão gravada. Para gravação direta após uma mudança concorrente, leia a versão vigente antes de pedir nova edição. O agente pode reutilizar imagens da versão-base e o usuário pode inserir novas imagens no portal.

## Backup e recuperação

O diretório `state/daemon/services/notes/` contém `notes.sqlite3` e `images/`. O backup administrativo inclui o diretório inteiro, com as permissões de acesso da instância. Mantenha a cópia em um destino privado fora do checkout.

1. Pare o portal e o daemon. Com os dois parados, copie o diretório de Notas como uma unidade e confira que a cópia inclui o banco e a pasta `images/` se ela existir.
2. Para restaurar, mantenha ambos os serviços parados e preserve uma cópia separada do estado atual. Substitua o diretório inteiro pelo backup e mantenha as permissões da conta que executa o portal e o daemon.
3. Inicie os serviços e confira uma busca, a leitura de uma nota com imagem, seu histórico e as propostas pendentes. O daemon retoma a limpeza da lixeira e das versões vencidas na inicialização. As versões-base em revisão e suas imagens ficam guardadas enquanto houver propostas pendentes.
