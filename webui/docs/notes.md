# Notas

Abra **Notas** no menu principal para acessar a biblioteca da instância. **Nova nota** cria uma página no nível principal. Na página aberta, use **Nova subpágina** para criar uma filha e **Renomear ou mover** para reorganizar a árvore. Em telas estreitas, **Voltar à biblioteca** reabre a árvore e a busca.

- **Editar** abre o editor Markdown. **Salvar** grava o texto e as imagens anexadas. Ao sair com alterações pendentes, escolha **Salvar**, **Descartar** ou **Cancelar**. Se outra aba gravar primeiro, **Comparar com a versão atual** permite compor e salvar o resultado.
- Em **Inserir link**, escolha uma nota existente ou digite seu título. Ao abrir um link por título pela primeira vez, o portal procura entre as filhas da nota atual e depois na biblioteca. Se houver várias correspondências, escolha pelo caminho. Se o título ainda não existir, o portal cria uma filha. Abra links com clique na leitura ou `Ctrl`/`⌘` + clique, toque prolongado ou **Abrir link** no editor. O destino mantém o mesmo identificador após renomeações e movimentos.
- **Buscar nas notas** consulta título e conteúdo, inclusive dentro de blocos recolhidos, sem distinguir acentos ou maiúsculas. A busca usa todas as palavras digitadas. Os resultados abrem as páginas pelo caminho mostrado.
- **Histórico** mostra o texto vigente e as versões anteriores por até 120 dias após a substituição. Restaurar um texto diferente gera uma nova versão. Renomear e mover alteram a organização da árvore.
- **Mover para a lixeira** recolhe a nota e suas subpáginas ativas. Em **Lixeira**, restaure uma nota no local original ou escolha um destino disponível. A exclusão definitiva acontece após 30 dias ou por confirmação manual. Uma nota enviada à lixeira separadamente mantém seu prazo próprio.

O editor usa a mesma base de [Arquivos de Skills](skills.md#arquivos). Notas recebe imagens PNG, JPEG, WebP e GIF de até 5 MiB e 20 megapixels. Imagens inseridas no rascunho ficam disponíveis para salvar durante 24 horas.

## Backup e recuperação

O diretório `state/daemon/services/notes/` contém `notes.sqlite3` e `images/`. O backup administrativo inclui o diretório inteiro, com as permissões de acesso da instância. Mantenha a cópia em um destino privado fora do checkout.

1. Pare o portal e o daemon. Com os dois parados, copie o diretório de Notas como uma unidade e confira que a cópia inclui o banco e a pasta `images/` se ela existir.
2. Para restaurar, mantenha ambos os serviços parados e preserve uma cópia separada do estado atual. Substitua o diretório inteiro pelo backup e mantenha as permissões da conta que executa o portal e o daemon.
3. Inicie os serviços e confira uma busca, a leitura de uma nota com imagem e seu histórico. O daemon retoma a limpeza da lixeira e das versões vencidas na inicialização.
