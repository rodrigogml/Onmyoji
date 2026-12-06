# Padrão de armazenamento dos MiniApps

O catálogo de cada Shikigami fica em `shikigami-miniapps/`, na raiz do
repositório da instância. Cada MiniApp tem uma pasta identificada pelo slug.
O repositório do Shikigami versiona `miniapp.toml` e as fontes em `app/`,
incluindo os scripts que criam e migram o banco. O arquivo SQLite que esses
scripts criam em execução fica em `data/`.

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

| Caminho | O que guardar | Git |
| --- | --- | --- |
| `<slug>/miniapp.toml` | Manifesto que descreve o app e seu modo de execução | Versionado |
| `<slug>/app/` | Código, assets, scripts de criação, migrações e SQL de exemplo com dados fictícios | Versionado |
| `<slug>/data/` | Banco ativo, arquivos SQLite `-wal`, `-shm` e `-journal`, uploads e outros dados persistentes do app | Ignorado |
| `<slug>/tmp/` | Arquivos descartáveis, como prévias e etapas intermediárias de um processamento | Ignorado |
| `<slug>/state/` | Backups e registros de recuperação administrados pelo gateway em `state/backups/` | Ignorado |
| `.state/` | Catálogo, registros, TLS e configuração local compartilhados pelos MiniApps da instância | Ignorado |
| `.tmp/` | Área de trabalho interna do gateway para publicação, restauração e outras operações transitórias | Ignorado |

O `.gitignore` gerenciado da instância traz uma regra explícita para cada
pasta operacional. A área compartilhada usa nomes iniciados por ponto para
distingui-la dos slugs válidos. Segredos, bancos preenchidos e cópias de dados
reais devem permanecer fora das fontes. O MCP recusa bancos SQLite na árvore
de publicação, inclusive quando o cabeçalho identifica um arquivo renomeado.

## SQLite em um backend

O backend isolado lê `app/` em `/app`. Ele grava dados em `ONMYOJI_APP_DATA`,
que aponta para `/data`, e usa `/tmp` para temporários. O gateway prepara as
pastas e publica o código. O comando do backend executa a criação e as
migrações do banco antes de começar a atender requisições. A rotina deve
aplicar somente migrações pendentes e preservar os registros existentes.

Um MiniApp de tarefas versiona `app/migrations/001_init.sql` para criar a tabela.

```sql
CREATE TABLE tarefas (
    id INTEGER PRIMARY KEY,
    titulo TEXT NOT NULL
);
```

Depois, `app/migrations/002_adiciona_conclusao.sql` acrescenta uma coluna e
mantém as tarefas já cadastradas.

```sql
ALTER TABLE tarefas ADD COLUMN concluida INTEGER NOT NULL DEFAULT 0;
```

O servidor chama `initialize_database()` de `app/database.py` antes de
abrir o listener HTTP. O exemplo aplica uma instrução SQL por arquivo e grava
a versão do esquema na mesma transação que altera o banco.

```python
import os
import sqlite3
from contextlib import closing
from pathlib import Path


MIGRATIONS = ("001_init.sql", "002_adiciona_conclusao.sql")


def initialize_database() -> Path:
    db_path = Path(os.environ["ONMYOJI_APP_DATA"]) / "tarefas.sqlite3"
    migrations_dir = Path(__file__).with_name("migrations")

    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        version, = db.execute("PRAGMA user_version").fetchone()
        if version < 0 or version > len(MIGRATIONS):
            raise RuntimeError(f"Versão de banco incompatível: {version}")
        for target_version, filename in enumerate(MIGRATIONS[version:], start=version + 1):
            db.execute((migrations_dir / filename).read_text(encoding="utf-8"))
            db.execute(f"PRAGMA user_version = {target_version}")

    return db_path
```

O arquivo criado aparece em `shikigami-miniapps/tarefas/data/tarefas.sqlite3`.
Com `data/` vazio, a rotina aplica `001` e `002`. Se o banco já estiver na
versão `1`, aplica só `002`. Teste a criação, a migração com registros
existentes e a reinicialização com o banco atualizado. Use dados fictícios
no workspace para esses testes.

## Publicação e recuperação

Quando o usuário pede para criar, alterar ou publicar um MiniApp, o agente
recebe uma rota para ler `workflows.read` com `{"id":"miniapps-operations"}`.
O roteiro cobre tanto a criação de um estático em `app/public/index.html`
quanto a publicação de um backend com imagem aprovada. O agente trabalha em
uma pasta do workspace autorizado e o MCP escreve na biblioteca da instância.

`catalog_publish` atualiza `app/` e `miniapp.toml`, preservando `data/`, `tmp/`
e `state/`. Para retomar um app, escolha um `target_path` inexistente sob o
workspace indicado por `diagnose` e chame `catalog_copy_source`. Edite os
arquivos no `root_path` retornado. Para republicar, envie esse caminho e a
`revision` da mesma resposta em `expected_revision`. O gateway recusa uma
cópia anterior se outra publicação já tiver sido aplicada.

O histórico avança com um commit das fontes no Git da instância. O operador
pode revisar os arquivos e fazer o commit no painel Git. Republicar fontes de
um commit anterior troca o código e conserva o esquema e os registros ativos.
Confira a compatibilidade do código antigo com esse esquema antes da troca.

Para guardar uma cópia antes de uma migração incompatível, use
`catalog_copy_data`. Para restaurar, passe a pasta da cópia desejada como
`source_path` e a `data_revision` de uma cópia **do estado ativo** como
`expected_revision`. Se o app já gravou novos dados desde a cópia, obtenha uma
revisão atual com outra chamada a `catalog_copy_data`. O gateway rejeita a
restauração se os dados mudarem entre essa leitura e a troca. Ao substituir
`data/`, ele guarda o conjunto anterior em `<slug>/state/backups/`.
A política de retenção e expurgo desses backups locais ainda precisa ser definida.

O TLS de `shikigami-miniapps/.state/tls/` pertence ao listener que atende o
catálogo inteiro. O Gateway público e o serviço Callbacks mantêm seus
próprios certificados em suas áreas de estado. A publicação privada pelo
hostname da WebUI e a URL externa opcional usam o mesmo catálogo.

- [Uso do catálogo e do backend](../onmyoji-daemon/docs/plans/catalogo-mini-apps.md)
- [Ferramentas MCP](../onmyoji-daemon/docs/mcp-mini-apps.md)
- [Entrega de workflows ao agente](../onmyoji-daemon/docs/mcp-workflows.md)
