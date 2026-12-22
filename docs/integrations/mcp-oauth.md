# Serviço Callbacks e OAuth das integrações MCP

Callbacks recebe os retornos de autorização e exibe o resultado no navegador. Os adaptadores MCP mantêm a identidade do provedor, a troca do código, as credenciais e o armazenamento de tokens. O agente apresenta a URL de consentimento no canal atual e acompanha a sessão no daemon.

O material TLS local do listener fica em `state/daemon/services/callbacks/tls/`. O layout de estado v7 move as chaves e os certificados existentes sem trocar a CA. Depois da migração, o lançador HTTPS da Web UI precisa ser reiniciado para ler o novo caminho.

## Endereços e requisitos

Na Web UI, abra **Configurações › Geral › Hosts da aplicação › OAuth e Callbacks**. O host de retorno é compartilhado pelos MCPs com OAuth remoto, mesmo quando se acessa o painel por outro domínio.

Se o serviço estiver parado ou desabilitado, use **Habilitar e iniciar Callbacks**. A ação também habilita a retomada nas próximas inicializações do daemon. No terminal, a opção equivalente fica em **Daemon › Callbacks › Habilitar e iniciar**. Se o daemon estiver indisponível, confira **Serviços › Daemon** antes de voltar à tela de hosts.

1. Selecione um host HTTPS direto da Web UI ou um túnel ativo e provisionado com destino à interface da instância. Os endereços dedicados a Mini Apps ficam fora da seleção. Se houver uma única opção e nenhuma preferência anterior, o Supervisor a seleciona automaticamente.
2. Use **Testar** para verificar a rota HTTPS até Callbacks. Quando o servidor só alcançar um endereço local, use **Validação externa**. Abra o link em um navegador de outra rede e confirme no painel em até dois minutos. O serviço verifica o recebimento do desafio e o operador confirma o uso da rede externa.
3. Use **Salvar** para fixar a escolha. O teste não altera o vínculo salvo. Confira **Host em uso** após a próxima atualização do Supervisor. Em **URLs de retorno dos MCPs**, copie a URL do provedor e registre o endereço no aplicativo OAuth. Nos perfis com campo de retorno explícito, atualize também esse campo. Google e Spotify usam diretamente o host publicado.

> [!IMPORTANT]
> A prova pública da rota vale por 24 horas. Repita a validação quando ela vencer ou a definição do host ou a revisão do túnel mudar. Um host escolhido explicitamente permanece salvo mesmo indisponível. Nesse caso, o serviço aguarda uma prova válida para voltar a usá-lo. Conclua autorizações pendentes antes de trocar de domínio e atualize as URIs no provedor e nos perfis afetados.

