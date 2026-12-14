# Cloudflare no MCP interno

O MCP usa o cadastro de **Configurações → Cloudflare → Contas e Zonas**. Em **Configurações → Cloudflare → MCP**, selecione as contas para consulta de túneis, marque as zonas cujo DNS o agente pode acessar e salve. A seleção inicial é vazia. Cada zona exige a seleção da sua conta. Alterar a identidade de uma zona invalida sua seleção anterior.

O daemon valida a seleção a cada chamada. Para DNS, ele resolve no KeePass o token próprio da zona ou o token da conta, conforme o cadastro. As permissões do token determinam quais operações a Cloudflare aceita na zona selecionada.

| Operação | Como chamar |
| --- | --- |
| Descobrir zonas | `cloudflare.list_zones` lista as zonas publicadas e aceita `account` como filtro opcional. |
| Consultar zona e DNS | `get_zone`, `list_dns_records`, `get_dns_record`, `get_dns_usage` e `export_dns_records` recebem o alias em `zone`. Use `record_id` para um registro específico. |
| Alterar DNS | `create_dns_record`, `update_dns_record`, `replace_dns_record`, `delete_dns_record` e `import_dns_records` exigem `zone` e `confirm=true`. Informe o objeto `body` quando a operação recebe dados. |
| Consultar túneis | `cloudflare.status` consulta o inventário selecionado. Com o serviço `cloudflare-management` em execução, `list_tunnels` recebe o alias em `account`. Use o `operation_id` em `operation_status` para acompanhar a consulta. |

