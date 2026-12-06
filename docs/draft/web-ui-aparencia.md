# Skin da Web UI por Shikigami

A instância pode aplicar sua marca ao portal e ao aplicativo instalado. A paleta e os recursos do Onmyōji são a base comum. A resolução fica no PHP do painel e funciona sem o daemon.

## Configurações › Skin

A tela oferece nome de exibição, logotipo, cores de fundo, painéis, campos, bordas, textos, ações e estados. O fundo aceita o padrão do Onmyōji, fundo liso, grade, linhas diagonais ou imagem. A seção do aplicativo instalado inclui cores, ícone e uma arte de abertura para iOS. O nome de exibição é usado no portal e no PWA. A identidade operacional vem do cadastro da instância.

**Pré-visualizar** aplica os valores à amostra do formulário. **Cancelar** descarta a amostra e os arquivos enviados para ela. **Restaurar padrão** prepara a amostra original. **Salvar** publica a configuração. Um formulário aberto antes de outra gravação precisa ser reaberto.

## Arquivo local e herança

O PHP lê `configs/web-ui/appearance.toml` em UTF-8 sem BOM. O arquivo usa tabelas simples com valores em uma linha. Uma instância pode sobrescrever somente os valores que deseja.

```toml
schema_version = 1

[brand]
display_name = "Meu Shikigami"
logo = "logos/meu-shikigami.png"

[palette]
primary = "#7DD3FC"
accent = "#C084FC"

[background]
pattern = "grid"

[pwa]
theme_color = "#121B2A"
background_color = "#0B101C"
```

As imagens referenciadas diretamente pelo arquivo devem ser PNGs locais dentro de `configs/web-ui/logos/`. O painel recodifica os uploads com GD, aceita PNG, JPEG e WebP e limita cada entrada a 1 MiB e 2.048 pixels por lado. As configurações e imagens locais ficam fora do Git do Onmyōji. Um valor inválido restaura a paleta padrão na leitura e gera um aviso em **Skin**. Para imagem ausente ou inválida, o recurso correspondente usa o padrão.

O PHP gera uma folha da mesma origem com as propriedades da paleta e a carrega depois das folhas do portal. Textos e estados são validados contra os fundos efetivos da paleta ao salvar. As cores de estado têm valores próprios e podem ser personalizadas. A CSS recalcula os derivados na página e na amostra. A amostra recebe o tema candidato por uma folha restrita ao seu contêiner.

A publicação usa a sessão administrativa e CSRF. Os uploads da prévia ficam sob `tmp/web-ui/`. A gravação serializada publica primeiro as imagens por hash de conteúdo e depois substitui o TOML. O lançador direciona o upload temporário para `tmp/web-ui/uploads/`, com limite de 6 MiB para o formulário completo.

O botão que abre o menu pode receber um PNG próprio por `[brand].menu_logo`. O botão herda o logotipo do portal quando o campo fica vazio. O botão e a prévia do cabeçalho usam a revisão do PNG. O manifesto, a abertura e a página offline continuam com a revisão dos recursos do aplicativo. O teste HTTP cobre a troca, a prévia, a remoção e a comparação dessas respostas antes e depois do envio.

## Aplicativo instalado

O manifesto conserva o endereço e o identificador da instalação. A Skin fornece as cores e as variantes de ícone, incluindo a versão adaptável. O ícone herda o logotipo. No Android, o sistema compõe a abertura com os dados do manifesto. Para iOS, o PHP compõe os PNGs para as dimensões publicadas no HTML. O service worker mantém apenas a página offline pública em cache, com uma revisão que acompanha a Skin.

## Registro de validação

- Verificação de prévia, salvamento, restauração, gravação concorrente, autenticação e regras de upload na Web UI.
- Testes de manifesto, variantes PNG, acesso HTTPS e atualização do service worker no Chromium.
- Verificação visual no Chromium da amostra clara e do tema padrão, do isolamento da prévia, das larguras de 320 e 1.440 px e da sintaxe no editor de Skills.
- Prova com o retrato do Akuma e uma paleta preto, grafite e vermelho em uma configuração local de teste. O logotipo gerou as variantes do aplicativo sem exigir arte separada.

A apresentação da abertura no iOS ainda precisa ser conferida em aparelho. O HTML e os PNGs gerados fazem parte dos testes locais. O assistente inicial usa a apresentação da distribuição durante o bootstrap.
