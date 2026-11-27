# Aparência da Web UI por Shikigami

Cada instância do Shikigami poderá definir a paleta e a marca usadas em toda a Web UI. A identidade do Onmyōji será o padrão de instalações novas e existentes sem personalização. A resolução do tema usa a raiz da instância já adotada pela aplicação e funciona sem daemon ativo.

## Configurações › Aparência

| Área | Controles |
| --- | --- |
| Identidade visual | Imagem atual, **Trocar logotipo**, **Usar logotipo padrão** e nome de exibição opcional. Mostrar o mesmo logotipo no cabeçalho e como ícone da aba. O nome de exibição é visual. A identidade operacional continua vindo do cadastro da instância. |
| Paleta | Uma amostra, um seletor e um campo hexadecimal por cor. Agrupar fundos, textos e destaques. Indicar campos que herdam o padrão e oferecer restauração por campo. |
| Prévia | Amostra do cabeçalho, navegação selecionada, painel, campo, botão e mensagens. **Pré-visualizar** aplica o rascunho à amostra na sessão atual. As páginas da instância usam o tema salvo. Mostrar erros de contraste junto às cores que formam o par. |
| Ações | **Salvar**, **Cancelar** e **Restaurar padrão do Onmyōji**. Cancelar descarta a prévia. Restaurar prepara os valores padrão para revisão e só persiste após Salvar. |

Adicionar **Aparência** ao grupo **Instância**. Usar duas colunas em telas amplas, com os controles à esquerda e a prévia à direita. Em celular e tablet estreito, empilhar controles, prévia e ações na ordem de leitura. Usar os componentes e pontos de quebra da Web UI, com rótulos visíveis, navegação por teclado e logotipo em caixa proporcional. [Layout atual](../../webui/public/assets/app.css)

## Paleta por função

Os campos do arquivo representam papéis visuais. Componentes usam propriedades CSS com esses mesmos papéis para que botões, foco e seleção acompanhem a paleta da instância.

| Token configurável | Papel visual | Padrão inicial |
| --- | --- | --- |
| `background` | Fundo da área de trabalho | `#0B101C` |
| `chrome` | Base visual do cabeçalho e da navegação | `#0A0E17` |
| `surface` | Fundo de painéis e base dos controles | `#121B2A` |
| `text` | Texto principal | `#F1F4FC` |
| `text_muted` | Rótulos e informações secundárias | `#A7B2C9` |
| `primary` | Botões principais, seleção e foco | `#F5CF74` |
| `accent` | Marcador secundário de navegação | `#FF6976` |

O PHP resolve as cores usadas nos estados de interação, incluindo texto sobre a cor primária, hover, fundo de seleção, campos e foco. A definição padrão inclui os valores exatos das variações atuais para preservar a identidade visual do Onmyōji. Substituir literais dourados, vermelhos e azuis que ainda estão nos componentes por tokens de ação, seleção, foco e fundos. Manter papéis de sucesso e erro com cores e indicadores próprios, validando-os contra os fundos efetivos. O esquema nativo dos controles acompanha a luminosidade do tema aplicado.

