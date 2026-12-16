# MCP Navegador

O navegador dá a projetos da WebUI acesso a páginas públicas e a portais cadastrados. No Windows, o Gateway usa Playwright em modo headless com o Chrome instalado ou com o Chromium preparado pela instância. As sessões do agente usam perfis próprios, administrados no workspace da instância. O Chrome pessoal pode permanecer aberto durante o uso.

## Configurar na WebUI

1. Em **Configurações › MCP: Ferramentas › Navegador**, avance pelo painel **Estado do navegador**. Quando houver componentes pendentes, use **Preparar navegador**. A WebUI acompanha a instalação do Playwright e do SDK MCP no ambiente local da instância, baixa Chromium quando falta Chrome e confirma a abertura e a captura da página. O daemon precisa estar ativo e ter conexão para a instalação.
2. Com **Conversas Web** disponíveis, clique em **Ativar navegador**. A primeira ativação testa o navegador quando o painel ainda não tem um resultado de teste bem-sucedido.
3. Em **Acesso por projeto**, selecione o projeto, conceda navegação pública e clique em **Salvar acesso**. Use **Abrir conversas** para seguir ao projeto. O KeePass é necessário para portais com login.

### Portais com login

1. Use **Novo portal** no catálogo. Informe o nome e o endereço HTTPS. A origem desse endereço é incluída automaticamente. Em **Identificador e origens autorizadas**, acrescente as origens usadas pelo provedor de identidade ou pelos recursos da página.
2. Desbloqueie **Cofres KeePass** na WebUI e clique em **Carregar cofres** no cadastro. Vincule a entrada de usuário e senha e, se necessário, uma entrada TOTP separada. Quando a etapa tem TOTP e o cadastro indica apenas a entrada de login, o código vem dessa entrada.
3. Abra a prévia. Use **Ação ao clicar na página** para alternar entre navegar e apontar os campos, botões e o elemento que confirma o login. É possível apontar vários elementos na mesma prévia. O cadastro também aceita os seletores manualmente.
4. Selecione um projeto em **Autorizar ao salvar** para cadastrar o portal e conceder o acesso na mesma operação. Para conceder ou rever o acesso depois, use **Acesso por projeto**. A ação **Testar login** fica na linha do portal e o resultado aparece em **Autenticações recentes**.

Os envios de formulários nativos com credenciais exigem HTTPS e POST. Cada etapa vincula a origem dos campos à origem do envio. Depois de uma falha, a página é recarregada para remover os valores inseridos antes de permitir observação ou intervenção manual.

## Operar a sessão

- **Com aprovação**, opção inicial de cada portal, apresenta **Autorizar login** na conversa. O pedido vale para uma tentativa e expira em dois minutos. **Automática** usa a concessão já cadastrada. Uma sessão que ainda está autenticada é reutilizada.
- **Ver navegador** mostra a aba atual. **Assumir controle** pausa as ações do agente nessa sessão e encaminha mouse e teclado para a aba. **Devolver ao agente** retoma a automação. Fechar o painel durante o controle manual mantém a sessão pausada.
- Uma conversa por vez usa cada perfil persistente. Se outra conversa precisar do mesmo perfil, ela recebe o estado de sessão ocupada. Encerrar a sessão da WebUI ou deixá-la ociosa libera o navegador após o prazo de inatividade.
- Ao alterar ou suspender a concessão, o Gateway invalida as autorizações de transporte e encerra os navegadores afetados. O catálogo do Codex é atualizado ao retomar a sessão com o novo contexto.

## Integração e limites

O Gateway injeta o servidor `onmyoji_browser` por stdio quando admite uma conversa de projeto autorizado. Cada chamada precisa corresponder ao turno ativo dessa conversa. A lista de portais e operações recebe apenas referências. O backend resolve o KeePass e preenche os campos diretamente, com capturas e inspeção suspensas durante a operação.

A configuração e a prévia do navegador usam a rota do próprio painel WebUI. Assim, uma atualização do painel funciona com o lançador HTTPS já em execução, desde que o Gateway em execução ofereça o MCP Navegador.

A navegação pública usa um perfil temporário. Cada portal usa um perfil persistente ligado ao projeto, à origem e às referências KeePass. O proxy local valida os destinos de rede e aplica a política do contexto inclusive às conexões abertas após um redirecionamento. Apenas origens cadastradas podem alcançar serviços da rede privada.

> [!IMPORTANT]
> A proteção por projeto é aplicada na WebUI, no Gateway e no MCP. Uma execução que tem acesso irrestrito ao mesmo usuário do Windows pode alcançar recursos dessa conta pelo sistema operacional. Para isolar o cofre e o perfil também desse acesso, aplique uma identidade de execução separada ou um sandbox que bloqueie esses caminhos.
