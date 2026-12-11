# SSH no MCP interno

A integração SSH publica execução remota e transferências SFTP com autenticação por senha ou chave privada. Credenciais e anexos são obtidos pelo vault MCP e nunca aparecem nos argumentos ou respostas das ferramentas.

Cada perfil define contexto de uso, host, porta, usuário, autenticação, entrada KeePass, arquivo `known_hosts` e raízes locais de upload e download. Um único perfil habilitado é implícito; com vários, `ssh.list_profiles` informa nome e contexto.

## Configurar no painel

Abra **Configurações → MCP: Ferramentas → SSH**. A tela e **MCP → SSH** no terminal usam os mesmos perfis de `configs/mcp/ssh.toml`. Ao cadastrar um perfil ou mudar host ou porta, confira a impressão digital SHA-256 com o administrador do servidor antes de confirmar a chave. Uma chave divergente interrompe a operação.

O novo perfil começa inativo. Use **Testar conexão** para conferir a autenticação e **Ativar perfil** para liberar as ferramentas. Para senha, **Gerenciar senha no KeePass** permite preencher ou substituir o campo selecionado. Para chave privada, indique o anexo existente e, se aplicável, o campo da passphrase e o anexo do certificado OpenSSH. As listas de raízes locais controlam as duas direções do SFTP separadamente. Uma lista vazia bloqueia aquela direção. Remover um perfil preserva a credencial e as chaves públicas registradas.

## Ferramentas

As ferramentas são `ssh.exec`, `ssh.upload` e `ssh.download`. Todas exigem `confirm=true`, pois um comando aparentemente consultivo pode produzir efeitos remotos. Uploads só leem raízes autorizadas e downloads só escrevem nas raízes configuradas; downloads existentes exigem `overwrite=true`.

## Identidade e autenticação

O setup obtém a chave pública apresentada pelo servidor, mostra a fingerprint SHA256 e só a grava após o operador digitar `CONFIAR`. Conexões usam política estrita: hosts desconhecidos ou chaves divergentes são recusados.

No modo `password`, a senha vem do campo protegido configurado. No modo `key`, a entrada KeePass precisa conter a chave privada. Para autenticar com certificado de usuário assinado pelo OpenSSH, anexe também o certificado público correspondente na mesma entrada e indique o nome em `certificate_attachment`. A chave privada aceita passphrase opcional nos dois casos. Os anexos são exportados apenas durante a conexão para um subdiretório privado de `tmp/` e removidos inclusive quando a conexão falha.

> [!IMPORTANT]
> Chaves temporárias SSH não ficam no workspace nem em `configs/`. `configs/mcp/ssh/known_hosts` contém apenas chaves públicas confirmadas e pode integrar o backup de configuração do Shikigami.

O teste de perfil autentica e encerra a sessão sem executar comando remoto.
