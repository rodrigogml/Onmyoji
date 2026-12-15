# MySQL no MCP interno

A integração MySQL obtém usuário e senha do vault MCP e autentica pelo cliente nativo. O catálogo armazena a referência da entrada KeePass.

Em **Configurações › MCP: Integrações › MySQL**, crie e edite perfis da instância. Configure o servidor, o banco padrão, o socket, a entrada KeePass e as pastas de scripts. O cliente e a porta são os definidos nos padrões do catálogo MySQL.

O portal salva perfis novos como inativos. **Testar conexão** autentica e executa `SELECT 1` com o perfil atual. A ativação e alterações na conexão de um perfil ativo exigem que esse teste passe. A remoção do perfil preserva a entrada no KeePass.

Cada perfil define contexto de uso, servidor, banco e socket opcionais, entrada KeePass e raízes autorizadas para scripts SQL. Com um perfil habilitado ele é implícito; com vários, `mysql.list_profiles` orienta a seleção.

As ferramentas são `mysql.query`, `mysql.execute`, `mysql.script`, `mysql.client` e `mysql.ping`. `execute`, `script` e `client` exigem `confirm=true`. Scripts só podem ser lidos das raízes configuradas. Argumentos livres do cliente começam desabilitados e precisam ser habilitados deliberadamente no perfil.

> [!WARNING]
> `mysql.execute` e `mysql.client` permitem DML, DDL e administração. O MCP não reescreve SQL nem mascara erros do servidor; confirme banco, consulta e efeito antes de executar alterações destrutivas.

O processo filho recebe a senha somente por `MYSQL_PWD`, com timeout e parâmetros de conexão definidos pelo operador. `query` interpreta a saída tabular como colunas e linhas; as demais operações devolvem somente stdout e stderr não sensíveis.