Validar na prévia e na gravação os pares efetivamente usados, inclusive texto secundário, botão, foco e seleção. Aplicar WCAG 2.2 AA, com pelo menos 4,5:1 para texto comum, 3:1 para texto grande e 3:1 para indicadores visuais essenciais de controles e estados. Usar texto, ícone ou contorno para comunicar estados junto à cor. Exibir o par que precisa de ajuste e manter o último tema salvo quando o candidato ficar abaixo dos limiares. [Contraste de texto](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html) · [Contraste de controles](https://www.w3.org/WAI/WCAG22/Understanding/non-text-contrast.html)

## Arquivo da instância

O arquivo proposto é `configs/webui/appearance.toml`, em UTF-8 sem BOM.

```toml
schema_version = 1

[brand]
display_name = "Meu Shikigami"
logo = "logos/meu-shikigami.png"

[palette]
primary = "#7DD3FC"
accent = "#C084FC"
```

- O arquivo aceita uma paleta parcial. Cada token omitido herda o padrão do Onmyōji. Salvar uma restauração remove as sobrescritas correspondentes para que voltem a acompanhar o padrão. Após combinar os valores, validar a paleta completa e os estados derivados. Aceitar somente as chaves da versão declarada e cores no formato `#RRGGBB`.
- Em `[brand]`, a omissão do nome mantém a apresentação atual. A omissão do logotipo usa `etc/ID Visual/logo_small.png`. O caminho configurado é relativo a `configs/webui/` e aponta para um PNG dentro de `logos/`. Uma imagem ausente ou inválida usa o logotipo padrão e gera um aviso em **Aparência**.
- Alterações feitas pela tela e pelo arquivo alimentam o mesmo leitor e as mesmas validações. Uma edição válida fica visível na próxima requisição. Se a paleta for inválida ou a versão do arquivo for desconhecida, iniciar com a paleta padrão, sinalizar o motivo em **Aparência** e preservar o arquivo para correção.
- Configuração e imagens pertencem à instância e ficam fora do Git da base e do diretório público. Ao implementar, ajustar as regras de exclusão do template Shikigami e documentar a regra equivalente para instâncias já criadas.

## Aplicação e gravação em PHP

1. **Resolver o tema.** Carregar a revisão válida da aparência da raiz local. Gerar uma folha CSS da mesma origem com propriedades de nome fixo e somente valores validados. Carregá-la após o CSS de base. Atualizar a versão das URLs de estilo e logotipo após salvar e usar a cor resolvida na barra do navegador. Manter a política CSP atual.
2. **Receber o logotipo.** Aceitar PNG, JPEG e WebP na tela, com limite inicial de 2 MiB e 2.048 pixels por lado. Conferir tipo e dimensões pelo conteúdo e recodificar a imagem em PNG. Configurar `upload_tmp_dir` sob `tmp/web-ui/uploads/` antes de iniciar o PHP, tanto no lançador quanto na instrução de execução manual com upload. Servir o resultado por uma rota fixa da aplicação. Resolver caminhos dentro de `logos/` e recusar caminho absoluto, fuga por link simbólico, URL externa e formatos ativos como SVG.
3. **Pré-visualizar.** Vincular o tema candidato à sessão que enviou o formulário e aplicar suas propriedades somente à amostra. Guardar qualquer arquivo transitório em `tmp/`. Descartar a prévia ao cancelar, salvar ou expirar a sessão.
4. **Publicar.** Usar POST e a proteção CSRF existente. Comparar a revisão apresentada pelo formulário com a atual antes de escrever. Publicar primeiro a imagem validada com nome imutável e depois substituir o TOML, que aponta para ela. Preparar a publicação em `tmp/` e verificar que a substituição pode ser atômica e preservar permissões. Uma falha antes da troca do TOML mantém a referência anterior. Detectar edição concorrente e pedir nova leitura antes de sobrescrever.

## Entrega e aceite

| Etapa | Evidência de aceite |
| --- | --- |
| Tokenização | Uma instalação sem `appearance.toml` conserva o logotipo e a paleta atuais. Botões, foco, navegação e estados consomem tokens sem alterar o layout. |
| Arquivo e marca | Duas instâncias carregam cores e logotipos distintos. Alteração manual válida é reconhecida na próxima requisição. Arquivo ausente, tema parcial, sintaxe inválida e logo ausente têm os fallbacks documentados. |
| Tela | Prévia, cancelamento, restauração e gravação se comportam conforme o fluxo. Cores e logotipo persistem após reiniciar o PHP. Um formulário antigo não substitui uma edição mais recente. |
| Validação | Testar 320 px, tablet e 4K, teclado e contraste de estados. Exercitar dois temas com brilho diferente, arquivo de imagem inválido ou grande demais, caminho fora da instância, rejeição de POST sem CSRF e falha de gravação em Windows e Linux. |
