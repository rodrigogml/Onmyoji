# Gestão de Skills

Em **Instância › Skills**, use o switch à direita do título de cada cartão para publicar a skill no workspace. A preferência é salva automaticamente no catálogo local. A cópia será criada, atualizada ou removida no próximo lançamento gerenciado ou quando o Gateway sincronizar a instância.

Cada cartão mostra a **Fonte**, o **Nome** e a **Descrição**. Use **Editar metadados** para alterar o cabeçalho YAML de `SKILL.md` e conferir o resultado antes de salvar. **Arquivos** abre a fonte registrada em `shikigami-skills/<source>`.

Quando o teclado virtual abre, o diálogo de metadados acompanha a área visível. Role dentro do diálogo para acessar os campos e as ações de confirmação.

## Arquivos

Use a árvore para navegar pelas pastas da skill ou busque por nome ou caminho. No desktop, a árvore fica à esquerda do editor. Em telas estreitas, escolher um arquivo abre o editor e recolhe a árvore. **Voltar aos arquivos** fecha o documento e mostra a lista novamente. A barra superior fica disponível durante a edição, e o editor se ajusta à área visível quando o teclado virtual abre.

- A tela abre um arquivo por vez. Antes de trocar de arquivo, fechar o documento ou sair com um rascunho, escolha **Cancelar**, **Descartar** ou **Salvar**. A navegação após **Salvar** só acontece quando a gravação termina. Ao recarregar ou fechar a aba do navegador, vale o aviso nativo de alterações pendentes.
- **MD** oferece edição formatada com acesso à sintaxe na seleção. **Raw** mostra a fonte com realce, linhas e busca.
- Use **Salvar arquivo** ou `Ctrl`/`⌘` + `S`. Para Markdown, confira as diferenças e confirme para publicar a edição no arquivo fonte. Se houver uma alteração externa, o painel preserva o rascunho e oferece a versão atual para conferência.
- Em **MD**, use `Ctrl`/`⌘` + clique ou toque prolongado para abrir as ações do link. Um caminho relativo é resolvido a partir do documento aberto. **Abrir para editar** abre o documento de destino.
- A árvore oferece ações de criação, importação, movimentação e exclusão conforme o tipo e a situação do arquivo. Os arquivos de definição e as propostas seguem o fluxo de revisão.
- O limite de edição é de 1 MiB por documento. Importação, prévia e download pelo painel aceitam arquivos de até 5 MiB. Use o painel para visualizar imagens raster ou baixar arquivos binários.

## Propostas

Ao abrir um Markdown com um `<nome-base>-AAAA-MM-DD.proposed.md` ao lado, escolha **Revisar proposta** e selecione a versão desejada. O painel também reconhece o formato anterior `<nome-base>.proposed.md`. A comparação usa o original vigente no momento em que a revisão começa.

1. Escolha **Aceitar** ou **Rejeitar** em cada bloco. Use **Salvar revisão** para retomar mais tarde.
2. Confira o **Resultado** e faça os ajustes manuais necessários.
3. Confirme **Finalizar proposta** para gravar o resultado no original e excluir a proposta selecionada. As mudanças ignoradas são descartadas nessa confirmação.

**Descartar proposta** permite remover somente o arquivo sugerido após confirmação. Se um dos documentos mudar durante a revisão, abra uma nova comparação. Quando o resultado já tiver sido gravado e sobrar uma pendência de limpeza, o painel oferece uma nova tentativa para a mesma proposta.

Para retomar uma revisão, use o workspace externo configurado da instância. Ele guarda snapshots e rascunhos. O editor grava nas fontes locais. Para versionar essas alterações no repositório da instância, use **Atualização do sistema › Revisar alterações**. [Arquitetura da revisão](../../onmyoji-daemon/docs/file-review.md) · [Publicação das skills](../../docs/setup.md)

## Manutenção

O fragmento de Skills carrega suas próprias folhas de estilo com a revisão dos arquivos, inclusive ao navegar em uma aba que já estava aberta durante uma atualização.

O catálogo carrega o leitor YAML local, e a tela individual carrega o pacote do editor. As dependências estão fixadas em `webui/editor-vendor/package-lock.json`. Para refazer os pacotes, copie `webui/editor-vendor/` para uma pasta em `tmp/` e execute `npm ci` e `npm run build`. Copie `skills-yaml.js` e `skills-code-editor.js` para `webui/public/assets/` e `skills-code-editor.txt` para `webui/licenses/`.
