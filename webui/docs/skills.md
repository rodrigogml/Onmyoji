# Gestão de Skills

Em **Configurações › Skills**, use o switch à direita do título de cada cartão para publicar a skill no workspace. A preferência é salva automaticamente no catálogo local. A cópia será criada, atualizada ou removida no próximo lançamento gerenciado ou quando o Gateway sincronizar a instância.

O App Server atual também oferece as cópias gerenciadas do Shikigami nas conversas com pasta de projeto própria. O catálogo inclui as skills locais do projeto e respeita as regras de habilitação do Codex. Versões sem suporte a raízes adicionais continuam a descobrir as skills locais no diretório de cada conversa.

**Nova skill** cria a pasta `shikigami-skills/<id>/` com um `SKILL.md` e registra a skill no catálogo local com a publicação desligada. Escolha um ID permanente em kebab-case, como `minha-skill`. Use até 64 caracteres, com letras minúsculas, números e hífens entre os grupos. O nome é obrigatório e a descrição é opcional. Depois de criar, use **Arquivos** para escrever a definição.

Cada cartão mostra a **Fonte**, o **Nome** e a **Descrição**. Use **Editar metadados** para alterar o cabeçalho YAML de `SKILL.md` e conferir o resultado antes de salvar. **Arquivos** abre a fonte registrada em `shikigami-skills/<source>`.

Quando o teclado virtual abre, o diálogo de metadados acompanha a área visível. Role dentro do diálogo para acessar os campos e as ações de confirmação.

## Arquivos

Use a árvore para navegar pelas pastas da skill ou busque por nome ou caminho. No desktop, a árvore e o editor ocupam a altura disponível e têm rolagens próprias. Em telas estreitas, escolher um arquivo abre o editor e recolhe a árvore. Use a seta junto ao nome do arquivo para fechá-lo e voltar à lista. A barra superior fica disponível durante a edição, e o editor se ajusta à área visível quando o teclado virtual abre.

- A tela abre um arquivo por vez. Antes de trocar de arquivo, fechar o documento ou sair com um rascunho, escolha **Cancelar**, **Descartar** ou **Salvar**. A navegação após **Salvar** só acontece quando a gravação termina. Ao recarregar ou fechar a aba do navegador, vale o aviso nativo de alterações pendentes.
- **MD** oferece edição formatada com acesso à sintaxe na seleção. O menu **Estilo de bloco** mostra a aparência de parágrafos e títulos antes de aplicá-los. **Raw** mostra a fonte com realce e linhas. **Buscar no arquivo** funciona nos dois modos.
- No `SKILL.md`, **MD** abre o corpo Markdown e preserva o cabeçalho YAML. Use **Editar metadados** para alterar o cabeçalho pelo formulário ou **Raw** para abrir a definição inteira. O editor compartilhado com [Notas](notes.md) oferece alertas, blocos recolhíveis e destaque para linguagens reconhecidas em blocos de código.
- Use **Salvar arquivo** ou `Ctrl`/`⌘` + `S`. Para Markdown, o diálogo mostra os blocos na ordem do documento, com as linhas sem alterações recolhidas. As duas colunas têm rolagem compartilhada e destacam as linhas e os caracteres alterados. Use as setas em cada bloco para escolher a versão gravada ou o rascunho antes de confirmar o conteúdo final. **Arquivos completos** expande o contexto. Se houver uma alteração externa, o painel preserva o rascunho e oferece a versão atual no mesmo comparador.
- Em **MD**, use `Ctrl`/`⌘` + clique ou toque prolongado para abrir as ações do link. Um caminho relativo é resolvido a partir do documento aberto. **Abrir para editar** abre o documento de destino.
- Os ícones ficam à direita na barra do explorador. Use o arquivo com **+** para criar um arquivo e a pasta com **+** para criar uma pasta. Os demais ícones importam um arquivo ou atualizam a árvore.
- Use as reticências no fim da linha para renomear, mover ou excluir um item. Clique direito, toque prolongado e `Shift` + `F10` também abrem o menu. As ações disponíveis dependem do item. Os arquivos de definição e as propostas seguem o fluxo de revisão.
- O limite de edição é de 1 MiB por documento. Importação, prévia e download pelo painel aceitam arquivos de até 5 MiB. Use o painel para visualizar imagens raster ou baixar arquivos binários.

## Propostas

Ao abrir um Markdown com um `<nome-base>-AAAA-MM-DD.proposed.md` ao lado, escolha **Revisar proposta** e selecione a versão desejada. Você também pode iniciar a revisão a partir do próprio arquivo da proposta. O painel reconhece o formato anterior `<nome-base>.proposed.md`.

1. Navegue entre as alterações para conferir o contexto, as linhas removidas e as linhas adicionadas. **Arquivos completos** mostra os dois documentos com as diferenças destacadas.
2. Em cada bloco, selecione **Usar original**, **Usar proposta** ou **Deixar pendente**. Abra **Resultado** para editar diretamente o texto a gravar. **Retomar escolhas por bloco** recompõe o resultado a partir das escolhas, com confirmação antes de descartar ajustes manuais.
3. Use **Salvar alterações** para conferir e gravar o resultado no original, mantendo a proposta disponível para retomar a revisão. Os blocos pendentes preservam as linhas originais na composição automática. Para encerrar a revisão, resolva os blocos pendentes ou use **Mais ações › Manter originais pendentes** e confirme **Concluir proposta**. A conclusão remove a proposta selecionada.

**Mais ações › Descartar proposta** remove o arquivo sugerido após confirmação e preserva o conteúdo gravado do original. A comparação mantém os mesmos blocos durante a revisão, enquanto a conferência de cada gravação usa o original vigente no disco. Se um dos documentos mudar externamente, baixe o resultado para preservar seu trabalho antes de abrir uma nova comparação. Quando sobrar uma pendência de limpeza, o painel oferece uma nova tentativa para a mesma proposta.

Os índices de revisão ficam em `state/shikigami/skill-editor-reviews/`. Os snapshots e rascunhos ficam em `file-reviews/` no workspace externo configurado. A migração do layout preserva as revisões existentes. O editor grava nas fontes locais. Para versionar essas alterações no repositório da instância, use **Atualização do sistema › Revisar alterações**. [Arquitetura da revisão](../../onmyoji-daemon/docs/file-review.md) · [Publicação das skills](../../docs/setup.md)

## Manutenção

O fragmento de Skills carrega suas próprias folhas de estilo com a revisão dos arquivos, inclusive ao navegar em uma aba que já estava aberta durante uma atualização.

O componente `file-diff.js` recebe o texto completo dos dois documentos e intervalos de alteração por linha. A revisão usa o mesmo componente para decidir cada bloco e conferir o resultado antes da gravação.

O catálogo carrega o leitor YAML local, e a tela individual carrega o pacote do editor. As dependências estão fixadas em `webui/editor-vendor/package-lock.json`. Para refazer os pacotes, copie `webui/editor-vendor/` para uma pasta em `tmp/` e execute `npm ci` e `npm run build`. Copie `skills-yaml.js` e `skills-code-editor.js` para `webui/public/assets/` e `skills-code-editor.txt` para `webui/licenses/`.