A exportação devolve texto BIND em `data`. Para importar, informe o texto em `body.file` e, opcionalmente, `body.proxied`. A importação BIND fica indisponível nas zonas com DNS reservado a publicações da instância. Para alterações nos registros reservados, use a configuração do túnel. [Importação e exportação na Cloudflare](https://developers.cloudflare.com/dns/manage-dns-records/how-to/import-and-export/)

## Catálogo e túneis externos

Em **Configurações > Integrações > Cloudflare > Executável**, o seletor já mostra as versões do executável em uso, da seleção anterior e das instalações gerenciadas presentes em `state/daemon/services/cloudflare-tunnel/bin/`. Ao selecionar uma versão do histórico gerenciado, o painel confere o SHA-256 da release oficial. Use **Localizar e verificar** para buscar outras instalações no ambiente do daemon. Quando a verificação falha, o painel informa o caminho e o motivo. Para usar outra instalação fora de `configs/`, abra **Informar caminho manualmente** e verifique o caminho completo antes de selecionar. **Executar diagnóstico** abre um diálogo com o resultado de cada verificação.

Em **Instalação atual**, use **Atualizar**, ao lado de **Executar diagnóstico**, para aplicar a versão estável oficial ao executável em uso. Uma instalação gerenciada ativa a nova versão no diretório gerenciado. Uma instalação externa é atualizada no próprio caminho e exige permissão de gravação para o Daemon. O painel e o seletor exibem a versão confirmada pelo Onmyōji enquanto o arquivo corresponder à release verificada. Os conectores supervisionados que usam esse executável retomam a conexão após a troca.

Em **Instalação gerenciada**, **Instalar versão oficial** aparece enquanto não houver um executável gerenciado. **Desinstalar** remove, após confirmação, as versões instaladas pelo Onmyōji. A desinstalação fica indisponível enquanto os conectores usam a instalação gerenciada e preserva os executáveis do sistema e os caminhos manuais.

As três abas usam notificações para responder às ações. A seleção, instalação e atualização de executáveis mostram o impacto nos conectores na confirmação. Se a consulta de andamento falhar, **Consultar novamente** consulta a operação já iniciada.

Em **Contas e Zonas > Incluir conta**, informe um alias e selecione o perfil KeePass. O alias é obrigatório, único e normalizado em kebab-case. Por exemplo, `Minha Conta` gera `minha-conta` em `<Shikigami>/Serviço/Cloudflare:Conta:minha-conta`. Marque **Personalizar entrada** para indicar outro caminho.

Clique em **Validar KeePass** antes de informar credenciais. Se a entrada estiver vazia, a validação libera os campos Account ID e API Token. Se houver valores, a substituição libera os dois campos em branco. Quando os dois valores têm formato válido, também é possível reutilizá-los. Nesse caso, os campos ficam desabilitados, com máscaras fixas. O Account ID corresponde a **Usuário** e o API Token a **Senha** no KeePass. Se o perfil ou a entrada mudarem, valide novamente.

Na inclusão, **Testar acesso** e **Salvar conta** usam a credencial escolhida, seja a do KeePass ou a digitada. **Salvar conta** executa o teste antes de gravar. Se a Cloudflare recusar ou ficar indisponível, o diálogo mostra o motivo e oferece **Salvar mesmo assim**. A confirmação vale por tempo limitado e para os dados testados. As permissões exigidas pelas operações de DNS e túneis são verificadas nos respectivos fluxos. [Verificar token de conta](https://developers.cloudflare.com/api/resources/accounts/subresources/tokens/methods/verify/) · [Consultar detalhes da conta](https://developers.cloudflare.com/api/resources/accounts/methods/get/)

A lista de contas mostra o alias e as ações **Editar**, **Testar** e **Excluir**. O teste na lista usa a referência salva. No diálogo de edição, **Testar** usa o perfil e a entrada escolhidos no formulário. **Salvar** registra a referência, enquanto **Cancelar** descarta a edição.

**Excluir** pede confirmação e oferece a opção de remover também a entrada do KeePass. Por padrão, a exclusão é só do catálogo local e preserva a credencial. Remova os vínculos da conta com zonas, túneis ou publicações antes de excluí-la. Uma entrada KeePass usada por outra conta, zona ou configuração Cloudflare da instância é protegida contra exclusão. Ao remover uma entrada, o KeePassXC segue as regras da lixeira do cofre. [Manual do KeePassXC CLI](https://github.com/keepassxreboot/keepassxc/blob/develop/docs/man/keepassxc-cli.1.adoc#commands)

O link **Localizar Account ID e Zone ID** abre a documentação oficial em outra aba. No terminal, **F. Cloudflare > C. Catálogo Cloudflare** usa o mesmo catálogo.

Em **Zonas > Incluir zona**, informe o domínio, selecione a conta e preencha o Zone ID. O domínio identifica a zona na tabela e deve ser único no catálogo. Por padrão, a zona usa o API Token da conta selecionada. Para usar uma credencial específica, marque **Usar token próprio da zona** e escolha o perfil KeePass que contém o token no campo **Senha**. A **Entrada KeePass** acompanha o domínio no formato `<Shikigami>/Serviço/Cloudflare:Zona:example.com`. Marque **Personalizar entrada** para informar outro caminho.

No diálogo, **Testar acesso** consulta o Zone ID digitado, verifica o domínio e a conta escolhidos e confirma a leitura dos registros DNS com o API Token correspondente. Na tabela, usa os dados salvos. O teste pode ser feito antes de incluir a zona ou gravar uma edição. **Salvar zona** registra o domínio, o Zone ID e a fonte do token no catálogo. Os tokens ficam no KeePass. [Detalhes de zona na API](https://developers.cloudflare.com/api/resources/zones/methods/get/) · [Listagem de registros DNS na API](https://developers.cloudflare.com/api/resources/dns/subresources/records/methods/list/)

Quando uma zona antiga referencia a entrada padrão por domínio e essa entrada está ausente, o cadastro continua acessível com o token da conta. Na edição, selecione **Usar token próprio da zona** para gravar uma referência específica.

A lixeira na tabela pede confirmação para excluir a zona do catálogo local. A operação preserva o KeePass e a zona no Cloudflare. Retire os vínculos com hostnames e publicações da instância antes de excluir a zona.

Abra **Configurações → Cloudflare → Túneis** para gerenciar os túneis e conectores da instância. Em **Incluir túnel**, informe o nome curto do host e selecione um domínio do catálogo. O painel mostra o DNS completo antes de salvar. O nome curto aceita letras, números e hífens internos. Para usar a interface web da instância, escolha **Apontar para a interface web de** seguido do nome da instância. Em **Túnel de redirecionamento**, informe o endereço HTTP(S) do servidor de destino, com IP ou nome DNS e porta opcional.

O salvamento valida o hostname, a zona e o formato do destino. Cada hostname completo pode ter uma única definição de túnel, incluindo nomes que só diferem em maiúsculas ou minúsculas. O cadastro começa **Inativo**. Confirme a primeira ativação pelo ícone na coluna **Ações** para autorizar a publicação do hostname. O serviço de gestão da instância instala a regra de encaminhamento do túnel, registra o CNAME e inicia o conector. A ativação habilita a retomada pelo Supervisor após reiniciar o daemon.

Se faltar uma conta ou um domínio, **Incluir túnel** avisa no clique e indica onde configurar o requisito. Se faltar o executável, o diálogo indica onde selecionar ou instalar o `cloudflared`. Com o catálogo configurado, você pode salvar o túnel como **Inativo** e preparar o executável antes de ativá-lo.

**Status** exibe a saúde verificada. Entre **Testar** e **Excluir**, o ícone verde indica **Ativo** e o vermelho indica **Inativo**. O daemon confere periodicamente os túneis ativos e retoma conectores e publicações gerenciadas quando necessário. **Testar** abre o diagnóstico da zona, do DNS e ingress na Cloudflare, do conector, do destino e dos acessos públicos HTTP e HTTPS.

Cada etapa pode oferecer correções para o que foi verificado, como restaurar uma regra de ingress, redirecionar o CNAME do hostname ou reiniciar o conector supervisionado. A confirmação identifica o recurso e o efeito da mudança. O daemon confere novamente a configuração antes de agir e repete o diagnóstico após a execução. Use **Testar novamente** para obter opções atualizadas quando o catálogo ou o recurso mudar. Se a zona, o destino ou um processo iniciado fora da instância precisar de intervenção, a etapa indica onde revisar.

**Editar** abre o cadastro com os valores atuais. **Inativar** interrompe o conector e retira a publicação gerenciada, conservando o cadastro e a identidade do túnel para reativação. **Excluir** pede confirmação e também remove o túnel criado pela instância na Cloudflare. Uma operação interrompida mantém o vínculo necessário para tentar de novo. A Cloudflare exige que todas as conexões do túnel tenham terminado antes da exclusão. [Exclusão de túnel na API da Cloudflare](https://developers.cloudflare.com/api/resources/zero_trust/subresources/tunnels/subresources/cloudflared/methods/delete/)

Em **Exclusão pendente**, use **Concluir exclusão** para retomar a operação. Quando a Cloudflare já registra a exclusão do mesmo Tunnel ID na conta vinculada, o daemon conclui a limpeza local sem repetir a exclusão remota. Para um túnel ainda ativo, divergências de identidade ou de origem da configuração mantêm o cadastro pendente até a verificação. [Consulta de túnel na API da Cloudflare](https://developers.cloudflare.com/api/tunnels/methods/get/)

**Abrir**, identificado pelo ícone de link externo, abre o endereço HTTPS do hostname cadastrado em uma nova aba. Quando as ações passam para a linha abaixo do status, a lista de túneis exibe os botões como ícones alinhados à direita. Cada botão mantém seu nome para tecnologias assistivas.

Para a **interface web da instância**, o daemon usa a origem registrada pelo lançador HTTPS. O arquivo de estado contém o endereço de escuta e a cadeia pública de certificados, e o túnel verifica o certificado ao conectar. O painel continua exigindo a conta administrativa. O lançador precisa estar em execução durante o uso da interface publicada.

Em **Configurações → Cloudflare → Consultas**, selecione uma conta para consultar os túneis remotos. Cada linha representa um túnel da conta, com nome, ID e estado na Cloudflare. A coluna **Configuração** indica onde ficam as regras de encaminhamento, na Cloudflare ou no servidor do conector. Um túnel pode atender vários hostnames e pode ter sido cadastrado fora do Onmyōji. [Listagem de túneis na API da Cloudflare](https://developers.cloudflare.com/api/resources/zero_trust/subresources/tunnels/subresources/cloudflared/methods/list/)

Para um túnel vinculado ao catálogo local, clique no ícone de túnel na coluna **Ações** para abrir o cadastro correspondente na aba **Túneis**. O inventário identifica a publicação reservada para Mini Apps como protegida.

Para um túnel externo, clique na lixeira para abrir a confirmação. O daemon consulta a conta, a identidade e as conexões atuais. Se houver conexões, pare o `cloudflared` na origem e verifique novamente, ou confirme a desconexão das réplicas pelo portal. A desconexão pode interromper o tráfego. Uma réplica em execução pode voltar a conectar, caso em que o portal mostra o bloqueio novamente. [Desconexão de réplicas na API da Cloudflare](https://developers.cloudflare.com/api/resources/zero_trust/subresources/tunnels/subresources/cloudflared/subresources/connections/methods/delete/)

A exclusão tem uma confirmação própria e exige permissão de escrita e conexões encerradas. Os registros DNS permanecem na zona e os hostnames que dependem do túnel podem deixar de responder. [Exclusão de túnel na API da Cloudflare](https://developers.cloudflare.com/api/resources/zero_trust/subresources/tunnels/subresources/cloudflared/methods/delete/)

Em **Registros DNS na Cloudflare**, selecione uma zona cadastrada. A consulta é paginada e pode ser filtrada por parte do hostname e pelo tipo de registro. A e AAAA apontam para IPs. CNAME aponta para outro nome, inclusive `<ID do túnel>.cfargotunnel.com` quando a publicação usa um túnel. A consulta usa o token de leitura da zona, conforme a fonte de credencial escolhida no cadastro. [Listagem de registros DNS na API da Cloudflare](https://developers.cloudflare.com/api/resources/dns/subresources/records/methods/list/)

Cadastre hostnames e origens HTTP(S) no terminal em **F. Cloudflare > C. Catálogo Cloudflare**.
