# Cloudflare no MCP interno

A integração Cloudflare publica operações de zonas e registros DNS pelo servidor MCP local. O API Token permanece em um perfil de vault e nunca integra a descrição das ferramentas, os argumentos ou as respostas.

## Perfis

Cada perfil define:

- contexto de uso apresentado ao agente;
- estado habilitado ou desabilitado;
- perfil de vault, entrada e campo que contêm o API Token;
- `zone_id` padrão opcional.

Quando existe um único perfil habilitado, as ferramentas o selecionam implicitamente. Com múltiplos perfis, `cloudflare.list_profiles` apresenta somente seus nomes e contextos, e as demais ferramentas exigem `profile`.

## Operações

O módulo permite listar e consultar zonas; listar, consultar, criar, atualizar, substituir e remover registros DNS; exportar e importar registros; e consultar o uso de DNS. Criação, atualização, substituição, remoção e importação exigem `confirm=true`.

O `zone_id` informado na chamada tem precedência sobre o padrão do perfil. Nenhum estado operacional da integração é gravado no workspace: configuração e referências de credencial permanecem em `configs/mcp/`.

> [!IMPORTANT]
> Conceda ao API Token somente as permissões e zonas necessárias. O servidor não aceita API Key global nem credenciais OAuth para esta integração.

## Catálogo e túneis externos

Em **Configurações > Integrações > Cloudflare > Executável**, use **Localizar automaticamente** para buscar o `cloudflared` no ambiente do daemon e na pasta gerenciada da instância. O seletor reúne instalações disponíveis, incluindo a versão gerenciada anterior quando presente. Para indicar outra instalação, abra **Informar caminho manualmente** e verifique o caminho completo antes de selecionar. **Executar diagnóstico** abre um diálogo com o resultado de cada verificação.

As três abas usam notificações para responder às ações. A seleção e a instalação de executáveis mostram o impacto nos conectores na confirmação, antes de qualquer alteração. Se a consulta de andamento falhar, **Consultar novamente** consulta a operação já iniciada.

Em **Contas e Zonas > Incluir conta**, informe um alias, o Account ID e o perfil do KeePass. A entrada sugerida segue o padrão `<Shikigami>/Serviço/Cloudflare:Conta:<alias>:TunnelApiToken` e pode ser personalizada. Informe o API Token para gravá-lo no campo Password do KeePass ou escolha uma entrada que já tenha a credencial. O catálogo conserva apenas o perfil e o caminho da entrada.

**Testar acesso** consulta a listagem de túneis da conta com a credencial informada. O teste usa a permissão de leitura de Cloudflare Tunnel e funciona também para contas com uma lista vazia. **Salvar conta** valida o acesso novamente antes de criar o cadastro. A administração de túneis exige as permissões de escrita correspondentes. [Listar túneis na API da Cloudflare](https://developers.cloudflare.com/api/resources/zero_trust/subresources/tunnels/subresources/cloudflared/methods/list/)

O link **Localizar Account ID e Zone ID** abre a documentação oficial em outra aba. **Importar publicação atual** lê a zona da publicação integrada e cadastra localmente a conta, a zona e o hostname reservado para Mini Apps. Mantém o vínculo do Gateway e reaproveita as referências do KeePass. No terminal, **F. Cloudflare > C. Catálogo Cloudflare** usa o mesmo cadastro.

Se a importação indicar que `cloudflare-management` não está registrado, o daemon em execução ainda não oferece o serviço de gestão. Reinicie o daemon para carregar a versão instalada e tente importar novamente. [Controle do daemon](daemon-lifecycle.md)

Em **Túneis e rotas**, cadastre uma origem HTTP(S) alcançável pelo conector, escolha ou crie um túnel na conta da zona e vincule um hostname. A confirmação aplica a prévia de ingress e DNS. Inicie o conector local no inventário de túneis para encaminhar o tráfego pela instância. **Testar rota** separa a configuração remota, o conector, a origem e o HTTPS público. Parar o conector local conserva a rota. Para retirar a publicação, confirme a prévia de retirada da rota.

O agente pode consultar o catálogo e operar hostnames, túneis, conectores e rotas externas pelos comandos `cloudflare_management.*`. Inicie o serviço `cloudflare-management` antes das operações MCP e habilite-o para retomada após reinício. Acompanhe as ações de rede por `operation_status` e conserve o `preview_id` para aplicar ou restaurar mudanças. As origens e referências KeePass são cadastradas pelo operador. A publicação integrada do Gateway é administrada em **Serviços > Mini Apps**. [Publicação integrada](publicacao-externa.md)
