# Google no MCP interno

A integração Google publica Gmail, People/Contatos, Drive e Calendar pelo servidor MCP local. O Client ID, o Client Secret e os refresh tokens permanecem na entrada KeePass escolhida pelo perfil; somente access tokens transitórios são mantidos em memória durante cada chamada.

## Configuração e OAuth

Em **Configurações › MCP: Integrações › Google**, cadastre a descrição que orienta o agente, o perfil e a entrada KeePass, o identificador interno do token OAuth, o usuário Gmail e as raízes locais de leitura e escrita. O usuário padrão é `me`. As notas da entrada guardam os tokens por identificador. Os campos padrão do Client ID e do Client Secret são `username` e `password`.

Para autorizar pela Web UI, crie um cliente OAuth do tipo **Aplicativo da Web** no Google Cloud. Cadastre exatamente a [URL de retorno publicada](../../docs/integrations/mcp-oauth.md#endereços-e-requisitos) que termina em `/oauth/mcp/google/callback`. Ative Gmail, People, Drive e Calendar e confira os escopos no painel. O [fluxo Web do Google](https://developers.google.com/identity/protocols/oauth2/web-server) solicita acesso offline. Após [autorizar pelo painel](../../webui/docs/ui-guide.md#google-e-spotify), teste a conexão e ative o perfil. A ativação consulta o perfil do Gmail.

> [!IMPORTANT]
> Para manter o fluxo local, use um cliente **Aplicativo para computador** em outra entrada KeePass. No setup, **MCP › Google › Autorizar conta no Google** abre o navegador e usa um retorno temporário em `127.0.0.1`, independente do Gateway, do túnel e do daemon. Os perfis locais existentes continuam disponíveis.

## Perfis e publicação

Com um único perfil habilitado, ele é implícito nas ferramentas. Com vários, `google.list_profiles` apresenta seus nomes e descrições para escolha. Sem perfil habilitado, nenhuma ferramenta Google é publicada.

As operações preservadas da integração legada são publicadas individualmente sob `google.gmail.*`, `google.people.*`, `google.drive.*` e `google.calendar.*`. Todas as operações que alteram dados exigem `confirm=true`; leituras não exigem confirmação.

## Arquivos

`drive.uploads.create` só lê `body.file_path` quando o arquivo pertence a uma das `readable_roots`. Respostas binárias podem ser gravadas por `output_path` somente em `writable_roots`. Sem destino, uma resposta binária abaixo do limite configurado é retornada em Base64; acima dele a chamada é recusada.

> [!WARNING]
> As raízes autorizadas são fronteiras do serviço MCP, independentes do sandbox do agente. Não inclua diretórios de credenciais, `configs/` ou outras áreas privadas da instância.
