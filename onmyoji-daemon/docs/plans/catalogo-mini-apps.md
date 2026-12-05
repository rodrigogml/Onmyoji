# Catálogo e publicação de Mini Apps

O agente poderá publicar mini sites, painéis e ferramentas a partir de diretórios do workspace. A Web UI terá **Mini Apps** no menu principal, com o catálogo das aplicações disponíveis para a conta autenticada. A configuração do serviço, do hostname e do túnel continua em **Serviços > Mini Apps**.

## Endereços e acesso

Cada app terá um identificador interno estável e um slug único por instância. A página de abertura ficará no próprio hostname da Web UI, em `/apps/<slug>`. Um atalho na raiz, como `/<slug>`, pode ser avaliado depois. Ele precisaria respeitar os caminhos reservados do portal e do Gateway. O catálogo poderá mostrar título, descrição, dono, versão ativa, estado e as ações disponíveis para a conta.

Salvar um app, disponibilizá-lo no menu e publicar uma URL externa são operações distintas. Um app novo começa privado. A política da instância determina quem pode publicar e despublicar a URL externa e quais modos de acesso pode usar. Um link protegido com autenticação e uma URL anônima são opções distintas. Desabilitar a URL externa preserva o acesso autorizado pelo catálogo.

O catálogo é próprio de cada Shikigami. A Web UI consulta os metadados necessários e autoriza cada abertura. O caminho privado tem o mesmo alcance de rede do painel. Quando o painel só está disponível na rede interna, a abertura também fica restrita a essa rede. Quando o painel estiver publicado em um hostname fixo ou túnel, a abertura funciona pelo mesmo hostname e exige a sessão autorizada. A URL externa independente é opcional e tem sua própria política de acesso.

## Fonte e versão publicada

| Elemento | Responsabilidade |
| --- | --- |
| Diretório de origem | O agente edita as fontes em um subdiretório do workspace configurado. |
| Diretório publicável | O agente indica a saída estática, como `public/` ou `dist/`. O serviço valida os arquivos publicáveis e os limites da publicação. |
| Versão ativa | O serviço guarda uma cópia validada em área gerenciada do workspace, ativa a versão inteira e mantém a anterior para recuperação. |
| Registro operacional | O serviço guarda slug, proprietário, metadados, estado, permissões, versão ativa e eventos no seu registro local. |

Publicar por referência, como hoje, tem baixo custo de armazenamento e reflete mudanças rapidamente. Uma versão validada mantém a mudança local em prévia até a publicação, permite voltar a uma versão conhecida e facilita identificar os arquivos enviados. Em contrapartida, exige espaço e uma política de retenção. A primeira versão do catálogo deve prever recuperação após falha ou interrupção de um publish.

## Servir o conteúdo

O serviço HTTP de Mini Apps pode começar servindo HTML, CSS, JavaScript, imagens e outros assets da versão ativa. A entrega usa apenas arquivos da publicação. A leitura fica confinada ao diretório aprovado, com rejeição de links que escapem da raiz, listagem de diretório desabilitada e limite de tamanho. Aplicações que usam navegação no cliente podem declarar um fallback de navegação para o `index.html`. O Gateway pode encaminhar a publicação externa pelo túnel existente quando a política de host e caminho permitir.

> [!IMPORTANT]
> A rota `/apps/<slug>` pertence à Web UI. JavaScript escrito pelo agente deve rodar com uma origem diferente da sessão e das APIs administrativas, mesmo quando aparece dentro da página de abertura do app.

Uma forma de preservar o endereço do portal é renderizar a página de abertura em `/apps/<slug>` e apresentar o conteúdo em um iframe com sandbox e permissões mínimas. Se os assets forem entregues pelo mesmo hostname, o iframe deve manter uma origem opaca e bloquear acesso direto autenticado a documentos ativos como páginas do portal. Esse modo limita recursos que precisam de origem própria, como armazenamento persistente. Uma origem dedicada para os apps permite abrir em nova aba ou integrar dentro da página de abertura. Se for necessário isolar os apps entre si, cada app pode ter sua própria origem. O controle de acesso pode trocar a sessão do portal por uma credencial de abertura curta e restrita ao app.

Uma publicação externa reutilizável exige validar o hostname recebido e o prefixo permitido. Hoje o Gateway reserva o primeiro segmento do caminho por serviço e a publicação integrada usa uma origem pública. Adicionar outro hostname ao Tunnel exige uma política de roteamento que vincule essa origem às rotas autorizadas. [Contrato de listeners](../publicacao-externa.md#contrato-de-listeners) · [Gateway HTTP](../../src/onmyoji_daemon/gateway/component/proxy.py)

## Aplicações com código de servidor

O modo inicial atende minisites e webapps que executam no navegador. Antes de oferecer execução no servidor, identifique quais apps precisam de banco, tarefas em background ou APIs próprias. Uma primeira extensão pode oferecer APIs administradas com permissões por app e segredos resolvidos pelo serviço.

Um runtime completo exige um processo ou contêiner sem privilégios por aplicação, com diretório gravável próprio, limites de CPU e memória, rede de saída controlada e ciclo de implantação e recuperação. PHP, Python e outros runtimes podem usar esse modelo atrás do Gateway. Caso um app precise de PHP, a publicação externa deve usar um servidor próprio para produção. O servidor embutido `php -S` serve a prévias e testes locais. A revisão de arquivos existente continua como aplicação operacional confiável, sob o contrato atual. [Manual do PHP](https://www.php.net/commandline.webserver) · [Revisão de arquivos](../file-review.md)

## Callbacks

Callbacks recebe OAuth das integrações no hostname da Web UI e preserva o caminho legado pelo Gateway integrado enquanto estiver disponível. Cada integração conserva o caminho e o contrato com seu provedor. Os Mini Apps atuais também podem declarar `public_callbacks` sob `/a/{id}/...`. A migração desses endpoints depende de inventário de uso e de compatibilidade com quem os chama. [OAuth remoto](../../../docs/integrations/mcp-oauth.md) · [Gateway Mini Apps](../mini-apps.md)

Uma etapa posterior pode registrar webhooks de integrações em `/callbacks/integracoes/<integracao>/<nome>`, callbacks criados sob demanda por agentes em `/callbacks/agentes/<agente>/<nome>` e callbacks vinculados a Mini Apps em `/callbacks/apps/<app>/<nome>`. A identidade e a permissão de escrita pertencem ao dono de cada rota. Integrações registram suas rotas pelo próprio código e agentes administram as suas pelo RPC autorizado. Cada cadastro define método, dono, estado, verificação de autenticidade e handler interno permitido. OAuth usa a sessão do broker. Webhooks podem exigir assinatura, limites, deduplicação e retentativas conforme o contrato. Renomear um app no catálogo preserva a URL do callback cadastrado no provedor.

## Entregas e aceite

| Entrega | Critério de aceite |
| --- | --- |
| Callbacks OAuth | Autorizar com Mini Apps parado, mantendo a URI já cadastrada. Conferir disponibilidade e reversão da migração. |
| Catálogo privado e publicação estática | Criar pelo agente, abrir pelo menu após login, validar acesso remoto autorizado e trocar ou restaurar uma versão sem desligar o serviço. Conferir que o conteúdo do app fica fora da origem administrativa. |
| Publicação externa por app | Disponibilizar um app pelo túnel com política explícita. Encerrar a exposição sem perder o acesso privado. |
| Webhooks e execução no servidor | Aplicar o primeiro contrato real de webhook ou de backend. Verificar isolamento e recuperação conforme os recursos habilitados. |