O lançador HTTPS encaminha as rotas abaixo, a página `/oauth/result/<sessionId>` e o desafio `/oauth/.well-known/onmyoji-host-proof/<nonce>` ao serviço local de Callbacks. A política de borda precisa permitir esses GETs e preservar o hostname. O navegador que abre o consentimento precisa alcançar o endereço, e o provedor pode exigir DNS público ou um domínio verificável. [Configuração dos hosts da Web UI](../setup.md#painel-administrativo)

| Integração | Caminho da URI de retorno |
| --- | --- |
| BTG Empresas | `/oauth/mcp/btg/callback` |
| E-mail remoto | `/oauth/mcp/email/callback` |
| Google | `/oauth/mcp/google/callback` |
| Mercado Livre | `/oauth/mcp/mercadolivre/callback` |
| Mercado Pago | `/oauth/mcp/mercadopago/callback` |
| Spotify | `/oauth/mcp/spotify/callback` |

A autenticação do painel se aplica às páginas e APIs administrativas. O callback usa o estado OAuth de sua própria sessão, com o hostname validado pelo proxy HTTPS. A prova da rota confirma a chegada ao serviço. A autorização com o provedor verifica a configuração específica do aplicativo.

### Diagnóstico de um erro 503

O painel consulta o serviço no daemon e verifica a conexão HTTPS local com a CA da instância antes de liberar **Testar** ou **Gerar link**. Essa verificação independe do host em uso, que pode estar vazio antes da primeira prova. É possível salvar a preferência e copiar a prévia das URLs enquanto o serviço está indisponível.

Se o link já emitido mostrar **Serviço de retorno indisponível**, a Web UI recebeu o pedido e falhou ao encaminhá-lo. Confira o serviço e gere outro link. Se a falha persistir, verifique o registro em `state/daemon/runtime/logs/callbacks.log`, a disponibilidade de `127.0.0.1:39393` e o material TLS em `state/daemon/services/callbacks/tls/`. A porta é interna e deve permanecer em loopback.

> [!NOTE]
> Abrir a página inicial da Web UI comprova apenas o acesso ao painel. A validação externa exige que o serviço Callbacks receba o desafio correto antes de **Confirmar**.

## Atualização e compatibilidade

O catálogo guarda o alias em `bindings.callbacks.preferred_host` de `configs/public-hosts.json`. Escolher um túnel cria sua referência e o vínculo na mesma revisão. Sem preferência, uma instalação com `origins` em `configs/web-ui/hosts.json` conserva `oauth_origin` ou a origem única da lista. Várias origens antigas sem escolha exigem seleção. Na ausência desses cadastros, o lançador HTTPS ativo ainda fornece o endereço de compatibilidade. **Remover preferência** volta à resolução automática. A configuração local do E-mail permanece no setup.

Quando a entrada usa o Gateway integrado, mantenha o listener `oauth` habilitado. Sem uma origem global no Gateway, somente os GETs de retorno registrados de Callbacks preservam a autoridade do pedido além das rotas de prova. Callbacks confere a origem publicada e a URI exata da sessão.

Na primeira abertura do registro do Gateway após a atualização, a reserva `oauth` passa de `mini-apps` para `callbacks`, preservando habilitação ou remoção. O estado de retomada de Callbacks herda a preferência anterior de Mini Apps até ser salvo separadamente. O broker usa `state/daemon/services/callbacks/oauth/sessions.sqlite3`. O layout v9 preserva o banco ativo e seus registros ao migrar de `configs/`. Se houver bancos de Callbacks e de MiniApps, mantém o de Callbacks ativo e arquiva o de MiniApps ao lado. Tokens e referências de cofre seguem nos perfis MCP.

Em um rollback de código, use a versão anterior do Gateway para remover a reserva `oauth` de `callbacks` e restaurar a reserva de `mini-apps` se ela estava habilitada ou desabilitada. Preserve o estado anterior de remoção quando esse era o estado da rota. [Publicação externa](../../onmyoji-daemon/docs/publicacao-externa.md#contrato-de-listeners)

## Comandos para o agente

```powershell
python -B -m onmyoji_daemon.cli --onmyoji-root <CODEX_HOME> callbacks oauth info --profile <perfil>
python -B -m onmyoji_daemon.cli --onmyoji-root <CODEX_HOME> callbacks oauth start --profile <perfil> --confirm
python -B -m onmyoji_daemon.cli --onmyoji-root <CODEX_HOME> callbacks oauth status --session-id <id>
python -B -m onmyoji_daemon.cli --onmyoji-root <CODEX_HOME> callbacks oauth cancel --session-id <id> --confirm
```

Escolha o adaptador com `--integration` seguido de `btg` (padrão), `email`, `google`, `mercadolivre`, `mercadopago` ou `spotify`. A CLI `mini-apps oauth` e o RPC `mini-apps.oauth.*` permanecem como aliases. As ferramentas MCP `mini_apps.oauth_*` continuam destinadas ao BTG.

`info` retorna callback esperado, URI configurada e `redirectMatches`. `start` exige autorização explícita, devolve sessionId, authorizationUrl, callbackUrl, expiresIn e status. Apresente authorizationUrl no canal atual sem abrir navegador no servidor. A infraestrutura não envia mensagens externas nem notificações sozinha.

`status` e `cancel` usam o ID local; `profile` é opcional para conferir o contexto. A consulta administrativa usa RPC autenticado do daemon; não há endpoint público que retorne perfil, token ou credenciais.

## Sessão e retorno

Estados: creating, awaiting, processing, completed, denied, cancelled, expired, failed e interrupted. Sessões duram no máximo 10 minutos antes do retorno, conforme o adaptador. Apenas uma sessão ativa por integração MCP/perfil é permitida; perfis distintos podem autorizar simultaneamente.

O callback aceita GET com exatamente um state e um code, ou um error do provedor. access_denied encerra como denied; outros erros encerram como failed sem expor a mensagem externa. Um issuer `iss` recebido precisa coincidir com o esperado; adaptadores que declarem `requireIssuer=true` exigem sua presença antes de trocar um código. Uma resposta de erro com state válido pode encerrar a sessão sem issuer, pois não realiza troca de tokens. O state é aleatório e vincula a resposta ao perfil, à URI, à configuração e à sessão. A reivindicação da sessão é atômica; um código recebido nunca é reexecutado após retorno repetido ou reinício.

A URI/issuer/binding do adaptador são conferidos novamente antes da troca. Se o perfil mudou, a sessão falha sem trocar o código. O adaptador recebe o código somente por stdin de um subprocesso local fixo; URLs, comandos e arquivos arbitrários não podem ser fornecidos pelo agente para escolher o receptor.

Após o processamento, Callbacks redireciona para `/oauth/result/<sessionId>`, removendo code/state da URL da página final. A página informa o resultado e orienta voltar ao painel ou ao chat conforme a integração. Usa no-store, no-referrer, CSP sem recursos externos e bloqueio de enquadramento. O listener OAuth e o proxy da Web UI omitem query strings OAuth de seus logs. Aplique o mesmo critério ao configurar logs de borda.

Callbacks inválidos não consomem uma sessão válida. Sessões em processamento interrompidas por mais de 5 minutos ficam interrupted; não retomam a troca automaticamente. Falha após o provedor consumir o código ou gravar o token exige conferir a situação pelo adaptador MCP, sem repetir o callback. Cancelamento bloqueia o retorno primeiro; se a limpeza de estado falhar, status informa cancellation_cleanup_failed.

## Google e Spotify pela Web UI

Em **Configurações › MCP: Integrações**, abra [Google](../../onmyoji-daemon/docs/mcp-google.md) ou [Spotify](../../onmyoji-daemon/docs/mcp-spotify.md). O painel mostra o retorno HTTPS em uso e os escopos solicitados. É possível cadastrar o perfil inativo antes de publicar o host. [Fluxo de consentimento no painel](../../webui/docs/ui-guide.md#google-e-spotify)

Na geração do link, o painel confere a revisão do catálogo e a URI exibida. O broker confirma a URI com a publicação vigente. Ao descrever esses dois adaptadores, envia em `redirectUri` a primeira URL publicada. Assim os perfis continuam compatíveis com o callback local do setup. Uma divergência de host, perfil ou credenciais impede a conclusão com dados diferentes dos autorizados.

Os adaptadores usam Authorization Code com PKCE S256. Cada sessão dura até dez minutos. O verificador permanece em um campo protegido da entrada KeePass, `Onmyoji.google.OAuth.Pending` ou `Onmyoji.spotify.OAuth.Pending`. O adaptador limpa a pendência ao cancelar ou consumir a sessão e descarta pendências vencidas na próxima tentativa. Uma nova autorização substitui o token de renovação somente após uma troca bem-sucedida e uma nova conferência do destino no cofre.

## Contrato dos adaptadores

Fonte: `onmyoji_daemon.mcp.btg.oauth_adapter`, executada no runtime privado do MCP. O broker restringe cada integração a um módulo e caminho registrados no código.

O gateway executa o módulo com o Python privado do MCP e `--onmyoji-root <CODEX_HOME>`. Um objeto JSON v1 chega pelo stdin. A saída deve ser exatamente `{ "ok": true, "data": {...} }` ou um erro sanitizado. Operações:

| action | Entrada adicional | Saída |
| --- | --- | --- |
| describe | profile | issuer, authorizationEndpoint, redirectUri, storage_root, binding; requireIssuer opcional |
| start | profile, state, sessionId, redirectUri | authorizationUrl e expiresIn entre 30 e 600 segundos |
| complete | profile, code, state, sessionId, redirectUri | authenticated=true somente após validar/persistir a autorização |
| cancel | profile, sessionId | Confirmação de limpeza da sessão correspondente, sem revogar outros tokens |

`binding` é uma impressão da configuração não secreta relevante: aplicativo, ambiente, conta/tenant, redirect e referências ao vault. O módulo inclui todas as mudanças que invalidem a sessão. O endpoint de autorização declarado deve ser HTTPS e corresponder à URL devolvida; os parâmetros state, redirect_uri e response_type=code são conferidos pelo gateway.

O adaptador mantém o vínculo local no cofre, valida a sessão antes da troca, protege concorrência, nunca expõe tokens em stdout/stderr e retorna authenticated apenas quando a autorização está salva. Rotação/revogação e fluxos não compatíveis com Authorization Code GET não estão implementados pelo gateway nesta versão.

## BTG Empresas

Perfis MCP usam `oauth_mode="remote"`. Configure `redirect_uri` com o callback retornado por `btg.get_oauth_callback` e cadastre-o no BTG. A chamada `btg.start_authorization` com `confirm=true` cria a sessão em Callbacks. `btg.get_authorization_status` acompanha o resultado; `btg.cancel_authorization` encerra a sessão. `btg.get_auth_status` informa somente metadados locais do vault.

O adaptador exige o issuer do BTG no retorno com código, preserva tokens existentes ao cancelar e confere empresa/conta consentidas antes de substituir os tokens. Segredos e verifier continuam no KeePass. O monitor de pagamentos não recebe callbacks nem executa OAuth.

Para Banking, o aplicativo BTG precisa ser confidencial. PKCE adicional no aplicativo confidencial e os scopes escolhidos precisam ser validados na homologação; criar aplicativo público não habilita Banking. [Características BTG](https://developers.empresas.btgpactual.com/docs/starting-doc/Integrando/Aplicativos/Caracter%C3%ADsticas).

## Validação

Os testes locais cobrem os seis retornos por HTTPS com Mini Apps parado, o encaminhamento pelo hostname da Web UI, a proteção contra repetição e a transferência do listener. Para Google e Spotify também exercitam o painel, o RPC, os adaptadores e um KeePass descartável com as respostas dos provedores simuladas.

```powershell
python -B -m pytest onmyoji-daemon/tests/test_mcp_oauth_broker.py onmyoji-daemon/tests/test_miniapps_publication.py onmyoji-daemon/tests/test_public_hosts_oauth.py onmyoji-daemon/tests/test_callback_publication.py tests/test_web_panel_launcher.py tests/test_public_host_validation.py tests/test_web_public_hosts_http.py -q
python -B -m pytest onmyoji-daemon/tests/test_mcp_profile_oauth.py onmyoji-daemon/tests/test_mcp_web_oauth.py onmyoji-daemon/tests/test_mcp_oauth_web_profiles.py tests/test_web_mcp_oauth_http.py -q
```

A homologação real usa o provedor e o perfil de cada integração na instância. [Diretrizes OAuth](https://www.rfc-editor.org/rfc/rfc9700.html).
