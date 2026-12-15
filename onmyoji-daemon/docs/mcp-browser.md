# MCP Navegador

O navegador dá a projetos da WebUI acesso a páginas públicas e a portais cadastrados. No Windows, o Gateway controla o Chrome instalado com Playwright em modo headless. As sessões do agente usam perfis próprios, administrados no workspace da instância. O Chrome pessoal pode permanecer aberto durante o uso.

## Configurar na WebUI

1. Em **Configurações › MCP: Ferramentas › Navegador**, confira a disponibilidade de Chrome, Playwright e SDK MCP. A instalação ou atualização do runtime do daemon prepara a biblioteca Playwright. O setup MCP prepara o SDK no mesmo runtime. O Chrome pertence à máquina Windows que executa o Gateway.
2. Para um portal, informe a URL inicial HTTPS e as origens HTTPS usadas pelo portal, pelo provedor de identidade e pelos recursos que a página precisa carregar. Abra a prévia e aponte os controles de cada etapa. Use **Navegar na prévia** para passar para outra página do fluxo. Os seletores também podem ser editados. Escolha um elemento da área autenticada para confirmar que o login terminou.
3. Desbloqueie **Cofres KeePass** e use **Carregar cofres** para vincular a entrada de usuário e senha e, se necessário, uma entrada TOTP separada. O cadastro guarda o perfil e o UUID de cada entrada. Quando a etapa tem TOTP e o cadastro indica apenas a entrada de login, o código vem dessa entrada.
4. Salve o portal, use **Testar login** e confira o resultado em **Autenticações recentes**. Depois selecione o projeto, conceda os portais e a navegação pública desejados e salve a configuração. A habilitação começa desativada.

Os envios de formulários nativos com credenciais exigem HTTPS e POST. Cada etapa vincula a origem dos campos à origem do envio. Depois de uma falha, a página é recarregada para remover os valores inseridos antes de permitir observação ou intervenção manual.

## Operar a sessão

- **Com aprovação**, opção inicial de cada portal, apresenta **Autorizar login** na conversa. O pedido vale para uma tentativa e expira em dois minutos. **Automática** usa a concessão já cadastrada. Uma sessão que ainda está autenticada é reutilizada.
- **Ver navegador** mostra a aba atual. **Assumir controle** pausa as ações do agente nessa sessão e encaminha mouse e teclado para a aba. **Devolver ao agente** retoma a automação. Fechar o painel durante o controle manual mantém a sessão pausada.
- Uma conversa por vez usa cada perfil persistente. Se outra conversa precisar do mesmo perfil, ela recebe o estado de sessão ocupada. Encerrar a sessão da WebUI ou deixá-la ociosa libera o navegador após o prazo de inatividade.
- Ao alterar ou suspender a concessão, o Gateway invalida as autorizações de transporte e encerra os navegadores afetados. O catálogo do Codex é atualizado ao retomar a sessão com o novo contexto.

## Integração e limites

O Gateway injeta o servidor `onmyoji_browser` por stdio quando admite uma conversa de projeto autorizado. Cada chamada precisa corresponder ao turno ativo dessa conversa. A lista de portais e operações recebe apenas referências. O backend resolve o KeePass e preenche os campos diretamente, com capturas e inspeção suspensas durante a operação.

A navegação pública usa um perfil temporário. Cada portal usa um perfil persistente ligado ao projeto, à origem e às referências KeePass. O proxy local valida os destinos de rede e aplica a política do contexto inclusive às conexões abertas após um redirecionamento. Apenas origens cadastradas podem alcançar serviços da rede privada.

> [!IMPORTANT]
> A proteção por projeto é aplicada na WebUI, no Gateway e no MCP. Uma execução que tem acesso irrestrito ao mesmo usuário do Windows pode alcançar recursos dessa conta pelo sistema operacional. Para isolar o cofre e o perfil também desse acesso, aplique uma identidade de execução separada ou um sandbox que bloqueie esses caminhos.
