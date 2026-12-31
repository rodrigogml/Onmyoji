# MCP Navegador

O navegador dá aos agentes da instância acesso a páginas públicas e aos portais cadastrados. A ativação vale para conversas com ou sem projeto. No Windows, o Gateway usa Playwright em modo headless com o Chrome instalado ou com o Chromium preparado pela instância. As sessões do agente usam perfis próprios, administrados no workspace da instância. O Chrome pessoal pode permanecer aberto durante o uso.

## Configurar na WebUI

1. Em **Configurações › MCP: Ferramentas › Navegador**, avance pelo painel **Estado do navegador**. Quando houver componentes pendentes, use **Preparar navegador**. A WebUI acompanha a instalação do Playwright e do SDK MCP no ambiente local da instância, baixa Chromium quando falta Chrome e confirma a abertura e a captura da página. O daemon precisa estar ativo e ter conexão para a instalação.
2. Com o **App Server do Codex** disponível, clique em **Ativar navegador**. A primeira ativação testa o navegador quando o painel ainda não tem um resultado de teste bem-sucedido. O Gateway disponibiliza a ferramenta na próxima interação das conversas existentes.

A atualização preserva o estado de ativação e os portais já cadastrados. A partir dela, a ativação é a configuração que controla a disponibilidade da ferramenta em toda a instância.

### Portais com login

1. Use **Novo portal** no catálogo. Informe o nome e o endereço HTTPS. A origem desse endereço é incluída automaticamente. Em **Identificador e origens autorizadas**, acrescente as origens usadas pelo provedor de identidade ou pelos recursos da página.
2. Desbloqueie **Cofres KeePass** na WebUI e clique em **Carregar cofres** no cadastro. Vincule a entrada de usuário e senha e, se necessário, uma entrada TOTP separada. Quando a etapa tem TOTP e o cadastro indica apenas a entrada de login, o código vem dessa entrada.
3. Abra a prévia. Use **Ação ao clicar na página** para alternar entre navegar e apontar os campos, botões e o elemento que confirma o login. É possível apontar vários elementos na mesma prévia. O cadastro também aceita os seletores manualmente.
4. Salve o portal para disponibilizá-lo à instância. A ação **Testar login** fica na linha do portal e o resultado aparece em **Autenticações recentes**.

Os envios de formulários nativos com credenciais exigem HTTPS e POST. Cada etapa vincula a origem dos campos à origem do envio. Depois de uma falha, a página é recarregada para remover os valores inseridos antes de permitir observação ou intervenção manual.

### Entrar com credenciais já fornecidas

Quando o agente já tem um usuário, senha ou código de uso único autorizado para aquele site, ele pode abrir a página, localizar os campos com `inspect`, preenchê-los com `fill` e enviar o formulário com `click`. Isso funciona em páginas acessíveis ao navegador, inclusive quando as credenciais vieram de e-mail, mensagem ou instrução direta. Use `inspect` novamente depois de cada ação para obter as referências atualizadas.

Campos de senha e de código de uso único identificados pelo navegador são mascarados. Use `sensitive: true` em campos comuns que recebam um segredo, como um OTP em caixas separadas. O Log do Trabalho oculta o texto enviado por `fill`. Use `login` para buscar e preencher as credenciais vinculadas ao portal no KeePass.

## Operar a sessão

- **Com aprovação**, opção inicial de cada portal, apresenta **Autorizar login** na WebUI ou na conversa privada do proprietário no Telegram. O pedido vale para uma tentativa e expira em dois minutos. **Automática** permite que o Gateway faça o login quando o agente solicitar. Uma sessão que ainda está autenticada é reutilizada.
- **Ver navegador** mostra a aba atual. **Assumir controle** pausa as ações do agente nessa sessão e encaminha mouse e teclado para a aba. **Devolver ao agente**, fechar o painel ou sair da conversa libera o controle do agente. Se o painel perder a conexão, a sessão devolve o controle após o prazo da visualização.
- Fechar a última visualização interrompe a captura de imagem. Enquanto a sessão do navegador estiver ativa, **Ver navegador** retoma a captura da mesma aba.
- O globo da conversa usa a cor de atenção do tema quando a navegação está pausada, verde quando o agente está usando o navegador e a cor padrão quando ocioso.
- **PiP** mantém a captura ao vivo em um painel compacto dentro da conversa. No computador, arraste o painel pela barra superior. No celular, ajuste a altura pela alça inferior. Ao voltar à conversa, o painel compacto reaparece em modo de observação.
- A barra da aba acompanha o endereço atual. Em controle manual, digite ou cole um endereço e escolha **Ir**, ou use **Voltar**, **Avançar** e **Recarregar**. Durante o carregamento, **Parar** interrompe a navegação. As origens autorizadas do portal continuam valendo.
- **Histórico recente** abre as páginas anteriores e seguintes da aba. Também é possível abrir a lista mantendo uma das setas pressionada. **Copiar endereço** copia a versão exibida, com parâmetros, fragmentos e trechos identificados como sensíveis ocultados. **Buscar na página** destaca ocorrências no documento principal. No **PiP**, abra esses controles em **Navegação**.
- Uma conversa por vez usa cada perfil persistente. Se outra conversa precisar do mesmo perfil, ela recebe o estado de sessão ocupada. Encerrar a sessão da WebUI ou deixá-la ociosa libera o navegador após o prazo de inatividade.
- Ao salvar alterações ou desativar o navegador, o Gateway invalida os vínculos de transporte e encerra as sessões abertas. O catálogo do Codex é atualizado quando a conversa retoma a execução.

### Usar no celular ou tablet

Depois de **Assumir controle**, toque no campo da página remota e toque em **Teclado**. O botão abre o teclado do dispositivo em um campo da WebUI que encaminha a digitação para a aba do agente. A imagem e a barra de comandos se ajustam à área visível acima do teclado.

Use **Ampliar** para ocupar a largura disponível da janela e **Restaurar** para voltar ao tamanho do painel. Faça uma pinça sobre a imagem para ajustar o zoom e arraste a imagem ampliada com um dedo para ver outras partes da captura. Em controle manual, arraste dois dedos juntos sobre a imagem para rolar a página remota na horizontal ou na vertical.

## Integração e limites

Com o navegador ativo, o Gateway injeta o servidor `onmyoji_browser` por stdio nos turnos da WebUI, do Telegram e de eventos com acesso completo. Cada chamada precisa corresponder ao turno ativo. A lista de portais e as operações recebem apenas referências. O backend resolve o KeePass e preenche os campos diretamente, com capturas e inspeção suspensas durante a operação.

O Codex recebe as ferramentas do navegador pré-aprovadas quando o recurso está ativo. A política de cada portal continua sendo aplicada pelo Gateway quando o agente solicita a autenticação.

A configuração e a prévia do navegador usam a rota do próprio painel WebUI. Assim, uma atualização do painel funciona com o lançador HTTPS já em execução, desde que o Gateway em execução ofereça o MCP Navegador.

A navegação pública usa um perfil temporário. O perfil persistente do portal fica associado às origens e referências KeePass, dentro do projeto ou da conversa independente. O proxy local valida os destinos de rede e aplica a política do contexto inclusive às conexões abertas após um redirecionamento. Apenas origens cadastradas podem alcançar serviços da rede privada.

> [!IMPORTANT]
> Uma execução que tem acesso irrestrito ao mesmo usuário do Windows pode alcançar recursos dessa conta pelo sistema operacional. Para isolar o cofre e o perfil também desse acesso, aplique uma identidade de execução separada ou um sandbox que bloqueie esses caminhos.
