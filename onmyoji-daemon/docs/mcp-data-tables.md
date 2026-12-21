# Tabelas de dados MCP

`data_tables` oferece registros estruturados para skills próprias do Shikigami. Não substitui bancos privados de módulos MCP de domínio: cada integração continua dona de sua própria persistência quando ela participa do seu contrato.

## Fonte versionada

Cada schema pertence a uma skill do Shikigami:

```text
shikigami-skills/<skill>/schemas/<schema>/
├── schema.toml
└── migrations/
    ├── 0001-inicial.toml
    └── 0002-descricao-em-kebab-case.toml
```

O catálogo descobre somente `shikigami-skills/*/schemas/*/schema.toml`. O descritor contém `schema_format = 1`, `id`, `title` e `description`. O diretório deve ter o mesmo nome do `id`. O identificador precisa ser único entre todas as skills. Uma fonte inválida ou duplicada fica sinalizada no catálogo e as demais continuam disponíveis.

Cada migration usa o nome `NNNN-descricao.toml`, começa em `0001`, não possui lacunas e repete `schema_id` e `migration_version`. A versão do nome e do conteúdo deve coincidir. Uma migration já aplicada não pode ser alterada, removida ou renomeada: o Setup registra seu nome e SHA-256 no SQLite e bloqueia divergências.

As migrações aceitam apenas `create_table`, `add_column` e `create_index`. O valor padrão deve ser compatível com o tipo e as restrições da coluna. Para exigir unicidade em uma coluna adicionada, declare um índice único em outra operação. Não há remoção, renomeação nem reconstrução automática de tabelas.

## Instalação e armazenamento

O operador instala e atualiza schemas em **Configurações › MCP: Ferramentas › Tabelas de dados** na [WebUI](../../webui/docs/ui-guide.md#tabelas-de-dados) ou em **MCP > Tabelas de dados** no setup local. As duas interfaces mostram as migrações pendentes e exigem a palavra `APLICAR`. A interface administrativa aceita o identificador e a revisão do plano. As operações vêm exclusivamente dos arquivos da skill. O agente MCP não possui ferramenta equivalente.

O plano vincula a confirmação à skill, à definição, ao conteúdo dos arquivos de migração e ao histórico instalado. A aplicação confere novamente esses dados sob a trava de escrita do SQLite. Se houver divergência, o operador deve revisar o plano atual. As migrações pendentes são executadas em uma única transação. Uma falha reverte o lote.

Os bancos ficam em `state/mcp/data-tables/<schema>.sqlite3`. A configuração local `configs/mcp/data-tables.toml` define quais schemas estão habilitados. Instalar um schema novo mantém a ativação desligada. Uma atualização preserva a configuração atual. A WebUI e o setup conferem a revisão do TOML ao alterar a ativação ou a autoria, evitando sobrescrever escolhas feitas em outra sessão.

### Integridade e publicação

Abrir o catálogo consulta o histórico e a estrutura das tabelas, colunas e índices declarados em modo de leitura. **Validar integridade** executa também `PRAGMA integrity_check` quando o banco existe. Antes da instalação, a validação informa se a definição é válida sem criar um banco. Se houver estruturas em um banco sem histórico de migrações, a instalação é bloqueada para preservar esses dados. O painel não lista registros.

> [!IMPORTANT]
> Só os schemas ativos, íntegros e sem migrações pendentes ficam disponíveis ao MCP. Quando faltar a definição de um schema já configurado, restaure a skill e os arquivos originais antes de atualizar. A inativação continua disponível e preserva o banco. Sem schemas disponíveis, nenhuma ferramenta `data_tables.*` é publicada.

O Onmyōji não materializa skills próprias no workspace. A opção independente **Permitir autoria de schemas** publica o workflow MCP `data-tables-schema-authoring`, lido sob demanda com `workflows.read`, para orientar exclusivamente a criação ou evolução de schemas deste serviço. Ela não é necessária para consultar ou operar schemas já instalados.

## Operação pelo agente

O agente pode descobrir schemas, descrever tabelas e operar registros por `data_tables.list_schemas`, `data_tables.describe_schema`, `data_tables.list_records`, `data_tables.get_record`, `data_tables.create_record`, `data_tables.update_record` e `data_tables.delete_record`.

O serviço rejeita SQL livre, nomes de tabela ou coluna não declarados, tipos inválidos, campos extras, filtros fora do contrato e operações não autorizadas pela tabela. A estrutura nunca pode ser alterada por uma chamada MCP.
