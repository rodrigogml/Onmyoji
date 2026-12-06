# Padrão de armazenamento dos MiniApps

O catálogo de cada Shikigami fica em `shikigami-miniapps/`, na raiz do
repositório da instância. Cada MiniApp tem uma pasta identificada pelo slug.
O Git guarda o histórico do código e do manifesto.

```text
shikigami-miniapps/
├── <slug>/
│   ├── miniapp.toml
│   ├── app/
│   ├── data/
│   ├── tmp/
│   └── state/
├── .state/
└── .tmp/
```

| Caminho | Responsabilidade | Git |
| --- | --- | --- |
| `<slug>/miniapp.toml` e `<slug>/app/` | Manifesto, código, assets e migrações do banco | Versionados |
| `<slug>/data/` | SQLite, anexos e outros arquivos persistentes gravados pelo backend | Ignorado |
| `<slug>/tmp/` | Arquivos descartáveis gravados pelo backend | Ignorado |
| `<slug>/state/` | Cópias de segurança e recuperação de dados gerenciadas pelo gateway | Ignorado |
| `.state/` | Catálogo, registros, TLS e configuração local compartilhados pelos MiniApps da instância | Ignorado |
| `.tmp/` | Área de trabalho interna do gateway para publicação, restauração e outras operações transitórias | Ignorado |

O `.gitignore` gerenciado da instância traz uma regra explícita para cada
pasta operacional. A área compartilhada usa nomes iniciados por ponto para
distingui-la dos slugs válidos. O backend isolado recebe o código em `/app`
somente para leitura. As áreas graváveis são `/data` e `/tmp`.

A publicação atualiza somente `app/` e `miniapp.toml`. O agente prepara esses
arquivos no workspace autorizado e publica pelo MCP. Para acessar uma cópia
de `data/` ou restaurá-la, usa as operações específicas do MCP. Antes de
substituir os dados, o gateway guarda o conjunto anterior em
`<slug>/state/backups/` e registra a recuperação de interrupções nessa pasta.

O TLS de `shikigami-miniapps/.state/tls/` pertence ao listener que atende o
catálogo inteiro. O Gateway público e o serviço Callbacks mantêm seus
próprios certificados em suas áreas de estado. A publicação privada pelo
hostname da WebUI e a URL externa opcional usam o mesmo catálogo.

- [Uso do catálogo e do backend](../onmyoji-daemon/docs/plans/catalogo-mini-apps.md)
- [Ferramentas MCP](../onmyoji-daemon/docs/mcp-mini-apps.md)
