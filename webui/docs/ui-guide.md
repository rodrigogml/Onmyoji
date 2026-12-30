# Guia da interface Web

A Web é a interface padrão de instalação e administração. O [console deprecado](../../docs/setup.md) permanece disponível para instalar a instância. Depois da instalação, abra o painel com `python -B webui/start.py`.

## Instalar o Onmyōji como aplicativo

Abra o painel no endereço que você usa para acessar a instância. A instalação exige HTTPS com certificado confiável ou acesso local por `http://localhost` ou `http://127.0.0.1` na máquina do painel.

- No Chrome ou no Edge, abra **Configurações** no painel e selecione **Instalar aplicativo** quando a opção aparecer. Você também pode instalar pelo menu do navegador.
- No iPhone ou iPad, abra o painel no Safari e use **Compartilhar → Adicionar à Tela de Início**. Ative **Abrir como App da Web** se a opção aparecer e toque em **Adicionar**.

O ícone abre o painel em uma janela própria com o nome configurado do Shikigami. Esse nome também identifica as páginas do painel, inclusive o acesso administrativo. Use o endereço habitual porque cada combinação de protocolo, host e porta tem sua própria instalação. Conversas e operações administrativas precisam alcançar o servidor. Quando uma navegação falha por falta de conexão, o aplicativo oferece uma página para tentar novamente. O service worker mantém em cache somente essa página pública.

Ao marcar **Manter conectado neste dispositivo**, o navegador pode retomar a autenticação ao reabrir o painel por até 30 dias. **Sair deste dispositivo** revoga essa autorização.

No Chrome para Android, o fundo azul-escuro (`#0b101c`) vem do manifesto. O navegador gera a tela de abertura com o ícone adaptável, cujo fundo usa a mesma cor. Os ícones comuns têm transparência ao redor do selo. [Tela de abertura no Chrome para Android](https://web.dev/articles/add-manifest#splash_screens_on_mobile)

Ao substituir os arquivos de ícone padrão, ajuste a revisão nas URLs dos PNGs em `skinPwaAssetUrl()` para que o navegador busque a nova arte. As imagens da Skin já recebem revisão própria.

O lançador HTTPS lê a lista de rotas ao iniciar. Após uma atualização que altere `webui/start.py`, reinicie o processo do painel e confira se `/manifest.webmanifest` e `/service-worker.js` respondem com HTTP 200 no endereço usado para instalar. A revisão da página offline é calculada a partir do template, do renderizador e da Skin.

### Atualizar o aplicativo instalado no Android

O Chrome atualiza a interface Web e o pacote instalado no Android em ciclos diferentes. O pacote se chama WebAPK e registra o aplicativo no menu **Compartilhar**. O Chrome verifica periodicamente o conteúdo do manifesto. Uma mudança em `share_target` já aciona a atualização do pacote, usando o mesmo endereço do manifesto e o mesmo `id`. A versão do Onmyōji e a atualização do service worker seguem seus próprios ciclos. [Atualizações de manifesto no Chrome](https://web.dev/articles/manifest-updates#updates-on-chrome-for-android)

1. Conecte o aparelho ao Wi-Fi e ao carregador. Feche o Shikigami nos aplicativos recentes e use **Configurações do Android → Apps → Shikigami → Forçar parada**, usando o nome de exibição da sua instância.
2. No Chrome que instalou o aplicativo, digite `chrome://webapks` e encontre a instância. Confira **Manifest URL**. Ao abrir esse endereço em outra aba, o manifesto atual deve mostrar `"share_target"` com `"action": "/share-target"`. Se o campo estiver ausente, confira se esse mesmo endereço serve a versão atual do painel e se algum cache na frente do painel entrega uma resposta antiga.
3. Volte a `chrome://webapks` e toque em **Update** na entrada. Abra o Shikigami pelo ícone instalado, espere o painel carregar, feche-o nos aplicativos recentes e force a parada novamente. Aguarde alguns minutos e recarregue `chrome://webapks` para conferir **Update Status** e a hora da última atualização.
4. Abra um PDF ou uma imagem no app **Arquivos** e teste **Compartilhar**. Se a instância estiver ausente de `chrome://webapks` no Chrome que a instalou, abra o endereço habitual e escolha **Instalar aplicativo** para obter uma instalação que o Android possa registrar. Se precisar reinstalar, preserve os dados do site para manter seus rascunhos.

[Tela de diagnóstico do Chromium](https://chromium.googlesource.com/chromium/src/%2B/a66f1e5a6da2bcf5d55b6e902602fe769ab231bc/chrome/browser/resources/webapks/about_webapks.ts)

## Skin da instância

Em **Marca**, use **Logotipo do botão do menu** para aplicar um PNG transparente apenas ao botão do cabeçalho que abre o menu. Ao remover essa imagem, o botão herda o logotipo do portal. O ícone e a abertura do aplicativo instalado continuam com as artes configuradas em **Aplicativo instalado**.

Abra **Configurações › Skin** para definir o nome de exibição, o logotipo, a paleta, as bordas e o fundo do portal. Os campos de cor vazios herdam os valores do Onmyōji. **Pré-visualizar** aplica os valores apenas à amostra da tela. **Restaurar padrão** prepara a paleta e os recursos originais na amostra. Use **Salvar** para publicar ou **Cancelar** para descartar a prévia.

Em **Aplicativo instalado**, é possível definir a cor da barra, a cor da tela de abertura, o fundo do ícone adaptável e uma arte de abertura para Safari em iPhone e iPad. O ícone herda o logotipo quando fica vazio. O navegador atualiza os dados do aplicativo instalado segundo seu próprio ciclo. No Android, o sistema compõe a tela de abertura com o manifesto. No iOS, a arte é publicada nas dimensões suportadas pela Web UI.

As definições pertencem a `configs/web-ui/appearance.toml` e as imagens ficam em `configs/web-ui/logos/`, fora do diretório público. O PHP resolve o tema na próxima requisição e aplica uma folha da mesma origem após os estilos de base. A tela usa a extensão PHP GD para recodificar imagens PNG, JPEG e WebP. Ao iniciar o PHP manualmente, defina `upload_tmp_dir` para um diretório criado sob `tmp/web-ui/`, como o lançador faz.

Em novos componentes, use as propriedades de `app.css` conforme o papel visual. `--primary` e `--accent` representam a identidade da instância. `--warning`, `--error`, `--success` e `--info` servem a avisos e estados. As bordas, textos e superfícies usam seus próprios tokens. Modais, tabelas, chat e o editor de Skills devem herdar a paleta, inclusive em temas claros.

## Anexos, áudio e canais de comunicação

No grupo **Configurações › Geral**, **Anexos** e **Áudio** controlam os limites de transferência das conversas Web. Em **Configurações › Canais de comunicação › Telegram**, configure o recebimento, o envio e as preferências do bot. A página também mostra a referência KeePass do bot e permite gerar um PIN de pareamento. Os controles de áudio de ambos os canais oferecem um atalho para configurar transcrição e voz no EccoVox.

Configure os limites de entrada e saída separadamente. Cada canal aceita configurar até 50 anexos por mensagem recebida e até 50 por resposta enviada, sujeitos às cotas de tamanho. A cota de armazenamento conta os anexos retidos da conversa. Uma redução de cota afeta novas operações sem remover os arquivos existentes. A seção Telegram mostra os limites por arquivo após considerar a API do bot.

Os limites de áudio se somam aos limites de anexos. Um teto de tamanho igual a zero usa o teto geral do canal. Para limitar a duração, disponibilize `ffprobe` e `ffmpeg` no PATH do daemon. Os controles de transcrição de voz e de arquivos de áudio são independentes da síntese. Na Web, a resposta em texto fica disponível se o áudio não puder ser gerado.

Com a síntese habilitada, escolha **Texto**, **Texto e áudio** ou **Modo rádio** no menu da conversa. O rádio reproduz as respostas novas quando a conversa está em foco e o áudio está livre. Durante uma gravação, use **Pausar gravação** e **Retomar gravação** para continuar na mesma nota. [Gravação e modo rádio](modo-radio.md)

Salve e reinicie o daemon para aplicar as mudanças. Para arquivos locais no Codex CLI, valem as permissões da sessão. Em operações de envio solicitadas pelo CLI ao MCP Telegram, valem os limites do Telegram.

## EccoVox

Abra **Configurações › MCP: Integrações › EccoVox**. Em **Integração**, consulte os vínculos dos canais e configure os limites de processamento compartilhados. Na aba **MCP**, cadastre perfis do runtime, defina suas pastas no Work e use **Testar conexão** para consultar a saúde e as capacidades. O controle de ativação indica quando o perfil pode ser selecionado pelos canais.

Em **Gateway**, selecione **Web** ou **Telegram** e escolha o perfil ativo. Defina a transcrição e as preferências de voz do canal. **Consultar capacidades** carrega as vozes e os idiomas do runtime. Quando o perfil precisar de acesso à pasta temporária do canal, o formulário mostra o caminho e pede uma confirmação. Salve os ajustes do canal e reinicie o daemon para aplicá-los. [Configuração do EccoVox](../../onmyoji-daemon/docs/mcp-eccovox.md)

## Memória e aprendizado

Abra **Configurações → MCP: Ferramentas → Memória**. Se a instalação usa um banco antigo, a página mostra a contagem das instruções e o estado do daemon antes de abrir o catálogo. A migração funciona mesmo com o MCP desativado.

1. Selecione **Revisar migração**. **Cancelar** e **Esc** mantêm o banco e o daemon no estado atual.
2. Se o daemon estiver ativo, finalize as atividades e garanta acesso ao painel Web local. A parada pode cortar a conexão remota. Selecione **Parar, migrar e retomar**. Se ele já estiver parado ou ausente, selecione **Migrar memória**.
3. Acompanhe o progresso ou volte à página depois. O painel guarda uma cópia do banco antigo, importa o conteúdo e valida histórico e pesquisa. Ele retoma somente um daemon que estava ativo. Se a confirmação ficar desatualizada, selecione **Verificar novamente**. Em caso de falha, confira **Serviços → Daemon** e a [orientação de recuperação](../../docs/state-layout.md#versão-do-banco-de-memória).

Em **Configurações**, o botão **Preparar e ativar busca híbrida** solicita o download do modelo, do tokenizador e das bibliotecas de CPU. O processamento das instruções ocorre na instância. **Reconstruir índice** reutiliza o modelo instalado. Ativar a busca híbrida mantém o estado de habilitação do MCP.

Em **Memórias**, revise as instruções preservadas e o histórico de cada uma. Em **Aprendizado**, configure a extração por conversa e avalie as sugestões. Consulte o [guia da memória](../../onmyoji-daemon/docs/mcp-memory.md).

## Python e bibliotecas

Abra **Configurações → Geral → Python e bibliotecas**. Use **Atualizar dados** para consultar o servidor sem alterar o ambiente.

- Em **Ambiente**, confira o Python compartilhado pela instância. **Alterar ambiente** permite escolher entre um ambiente isolado e o Python global. Salvar a seleção preserva as bibliotecas existentes. Confira o destino antes de confirmar uma instalação global, pois ela pode afetar outros programas.
- Em **Instalar ou reparar**, escolha um grupo ou **Todos os básicos**. O preparo continua ao sair da página. Aguarde o resultado antes de iniciar outra manutenção. Para OCR avançado, escolha CPU ou GPU NVIDIA. A escolha substitui a variante anterior.
- Em **Bibliotecas**, filtre por biblioteca, grupo ou uso. Confira as versões instaladas e exigidas. O filtro **Pendências dos básicos** exclui as alternativas de OCR avançado.
- Em **Diagnóstico**, execute a verificação e use **Preparar** junto a uma pendência para corrigi-la. Ao concluir, reinicie o daemon em **Serviços → Daemon** quando precisar carregar as mudanças.

Veja os [requisitos do ambiente e o escopo das preparações](../../docs/runtime-python.md#manutenção-pela-webui).

## PDF, OCR e Excel

Abra **Configurações › MCP: Ferramentas** e escolha **PDF**, **OCR** ou **Excel**. Cada tela usa os mesmos perfis do setup local. Se o workspace ainda não estiver definido, configure um diretório de trabalho do Codex externo à instância pelo setup.

1. Em **Perfis**, escolha **Adicionar perfil** e informe quando usá-lo. Confira as pastas de leitura e gravação, uma por linha. As sugestões permitem acesso a todo o workspace. Para restringir o acesso, substitua-as pelas subpastas desejadas. Reserve uma pasta separada para trabalho temporário.
2. Use **Salvar como inativo**. Ao criar, editar ou ativar o perfil, o painel cria as pastas que faltarem. O botão de diagnóstico da linha verifica o perfil salvo. O interruptor mostra e altera a ativação. Em telas estreitas, as ações ficam abaixo dos dados, à direita.
3. Em **Limites e retenção**, ajuste os limites de todos os perfis do MCP selecionado. A retenção controla o tempo de guarda dos trabalhos temporários. Para excluir só o cadastro de um perfil, digite `REMOVER` no diálogo de remoção. Os documentos e resultados são preservados.

| Tela | O que conferir |
| --- | --- |
| [PDF](../../onmyoji-daemon/docs/mcp-pdf.md) | Se as fontes forem digitalizações, selecione um perfil OCR ativo. Para PDF/A, confira Ghostscript, veraPDF e o arquivo ICC. |
| [OCR](../../onmyoji-daemon/docs/mcp-ocr.md) | Escolha Tesseract ou PaddleOCR, idiomas, resolução e correções de página. Confira os perfis PDF vinculados antes de inativar ou remover o OCR. Eles manterão a referência até que você a altere. |
| [Excel](../../onmyoji-daemon/docs/mcp-excel.md) | Revise as permissões de escrita, VBA, conexões e suplementos. O diagnóstico verifica a leitura OOXML e os requisitos nativos sem abrir o Excel. |

**Diagnóstico** permite conferir os padrões da instância mesmo sem perfis. Para usar outro executável do Tesseract, Ghostscript ou veraPDF, configure o caminho primeiro no setup local. O painel permite conservar o caminho salvo ou voltar ao padrão.

> [!IMPORTANT]
> **Preparar bibliotecas** exige confirmação e altera o Python compartilhado da instância. No modo global, a alteração também pode afetar outros programas. A preparação roda em segundo plano e o último resultado aparece na aba **Diagnóstico** das três telas. Aguarde a conclusão antes de iniciar outra instalação pelo painel ou pelo terminal. Instale os programas nativos e o Office separadamente.

Se alguém alterar o catálogo pelo terminal ou por outra aba, reabra a tela antes de salvar. Após mudar a publicação dos perfis, reabra a sessão MCP para atualizar as ferramentas disponíveis.

## Tabelas de dados

Abra **Configurações › MCP: Ferramentas › Tabelas de dados**. A aba **Schemas** lista as definições encontradas nas skills da instância. Cada linha identifica a skill de origem e as versões aplicadas e pendentes. Os botões ficam à direita, abaixo dos dados em telas estreitas.

1. Abra **Detalhes** para conferir as tabelas declaradas e o histórico de migrações. O painel exibe a estrutura e preserva a privacidade dos registros.
2. Use **Instalar** ou **Atualizar**. Revise as operações pendentes, digite `APLICAR` e selecione **Aplicar migrações**. Se a definição, o histórico ou as configurações mudarem durante a revisão, confira o plano atualizado antes de confirmar novamente.
3. Use **Validar integridade** para conferir a definição e, quando já instalado, o banco SQLite. A validação não aplica migrações.
4. Ative o schema pelo interruptor. Esse passo é separado da instalação. Inativar um schema preserva os registros.

> [!NOTE]
> Uma atualização preserva a escolha de ativação. Se um schema ativo tiver migrações pendentes ou apresentar erro, o catálogo sinaliza a suspensão do uso pelo MCP. Aplique as pendências ou corrija a fonte indicada e valide novamente. Se necessário, você pode inativar o schema mesmo com a fonte ausente.

Na aba **Autoria**, **Permitir autoria de schemas** disponibiliza ao agente o workflow de criação e evolução das definições quando você solicitar esse trabalho. A opção funciona mesmo com o catálogo vazio. A instalação continua exigindo sua confirmação. Consulte a [estrutura dos schemas nas skills](../../onmyoji-daemon/docs/mcp-data-tables.md#fonte-versionada).

## Google e Spotify

Em **Configurações › MCP: Integrações**, abra **Google** ou **Spotify**. Os perfis do setup também aparecem na lista. Em telas estreitas, os botões ficam abaixo dos dados do perfil, alinhados à direita.

1. Em **Autorização OAuth**, copie a URL de retorno e cadastre-a no aplicativo do provedor. Se a URL estiver indisponível, confira o serviço Callbacks e [valide o host da aplicação](../../docs/integrations/mcp-oauth.md#endereços-e-requisitos).
2. Use **Adicionar perfil** e selecione a entrada KeePass. Informe os dados do cliente [Google](../../onmyoji-daemon/docs/mcp-google.md) ou [Spotify](../../onmyoji-daemon/docs/mcp-spotify.md). O perfil começa inativo.
3. Clique na chave **Autorizar** e depois em **Gerar link**. Abra **Continuar no Google** ou **Continuar no Spotify**, conceda as permissões na nova aba e volte ao painel para acompanhar o resultado.
4. Use **Testar conexão** e ative o perfil pelo interruptor. A ativação repete a verificação. Desative o perfil antes de alterar os dados da conta ou as credenciais. Remover o perfil preserva a entrada e os tokens no KeePass.

> [!TIP]
> Fechar o diálogo mantém a sessão em andamento. O link só aparece quando é gerado. Se perdeu o link, abra a chave novamente e use **Cancelar autorização** antes de gerar outro. O cancelamento preserva o token anterior.

## BIS2CMD e BIS10CMD

Em **Configurações › MCP: Integrações**, abra **BIS2CMD** ou **BIS10CMD**. Cada tela usa o catálogo da respectiva integração. Em telas estreitas, as ações ficam abaixo dos dados do perfil, à direita. O interruptor indica se o perfil está ativo.

1. Selecione **Adicionar perfil** e informe nome, contexto de uso, host e porta do WildFly. Em **Cliente Java**, escolha o par de JAR e diretório de trabalho.
2. Selecione o cofre, a entrada e os campos de usuário e senha. **Verificar entrada** indica quais credenciais estão disponíveis sem devolver os valores. O [BIS2CMD](../../onmyoji-daemon/docs/mcp-bis2cmd.md) usa uma referência WildFly. O [BIS10CMD](../../onmyoji-daemon/docs/mcp-bis10cmd.md) verifica JNDI e BIS10 separadamente.
3. Use **Salvar como inativo**. Se a entrada ainda não existe, crie-a no KeePass antes de testar. **Testar conexão** mantém o estado atual. A ativação e as alterações de conexão de um perfil ativo só são gravadas se a autenticação passar.

O painel e o terminal conferem a revisão do catálogo ao salvar. Se outra edição tiver sido publicada, reabra o perfil e confira os valores. Para remover um perfil, digite `REMOVER`. As entradas KeePass e os arquivos do cliente permanecem intactos.

### Autorizar um cliente Java

O seletor inclui os pares de JAR e diretório dos perfis existentes nessa integração. Para preparar o primeiro perfil ou disponibilizar outra instalação, use o comando local de instalação indicado no painel, `python -B onmyoji-daemon/setupMcp.py --action install-bis2cmd` ou `python -B onmyoji-daemon/setupMcp.py --action install-bis10cmd`. Informe o JAR e a pasta, confira os caminhos e confirme. O setup grava a lista adicional em `[[web_installations]]` no TOML do próprio MCP.

> [!IMPORTANT]
> Autorize somente instalações de confiança. O cliente Java recebe as credenciais ao executar. O navegador não permite enviar JARs ou editar opções da JVM. Retirar uma instalação da lista adicional mantém os perfis que já a usam. Ela continua disponível enquanto algum perfil fizer referência ao par.

## Codex CLI

A tela usa os componentes compartilhados de cabeçalho e painel. Os formulários, os dados da instância e as confirmações compõem o corpo de cada painel.

O menu **Codex CLI** e o painel **Codex** usam a cabeça de robô do catálogo do portal para identificar o agente, com a cor do contexto.

No cabeçalho do portal, **Uso do Codex** apresenta o consumo das janelas à esquerda de **Atualização do sistema**. Quando há duas janelas, o arco esquerdo acompanha a janela de 5 h e o direito acompanha a semanal. Quando há somente a semanal, ela ocupa o círculo inteiro. Abra o indicador para ver os percentuais usados. A interface atualiza a leitura a cada 20 segundos com a aba visível, e o Gateway compartilha o resultado de uma consulta por até 30 segundos.

**Estado atual** mostra o e-mail da conta ChatGPT em uso quando o Codex o informa. O workspace aparece para consulta e seu caminho é somente leitura nesta tela. Use **Fazer login** para vincular uma conta ou **Alterar** para entrar com outra. O botão **Copiar** confirma a cópia do código temporário com uma notificação que desaparece automaticamente. Abra o link da OpenAI em uma nova aba e informe o código para autorizar esta instância. A autorização pode ser concluída em outro dispositivo. Ao voltar ao portal, a conta e a franquia são atualizadas após a confirmação do Codex. A conta em uso fica conectada enquanto a nova autorização está pendente.

Use **Desconectar** e confirme para encerrar o login do Codex compartilhado pelo painel, pelo Telegram e pelo CLI da instância. A sessão administrativa do painel continua aberta. Se houver execução ou operação da conta em andamento, aguarde o término e tente novamente. A conta e a franquia são atualizadas após a confirmação do App Server.

**Executar diagnóstico** verifica o executável, a configuração local, a compatibilidade conhecida, a disponibilidade do workspace, as permissões ativas e o estado do App Server. Com o App Server ativo, verifica também o login e o catálogo de modelos. No Windows, consulta o estado do sandbox quando a versão oferece essa leitura. As verificações usam a instância configurada e funcionam sem iniciar um turno de geração.

O lançador HTTPS encaminha `/api/codex/` ao painel, que valida a rota e a sessão. Assim, operações adicionadas à API do Codex podem ser atendidas pelo lançador já em execução. Se a atualização alterar o próprio lançador, reabra o processo do painel para carregar a nova versão.

Logo abaixo, **Consumo e franquia do Codex** mostra o consumo e a próxima renovação das janelas. O painel apresenta o saldo de créditos adicionais quando o Codex o informa e indica quando há créditos disponíveis com saldo desconhecido. Se o Codex reportar um bloqueio, o painel distingue limite de gastos, janela semanal, outra janela de uso e restrições de créditos ou limites do workspace. Quando a causa não puder ser determinada pelos dados recebidos, o painel informa que o motivo é desconhecido.

Quando o Codex retorna cupons individuais, o painel lista os disponíveis por ordem de vencimento, com as datas mais próximas primeiro. Só o primeiro cupom tem a ação **Usar**. O Gateway a habilita quando confirma a ordem dos cupons e o Codex ainda informa uma janela com pelo menos 100% de consumo, inclusive após o horário previsto de renovação ou com os créditos do workspace esgotados. Enquanto a ação estiver bloqueada, o motivo aparece acima da lista. Ao clicar em **Usar**, o painel pede confirmação. Após **Confirmar resgate**, o Gateway consulta novamente a conta, as janelas e a ordem dos cupons antes do resgate. Quando o Codex informa apenas a quantidade de cupons, o painel indica que os detalhes individuais estão indisponíveis.

Em **Configuração do executável**, o seletor começa com a instalação configurada assim que o Gateway confirma a versão. Use **Procurar** para acrescentar outras instalações verificadas. No Windows, a pesquisa percorre os discos locais fixos acessíveis ao serviço. Para trocar de instalação, selecione um resultado, confira o caminho e a versão e confirme em **Salvar**. Se o App Server estiver ocupado, ele adota a seleção assim que puder encerrar o processo atual com segurança.

Use **Atualizar Codex CLI** para atualizar a instalação configurada nesse painel. Confira o caminho e a versão em uso e confirme a atualização. O painel acompanha a operação em segundo plano. O Gateway deixa os turnos em andamento terminarem antes de reabrir o App Server com a versão atualizada e retoma os turnos enfileirados em seguida.

Use **Instalar cópia gerenciada** para baixar a versão estável oficial e selecioná-la para esta instância, inclusive quando nenhum executável válido estiver configurado. Confira o destino e a versão antes de confirmar. A instalação externa é preservada. Se **Atualizar Codex CLI** não reconhecer um método de atualização para a seleção, o painel orienta a usar o instalador original. Não é necessário aguardar uma nova versão do Onmyōji para obter uma atualização oficial do Codex.

A carga básica dos controles é independente da consulta de modelos. Se o catálogo falhar, **Procurar** e **Instalar cópia gerenciada** continuam disponíveis. Uma instalação gerenciada pode ser concluída sem catálogo; nesse caso, o painel conserva os padrões e informa a pendência. Faça login e consulte os modelos novamente quando necessário.

- **Instalação gerenciada pelo Onmyōji.** A atualização usa a versão estável oficial. O novo pacote é instalado e validado em `state/codex-cli/bin/versions/` antes da ativação. As versões anteriores ficam disponíveis em **Procurar**.
- **Instalação externa.** O painel identifica a instalação pelo executável configurado. Ele usa o instalador original quando reconhece um método compatível. Em uma instalação standalone, a atualização usa o mesmo diretório de instalação e mantém referências estáveis, como `current/bin/codex.exe` ou o launcher que aponta para ele. Para uma extração manual, como em `/opt`, baixa a versão oficial e publica a substituição no local já configurado. A confirmação no painel autoriza a operação sob a conta do Gateway. Se o sistema operacional impedir a gravação, o painel informa o problema no local da instalação.

**Padrões para novas conversas** consulta `model/list` no App Server do executável configurado. Cada modelo oferece seus próprios esforços de raciocínio e, quando anunciadas pelo catálogo, suas velocidades. **Padrão do Codex CLI** usa o modelo indicado pelo executável, **Padrão do modelo** segue o esforço recomendado e **Padrão** deixa a velocidade a cargo do Codex. Se uma troca de modelo ou executável tornar uma opção incompatível, o painel volta ao padrão correspondente.

Cada nova conversa guarda os padrões vigentes na criação. Em **Conversas**, abra **Modelo, raciocínio e velocidade** no menu da conversa para escolher opções válidas só para ela. **Herdar padrão** recupera o valor guardado na criação da conversa. Em **Velocidade**, **Padrão** usa o comportamento normal do Codex para o modelo escolhido, inclusive quando uma velocidade registrada deixa de estar disponível. As alterações passam a valer nos próximos envios daquela conversa.

Em **Permissões de execução**, selecione o sandbox e a política de aprovação. Para **Escrita no workspace**, informe os diretórios adicionais permitidos, um caminho por linha. Os diretórios precisam existir e passar pelas validações de escopo da instância. O Gateway aplica as permissões salvas entre turnos, preservando as execuções em andamento.

## Lista de conversas

Abra **Projetos** no menu principal para gerenciar os projetos. Cada projeto pode herdar a pasta da instância ou usar uma pasta local acessível ao daemon. **Verificar diretório** mostra o caminho e o modo de acesso do Codex. A conta do daemon precisa ter acesso à pasta e, se o modo permitir escrita, permissão para criar arquivos e subpastas. Alterar a pasta vale para os próximos trabalhos das conversas vinculadas. O histórico continua no mesmo projeto.

Ao criar ou editar um projeto, use **Pasta de especialistas** para informar uma subpasta do diretório de trabalho ou procurá-la pelo ícone de pasta. Por exemplo, use `equipe/especialistas` para incluir o pacote `equipe/especialistas/Arquitetura/revisor/specialist.toml` na categoria **Arquitetura**. Clique em **Verificar pasta** para conferir os pacotes antes de salvar. Deixe o campo vazio para usar apenas os especialistas globais.

> [!IMPORTANT]
> A pasta acompanha automaticamente o diretório de trabalho, inclusive quando ele é herdado. Mensagens já enfileiradas usam o diretório do envio e leem as instruções atuais daquela origem. Se ela estiver indisponível, a fila pausa. Restaure a pasta para retomar ou recupere a mensagem para reenviar no contexto atual.

O compasso identifica **Projetos** no menu principal. Na lista de conversas, use a seta ao lado do total para recolher ou expandir cada seção.

Abra **Notas** no menu principal para criar páginas e subpáginas, organizar a biblioteca e consultar versões. [Guia de Notas](notes.md)

Ao usar um diretório próprio, clique no ícone **Procurar pasta** à direita do campo para navegar pelas unidades locais no Windows ou pela raiz no Linux. Em telas estreitas, **Verificar diretório** fica abaixo do campo, alinhado à direita. O seletor mostra pastas que a conta do Gateway consegue ler. **Escolher esta pasta** fica disponível quando a pasta atende ao modo de execução configurado. Salve o projeto para aplicar a escolha.

Em **Ícone do projeto**, escolha um dos 207 símbolos. O ícone **MadHive** exibe a abelha na cor da interface. Todos podem ser usados em qualquer projeto. A grade mostra até três linhas de cada vez e abre na seleção atual. Role para ver as demais opções ou use as setas do teclado com o foco na grade. Passe o ponteiro sobre um símbolo para consultar seu nome.

O esquadro é a opção padrão. O símbolo escolhido aparece no cadastro, no cabeçalho da seção e no lugar do balão nos cartões das conversas vinculadas.

No compositor de nova conversa, use o botão à esquerda de **Meta da conversa** para abrir a escolha de projeto. Ele mostra o compasso em **Sem projeto** e assume o símbolo do projeto escolhido com fundo destacado. A ação **Nova conversa neste projeto**, na seção correspondente, já abre o compositor com o projeto escolhido. O vínculo é definido no primeiro envio ou na criação de uma meta e acompanha a conversa e suas ramificações. Use os filtros do catálogo para ver conversas fixadas, sem projeto ou de projetos arquivados. Os rascunhos de texto e anexos do novo compositor são separados por projeto.

No filtro do catálogo, o grupo **Eventos** oferece **Todos os eventos** e **E-mail**. A busca por texto opera dentro do filtro selecionado, nas conversas ativas ou arquivadas. O cartão de um chat aberto pelo monitor exibe o envelope do menu **MCP → E-mail**. Os mesmos controles de leitura, fixação e resposta se aplicam a esses chats.

O ícone fica centralizado à esquerda das duas linhas do cartão. O símbolo do projeto e o balão de conversas sem projeto usam a cor principal da skin. O título fica na primeira linha. A segunda reúne o estado ou o ponto de resposta não lida, a prévia truncada quando necessário e as ações **Fixar** e **Opções**. A seção **Recentes** segue a ordem da atividade, da mais nova para a mais antiga.

A lista, o histórico e o painel de arquivos buscam novidades em segundo plano. Durante essas consultas, os menus preservam o foco e os botões de navegação continuam disponíveis. Uma falha temporária de atualização mantém os dados já exibidos até a próxima tentativa. Se a abertura ou uma ação solicitada falhar, a tela indica onde tentar novamente.

No menu **Opções** da conversa aberta ou do cartão, **Arquivar** envia o histórico para **Conversas arquivadas** e volta ao compositor de nova conversa. **Marcar como não lida** também volta ao compositor e exibe um ponto no cartão. O Gateway grava a leitura na própria conversa quando a resposta mais recente fica visível. A marcação aparece nos demais navegadores da mesma conta e é preservada ao reiniciar o daemon. À medida que carrega o catálogo, o navegador recupera a leitura salva localmente para conversas que ainda não têm uma marcação no Gateway.

No celular, toque em **Ver conversas** para voltar à lista. Ao reabrir a conversa no mesmo navegador e com a mesma conta, o compositor recupera o texto, os arquivos anexados e as gravações concluídas, inclusive em uma nova aba. O rascunho fica no navegador até o envio.

## Notificações de conversas por e-mail

Com as conversas Web habilitadas, abra **Configurações → Geral → Notificações** em cada navegador que deve receber avisos. O cadastro começa desativado.

Se aparecer **Preparar o Web Push**, siga o atalho para [Python e bibliotecas](#python-e-bibliotecas), confirme a preparação de **Notificações Web Push** e confira o diagnóstico. Reinicie o daemon e volte à tela de notificações para cadastrar o dispositivo.

1. Confira o nome do dispositivo. Escolha **Ativar neste dispositivo** e conceda a permissão do navegador para receber avisos em segundo plano. **Usar só no portal** funciona sem essa permissão.
2. Confira **Novas conversas por e-mail** em **Eventos**. Na checagem automática da conta de e-mail, escolha **Novo chat de notificação** como destino.
3. Selecione **Enviar notificação de teste**. No modo **Portal e sistema**, o teste usa o serviço de push mesmo com o portal em foco. O aceite pelo serviço confirma o envio. Confira também se o sistema exibiu o aviso.

Quando o agente publica a primeira mensagem do novo chat, o portal em foco mostra **Abrir conversa**. Em segundo plano, o navegador cadastrado pode apresentar o aviso pelo sistema. O texto diz apenas que uma conversa começou a partir de um e-mail. Ao tocar no aviso, entre na conta se necessário para abrir a conversa. Fechar o aviso mantém a mensagem como não lida.

Em **Dispositivos cadastrados**, use **Remover** para revogar os avisos de um navegador. **Sair deste dispositivo** também solicita a remoção do cadastro local. Desligar a opção de e-mail vale para o dispositivo atual e preserva a checagem da conta.

Para [Web Push](https://developer.mozilla.org/en-US/docs/Web/API/Push_API), use o endereço HTTPS habitual do painel. [No iPhone e no iPad](https://webkit.org/blog/13878/web-push-for-web-apps-on-ios-and-ipados/), abra o aplicativo pela Tela de Início antes de ativar. Se o navegador bloquear a permissão, libere-a nas configurações do site. Se a inscrição expirar, volte à página e selecione **Ativar em segundo plano**.

## Compartilhar arquivos e links com uma conversa

No Android com o aplicativo instalado pelo Chrome e no Windows com o aplicativo instalado pelo Edge, abra **Compartilhar** no aplicativo de origem e selecione o nome do Shikigami. Se o destino ainda não aparecer no Android, [atualize o aplicativo instalado](#atualizar-o-aplicativo-instalado-no-android). No iPhone e iPad, use **Anexar arquivos** no compositor ou cole o link.

O painel mostra o conteúdo recebido na lista de **Conversas**. Selecione uma conversa ativa ou escolha **Nova conversa**. Para uma conversa nova, indique o projeto ou use **Sem projeto**. Se já houver um rascunho nesse destino, escolha **Adicionar ao rascunho de nova conversa**. Repita o compartilhamento para juntar arquivos enviados separadamente. O texto novo é acrescentado ao final, e os arquivos entram na ordem em que foram recebidos. Na lista normal, **Retomar rascunho** reabre o rascunho do projeto selecionado no filtro.

O aplicativo aceita qualquer tipo de arquivo que o sistema entregar, inclusive PDF, documentos de escritório, imagens, ZIP e arquivos sem extensão. Valem os limites normais de quantidade e tamanho de anexos por mensagem. Localizações chegam no formato entregue pelo aplicativo de origem, como texto ou link.

Você pode recarregar a tela de um compartilhamento pendente nesse navegador por até 24 horas. Depois de acrescentado, ele segue a mesma persistência local dos demais rascunhos da conta. Use **Enviar mensagem** para enviar os arquivos juntos e, se for uma conversa nova, criá-la nesse momento.

## Configurar a execução das conversas

Em **Configurações → Geral → Execução das conversas**, defina a quantidade de
conversas simultâneas, escolha a duração por turno ou **Sem limite** e ajuste
a fila por destino e para toda a instância. Em **Avançado**, configure a espera
pela confirmação de parada e a entrega de resultados após o turno. A página
indica se o Codex oferece esse recurso e dá acesso às opções do Telegram.

Ao salvar, a Web, o Telegram e os eventos passam a usar os
[limites do Gateway](../../docs/daemon.md#execução-das-conversas). Aumentar ou
remover a duração vale imediatamente, contando desde o início do turno. Reduzir
o prazo ou reativar o limite afeta só os próximos turnos. Com uma única vaga,
um turno sem limite pode deixar todas as outras conversas esperando.

## Acompanhar uma resposta em Conversas

Na conversa aberta e na lista, **Executando…** mostra há quanto tempo o turno está em andamento. A contagem avança a cada segundo, por exemplo **3s**, **1m 5s** e **1h 2m 3s**. Ela começa quando o Gateway inicia o turno e exclui a espera na fila. Trocar de conversa, recarregar a página ou direcionar outra mensagem ao mesmo turno preserva a contagem. Cada novo turno começa em zero.

Falhas e avisos de execução aparecem no centro da linha do tempo, junto ao turno que os gerou.

Use **Copiar mensagem** abaixo do seu balão para copiar o texto original, incluindo as quebras de linha e a sintaxe Markdown.

O estado da execução aparece à esquerda, acima do campo de mensagem. À direita, a cápsula mostra a primeira linha da mensagem que aguarda envio. Com a fila em andamento, novos envios com as mesmas preferências de execução acrescentam texto separado por uma linha em branco e reúnem os anexos na mesma mensagem da fila. Mudanças de modelo, esforço ou velocidade preservam a ordem dos envios.

Durante o processamento, pressione o quadrado de parada à esquerda de **Enviar**
para interromper o turno e pausar a fila da conversa aberta. Aguarde a confirmação
de **Interrompendo…**. Se houver uma meta em andamento, seu objetivo fica salvo
e a meta também é pausada. Uma parada automática por tempo e o comando
`/cancel` no Telegram conservam o comportamento próprio de cada fluxo.

A pausa permanece mesmo com a fila vazia, ao abrir outra aba ou após reiniciar
o serviço. **Enviar** acrescenta cada mensagem separadamente ao fim da fila.
A quantidade de pendências inclui esses envios, que continuam separados depois
de **Retomar fila**. Para retomar a meta, use o painel de metas. Uma retomada
preserva a pausa da outra.

Abra **Opções da mensagem na fila** para devolver o texto e os anexos ao compositor com **Editar**, remover a mensagem da fila com **Descartar** ou enviá-la ao turno atual do Codex com **Direcionar**. Ao editar, um rascunho que já estiver no compositor é preservado ao final. Se o turno não aceitar o redirecionamento, a mensagem permanece na fila.

A mensagem enfileirada entra no histórico quando começa seu processamento, depois da resposta anterior. Ao direcionar uma mensagem ao turno em andamento, ela entra no ponto da intervenção e divide o Log do Trabalho entre os registros anteriores e posteriores. Falhas nas ações da fila usam as notificações do portal com opção de fechar, sem inserir mensagens de erro no layout do compositor.

No menu da conversa, **Exportar conversa** baixa o histórico em Markdown. O arquivo reúne as falas com os respectivos remetentes, os comentários e resumos de raciocínio registrados, o Log do Trabalho, as falhas e as mudanças de configuração. Planos, nomes dos anexos e resumos das alterações de arquivos também entram na exportação quando disponíveis.

No menu de opções, abra **Personalizar conversa** para definir quais registros aparecem no **Log do Trabalho** daquela conversa. Os controles de **Comentários**, **Raciocínio** e **Execução** são independentes. Selecione a configuração desejada e clique em **Salvar**.

Abra **Plano** abaixo da sua mensagem para acompanhar as etapas registradas pelo Codex. O histórico mantém o último estado registrado de cada etapa, inclusive quando a execução é interrompida. O plano aparece quando o Codex o envia, mesmo com **Comentários** desativados.

Use o resumo de arquivos da resposta para abrir **Alterações**. Selecione um arquivo para consultar as linhas incluídas e removidas. A lista cobre as alterações registradas pelo Codex naquele turno. A interface indica quando a comparação está parcial ou indisponível.

O indicador **Contexto** no cabeçalho mostra a última medição da conversa aberta. Quando o Codex informa a capacidade do modelo, o indicador mostra também o limite e a ocupação. A medição pode diminuir após uma compactação. Uma conversa nova ou ramificada começa a mostrar o uso assim que recebe sua própria medição.

## Conversar com o agente de memória

Na conversa de origem, abra **Aprendizado → Aprender com esta conversa** ou digite `/memoria analisar`. O painel mostra a quantidade de mensagens disponíveis, a data da última análise e quantas mensagens chegaram depois dela.

- **Analisar conversa completa** abre um diálogo com o agente de memória e inicia a leitura de todo o histórico disponível, inclusive mensagens antigas fora da tela. Para orientar a análise desde o início, use, por exemplo, `/memoria analisar Quais decisões sobre os relatórios vale lembrar neste projeto?`.
- **Analisar desde a última análise** usa as mensagens novas desde a última leitura completa ou incremental bem-sucedida.
- **Selecionar mensagens** permite combinar trechos de várias páginas. O ícone de memória em uma mensagem já a deixa marcada. Use **Analisar trecho** para começar, **Ensinar agora** para explicar o que lembrar ou **Corrigir orientação** para discutir uma mudança.
- **Continuar análise anterior** reabre o diálogo com o mesmo contexto. Para incluir mensagens que chegaram depois, inicie uma nova análise.

> [!NOTE]
> O agente lê textos do usuário e respostas finais de turnos concluídos e autorizados para aprendizado. Anexos, saídas de ferramentas e mensagens de períodos em modo Desligado ou Isolado ficam de fora. Em conversas longas, o agente lê por partes e usa uma síntese para discutir as propostas. O texto vai ao modelo auxiliar sem ocultação automática de dados. Confira o endereço de e-mail e os demais valores na proposta antes de aprovar.

O diálogo tem campo próprio e pode ficar ao lado da tarefa principal no computador. Fechar o painel preserva a conversa em **Conversas recentes** por até 30 dias desde a última interação. Para ensinar algo diretamente, use **Ensinar uma nova orientação** ou `/memoria ensinar Agrupe os relatórios por projeto`. Também estão disponíveis `/memoria consultar`, `/memoria corrigir`, `/memoria esquecer`, `/memoria revisar` e `/memoria testar`. O alias `/memory` também funciona.

Confira o escopo, a versão anterior e a proposta. Ajuste por escrito ou por áudio, por exemplo “vale só para este projeto” e “separe em duas orientações”. Quando houver uma única proposta, escreva “pode salvar assim” ou use o botão. Para voltar à versão anterior use **Desfazer**. Alterações concorrentes exigem nova revisão.

Para extrair sugestões em segundo plano, use **Fila de aprendizado → Analisar pendências agora**. Abra **Revisar sugestões** para discutir os ajustes. Em **Configurações → MCP: Ferramentas → Memória → Diagnóstico**, teste uma situação sem executar a tarefa ou revise as regras existentes.

## Chamar um especialista

Em **Configurações › Geral › Especialistas**, abra **Catálogo de Especialistas** e marque **Habilitar especialistas nas conversas Web**. Para oferecer especialistas em todas as conversas, selecione uma pasta global e use **Adicionar pasta**. Clique em **Salvar configurações** mesmo se usar apenas pastas de projeto. Desligar o controle impede chamadas das duas origens. **Verificar** mostra os pacotes encontrados sem salvar a ativação. A [integração com o BigHeads](../../onmyoji-daemon/docs/especialistas-web.md) explica as permissões, os contratos e a atualização das instruções.

O catálogo da conversa reúne os especialistas globais e os do projeto selecionado. Quando o mesmo identificador existe em pacotes distintos, confira a origem **Global** ou **Projeto** antes de escolher. O filtro de participantes também distingue as origens.

Em um chat novo ou existente, digite `@` e parte do nome. Clique em uma sugestão ou pressione Enter para ativar o especialista sem trabalho. O atalho remove só o trecho da busca e mantém o cursor nesse ponto. Para usar um modelo depois, clique no retrato e em **Escolher trabalho**.

Pelo ícone de **Especialistas** ao lado de Projeto, escolha o cartão e clique em **Usar sem trabalho** ou selecione um trabalho, confira a prévia e clique em **Usar trabalho**. O retrato no compositor indica quem receberá o próximo pedido.

A seleção continua ativa para os próximos envios naquela conversa. Clique no retrato para escolher ou trocar um trabalho, mudar de especialista ou voltar ao Shikigami com **Remover especialista**. O prompt de um trabalho só é inserido na seleção ou quando você pede para inseri-lo novamente.

Cada resposta mostra o retrato de quem a produziu. O título e a lista preservam a identidade da conversa e do projeto. O filtro de participantes considera todas as respostas da conversa, inclusive as de pacotes removidos.

### Acompanhar chamadas entre especialistas

Com o catálogo habilitado, o Shikigami ou o especialista selecionado pode chamar outro participante para um trabalho. No modo **Planejamento**, as ferramentas permitem consultar o catálogo. A execução do trabalho exige um turno fora desse modo.

O cabeçalho mostra quem fez o pedido e quem o recebeu. Os tópicos mostram as entradas enviadas. A resposta traz o resumo e eventuais impedimentos. Abra **Ver resultado** para consultar os dados completos. Quando um campo tiver um título descritivo, marque **Chaves originais** para ver os nomes do JSON. A chamada não troca o participante selecionado no compositor.

Quando o pedido depender de você, responda no bloco da pergunta. A fila dessa conversa aguarda a decisão enquanto outras conversas podem continuar. Mensagens comuns mantêm sua posição na fila. **Parar** cancela o pedido e as delegações em andamento. **Retomar fila** libera os pedidos seguintes.

> [!IMPORTANT]
> As interações permanecem disponíveis com o **Log do Trabalho** desligado. A exportação em Markdown inclui os dados recolhidos. A proteção em **Configurações › Geral › Especialistas** começa desligada e vale também para as interações anteriores. Confira essa opção antes de compartilhar uma exportação.

## Usar skills e metas em Conversas

Pressione **Esc** para fechar a conversa e voltar ao compositor. **Nova conversa** também abre o compositor sem criar um cartão. O primeiro envio de texto, arquivo ou áudio cria a conversa. O Codex sugere um título curto em paralelo à execução, usando o modelo mais leve disponível. O título provisório já permite identificar a conversa e pode ser renomeado manualmente.

A ferramenta **Meta** também está disponível no compositor vazio. Edite o objetivo no painel e selecione **Criar conversa e iniciar meta** para começar. O texto e os anexos que estiverem no prompt seguem disponíveis para enviar nessa conversa.

O campo de mensagem ocupa toda a largura interna do compositor. Logo abaixo, os atalhos à esquerda e as ações de envio à direita dividem a mesma linha enquanto houver espaço. Quando os dois grupos deixam de caber juntos, as ações de envio passam para a linha seguinte, à direita.

Ative **Planejamento** para a próxima mensagem. Assim que o Gateway aceita o envio, mesmo na fila, o botão volta a ficar desligado. As perguntas do planejamento em andamento continuam disponíveis. Para usar o modo em outro envio, inclusive ao editar uma mensagem da fila, ative-o novamente. Se o envio for recusado, o rascunho mantém a seleção.

Digite `$` seguido de parte do nome para localizar uma skill próxima ao cursor. Escolher uma skill acrescenta a menção ao rascunho. A skill segue com a mensagem quando você a envia. O catálogo mostra o que o App Server do executável configurado oferece para o workspace. A tela administrativa **Skills** é onde se gerenciam as skills da instância.

Digite `/` no começo do rascunho para ver os comandos disponíveis. Para abrir as opções de meta, digite um espaço após `/goal` ou selecione o comando no menu. O submenu mostra os comandos completos e oferece `/goal [meta]` para deixar o cursor pronto para escrever o objetivo. Selecione com toque, clique ou com as setas e Enter. O resultado fica no rascunho para você revisar e enviar.

Use o botão **Meta**, ao lado do clipe e do microfone, ou digite `/goal` para consultar, definir ou editar o objetivo da conversa. Também é possível enviar `/goal <objetivo>`. Por exemplo, `/goal Revise o cálculo de juros e conclua quando os testes de atraso passarem`. O Codex pode continuar a execução em novos turnos enquanto a meta estiver ativa. Acompanhe no popover o estado e o consumo que o Codex informar.

Ao abrir uma conversa, a definição da meta é consultada automaticamente em segundo plano, depois do histórico, com baixa prioridade. O popover continua fechado. **Meta** abre diretamente o campo de objetivo, preenchido com a meta atual ou vazio para criar uma. O campo aparece mesmo enquanto a consulta inicial termina, e uma resposta atrasada não sobrescreve o texto que você já digitou. Consultas em andamento são compartilhadas para evitar pedidos duplicados; a carga agendada é cancelada ao trocar de conversa.

O fundo do botão **Meta** fica ligado enquanto a meta estiver ativa, mesmo com o popover fechado. Pausar, concluir ou remover a meta desliga esse fundo. A borda e a cor do ícone continuam indicando separadamente quando o painel está aberto. A edição do objetivo é feita diretamente no campo, sem passar por uma tela de resumo nem clicar em **Editar**.

**Pausar**, **Retomar** e **Remover meta** também estão disponíveis como `/goal pause`, `/goal resume` e `/goal clear`. O comando `/goal edit` abre o editor. Remover uma meta ou substituir uma meta ainda em aberto pede confirmação. As respostas já registradas ficam no histórico da conversa.

### Assinatura da conta de e-mail

Na linha de uma conta com envio SMTP, abra **Assinatura**. Use o editor para escrever o texto e o botão com ícone de foto para inserir imagens na posição do cursor. No celular ou tablet, o diálogo se ajusta à área visível quando o teclado abre. Você pode usar texto, imagens ou combinar os dois. O controle sobre cada imagem permite removê-la. Ao salvar o editor vazio, a conta deixa de acrescentar assinatura.

Ao selecionar uma imagem, o diálogo **Recortar imagem** abre sobre a assinatura e mostra as dimensões e o tamanho do arquivo original, a resolução prevista para a seleção e o limite de saída de **600 × 200 px e 120 KiB**. Arraste uma das quatro alças para redimensionar a seleção ou arraste pelo centro para movê-la. Use as setas quando uma alça ou a seleção estiver em foco, ou abra **Coordenadas exatas do recorte** para informar os pixels. Use **Selecionar tudo** e **Inserir imagem reduzida** para manter a área inteira. A largura e a altura de saída acompanham a proporção do recorte. O painel reduz a imagem quando um limite é ultrapassado e preserva o tamanho do recorte quando ele já cabe. Ao confirmar, o servidor processa o original, devolve a imagem pronta e o painel a insere no editor com as dimensões e o tamanho reais. Se o processamento falhar, o diálogo indica a causa e como corrigir, mantendo o recorte. Repita o fluxo para cada imagem e use **Salvar assinatura** para aplicar o conteúdo à conta.

### Cópias automáticas de e-mails enviados

Em **Configurações › MCP: Ferramentas › E-mail**, edite a conta e use **Cópia automática (Cc)** para endereços visíveis aos destinatários e **Cópia oculta automática (Cco)** para endereços que ficam fora dos cabeçalhos. Separe os endereços de cada lista por vírgula ou quebra de linha. O MCP exige que o servidor SMTP aceite todos os endereços de cópia antes de transmitir a mensagem. Limpe uma lista e salve para desativá-la.

Em **Opções avançadas**, **Remetentes adicionais (De)** autoriza endereços alternativos para o campo **De** da conta. Use esse recurso para aliases que o servidor SMTP permite usar com a mesma conta.

## Componentes de tela

Os componentes de `webui/src/view-components.php` estão disponíveis nas telas e nos fragmentos renderizados por `view.php`. Use os nomes do catálogo de ícones. A escala responsiva, a tipografia, o espaçamento, as bordas e o foco usam os estilos compartilhados do portal.

`app.css` reúne os tokens visuais e a aparência dos componentes reutilizáveis, incluindo os botões. `portal.css` define os estilos de navegação, progresso e diálogos. `codex-settings.css` cuida da disposição dos campos e dos estados específicos do Codex CLI.

- `$renderPageHeader($icon, $title)` renderiza o cabeçalho da página com ícone e título `h1`. Use uma vez por tela.
- `$renderKpiCard($icon, $title, $value)` renderiza um indicador compacto com ícone à esquerda, título e valor textual. Agrupe os indicadores em `<dl class="summary-grid">` para preservar a relação entre títulos e valores. Os cartões dividem o espaço livre da linha e quebram conforme a largura disponível. Use `increaseLabel` para indicar um aumento com uma seta verde ou `renderStatus` para incluir um estado acessível ao lado do valor.
- `$renderContentPanel($id, $icon, $title, $renderBody, $shortcut = null)` renderiza a superfície completa, o cabeçalho e a linha única de 2 px abaixo do título. A tela informa um ID estável e injeta o conteúdo com `$renderBody`, uma função sem argumentos. O atalho opcional recebe `section` com a seção interna e `label` com o nome acessível. Agrupe os painéis em `.workspace-panels` para usar o espaçamento compartilhado.
- Use os argumentos nomeados `classes` para acrescentar classes de composição, `headingId` para preservar um ID de título existente e `fragment: true` para usar o ID do painel em `data-portal-fragment`. Por padrão, o ID do título recebe o sufixo `-title`. Para integrar um comportamento do portal, passe os atributos `data-*` em `data` com os nomes sem o prefixo, como `data: ['update-guide' => $stage]`.

Os componentes escapam os títulos, o valor textual e os atributos do atalho. No corpo do painel, use `$escape()` para dados dinâmicos. O corpo pode incluir listas, controles, formulários ou estados de carregamento.

```php
<?php $renderPageHeader('overview', 'Visão geral'); ?>
<dl class="summary-grid">
    <?php $renderKpiCard('activity', 'Daemon', $status); ?>
</dl>
<?php
$renderContentPanel(
    'codex-usage',
    'code',
    'Codex',
    static function () use ($escape, $summary): void {
        echo '<p>' . $escape($summary) . '</p>';
    },
    ['section' => 'codex', 'label' => 'Abrir configurações do Codex CLI'],
);
?>
```

### Adoção nas telas existentes

1. Use **Visão geral**, **Codex CLI**, **Cloudflare** e **Atualização do sistema** como referências. A **Visão geral** exemplifica o atalho, o **Cloudflare** exemplifica painéis atualizados por fragmentos e **Atualização do sistema** combina dois indicadores de versão com detalhes e ações.
2. Aplique os componentes à tela **Daemon**, mantendo seus destinos, estados e ações.
3. Use **Cofres KeePass** como referência para o catálogo, a edição em diálogo e a configuração de autenticação do perfil. Migre **Mini Apps** por painel. Preserve IDs dos formulários e dos fragmentos AJAX, seletores de JavaScript e a ordem das ações. Mantenha as estruturas próprias de **Conversas**, login, instalação e diálogos.

Em cada migração, verifique a renderização em 320 px e em desktop, a ordem das ações por teclado, o destino e o nome acessível do atalho e a atualização no lugar dos fragmentos. Exercite também o painel com o atalho desativado.

### Próximos componentes a revisar

1. **Campos e dependências.** Compare textos de ajuda e grupos de opções no Codex CLI, Cloudflare e KeePass. Use a relação entre modelo e esforço como exemplo de habilitação dependente.
2. **Composição de formulários.** Compare o agrupamento dos campos, a quebra em telas estreitas e a relação entre o formulário e seu rodapé.
3. **Listas de detalhes.** Compare a apresentação de rótulos e valores, caminhos longos e estados como **Não configurado** e **Indisponível** em **Estado atual** e na configuração do executável.
4. **Feedback no painel.** Compare a apresentação de carregamento, lista vazia, erro e sucesso nos fluxos de busca e consulta.
5. **Diálogos de confirmação.** Compare os dados apresentados antes da confirmação, a ação que recebe o foco inicial e o retorno do foco ao fechar.

## Menu lateral

No celular, apoie o dedo alguns milímetros para dentro da borda esquerda, abaixo do cabeçalho e fora de campos de edição. Segure por cerca de um terço de segundo. Quando a beirada do menu aparecer, arraste para o centro e solte. Soltar antes de completar o arraste recolhe a prévia.

No desktop, arraste a alça na borda direita do menu ou da lista de conversas para ajustar sua largura. Com a alça em foco, use as setas esquerda e direita ou as teclas **Início** e **Fim**. Quando há espaço, o painel pode chegar ao dobro da largura padrão. O navegador lembra as duas larguras separadamente. O menu principal e **Configurações** compartilham a mesma largura.

O logotipo e o nome na barra superior abrem o menu principal, que usa o nome do Shikigami como título. A área dos links rola enquanto **Configurações** e **Sair deste dispositivo** ficam no rodapé.

A engrenagem do rodapé abre **Configurações** na mesma lateral. No grupo **Geral**, **Python e bibliotecas** fica imediatamente antes de **Atualização do sistema**. A seta no cabeçalho volta ao menu principal e devolve o foco à engrenagem.

Abra **Configurações › MCP: Ferramentas › E-mail**. A lista mostra as contas da instância, inclusive as cadastradas no configurador. Com **Adicionar conta**, escolha IMAP ou POP3 para recebimento e SMTP para envio e selecione o perfil e a entrada KeePass da senha. A conta nova é salva como **Inativa**. **Ativar conta** testa cada conexão, e **Testar conexão** está disponível para contas ativas e inativas. O teste confirma a sessão e a autenticação sem ler mensagens nem enviar e-mail. Alterações de conexão em uma conta ativa só são salvas se o novo teste passar.

Use **Editar** para mudar a identidade, os servidores e portas ou as opções avançadas de IMAP, remetentes e diretórios no workspace. Use o controle **Inativar conta** para interromper o uso da conta e sua checagem automática. Use **Remover** e confirme para tirar a conta da instância. O consentimento OAuth fica no configurador de terminal. [Plano da tela de e-mail](mcp-email-plan.md)

Na linha de uma conta com recebimento, clique no relógio **Checagem automática**. Informe a frequência em **Verificar a cada**, em minutos ou horas, e configure as instruções, modelo, esforço, velocidade, política de thread, destino e exceções do filtro de entrada. **Novo chat de notificação** encaminha o resultado para um chat de evento de e-mail. O diálogo sinaliza quando o agendador ou o ingresso de eventos está indisponível e exibe o próximo horário quando o agendador o informa.

O relógio fica verde enquanto a checagem da conta está ativa. **Checar Agora**, ao lado de **Adicionar conta**, solicita uma checagem imediata para cada conta com checagem ativa. Em **Eventos e agendamentos**, o mesmo botão na linha de e-mail solicita somente aquela checagem e a registra no histórico.

Em **Acesso do turno**, escolha **Somente leitura** para analisar e-mails e anexos locais sem MCPs, ou **Turno completo com ferramentas e MCPs da instância** para usar os recursos e as permissões configurados no Codex. O ajuste vale para os e-mails dessa conta que passam pelo filtro de entrada.

Em **Armazenamento e retenção**, escolha se os novos e-mails dessa conta ficam no servidor, são removidos após o primeiro turno confirmado ou são removidos após um prazo em dias. Nos modos de remoção o Akuma preserva o `.eml` completo no workspace. A exclusão depende da cópia verificada e do resultado confirmado do Gateway.

Ao usar **Cancelar** ou pressionar **Esc** com mudanças no cadastro da conta ou na checagem automática, escolha **Continuar editando** para preservar os campos preenchidos ou **Descartar alterações** para fechar o formulário.

## Eventos e agendamentos

Em **Serviços → Eventos e agendamentos**, consulte os agendamentos da instância, com origem, frequência, próxima execução e último resultado. Em telas estreitas, a lista e o histórico aparecem em cartões com os campos rotulados. A checagem automática de e-mail aparece com o ícone do MCP. O cadastro e a frequência são alterados na conta de e-mail.

Selecione um agendamento para ver até dez ocorrências com horários no fuso do navegador, duração, resultado e diagnóstico. Sem JavaScript, a tela usa o fuso do servidor. Em checagens de e-mail, os números da execução e os totais da conta vêm identificados no resultado. **Eventos recentes da conta** mostra, quando há registros, os estados do monitor, do Codex e da entrega. **Atualizar** refaz a consulta da página atual.

Os painéis da lista e do histórico alinham os controles, as mensagens e as tabelas ou cartões ao recuo lateral do cabeçalho. Quando as colunas não couberem, a rolagem horizontal fica dentro da tabela.

Com o agendador parado, a tela lista as definições salvas e apresenta o histórico que já estiver disponível. A próxima execução é informada pelo agendador ativo.

A aba **Agendador** mostra as execuções em andamento e o limite de simultaneidade na mesma linha. Use **Iniciar**, **Parar** ou **Reiniciar** para controlar a execução. **Parar** preserva a preferência para a próxima inicialização do daemon. **Desativar início automático** também para o serviço. O controle **Ingresso de eventos de e-mail** habilita ou pausa o encaminhamento autenticado das contas monitoradas ao Codex.

Em **Configurações › Geral › Cofres KeePass › Senhas de acesso às telas**, cadastre a senha real e a de disfarce. A senha real exige pelo menos seis caracteres e quatro dígitos já servem como senha de disfarce. O par vale exclusivamente para **Ferramentas › Cofre & 2FA** e **Configurações › Geral › Cofres KeePass**. Cada tela tem desbloqueio independente e encerra o acesso quando você sai dela. Ajuste **Bloquear após (minutos)** para aplicar o tempo de inatividade às duas telas. O padrão é cinco minutos.

As configurações de MCP, incluindo **NFS-e Nacional**, usam a sessão administrativa do portal. Quando precisam acessar o cofre, o servidor usa o provedor do perfil KeePass escolhido. [Cadastro de certificado A1 e teste do ADN](../../onmyoji-daemon/docs/mcp-nfse.md)

Em **Cofres KeePass**, a senha real libera o cadastro, a edição e o teste de acesso de cada perfil. A senha de disfarce mostra o painel vazio com a mensagem **“Não foi possível localizar a ferramenta KeePassXC. Verifique a instalação.”** As senhas das telas e as senhas mestras dos cofres são gerenciadas separadamente.

Em **Cofre & 2FA**, as duas senhas exibem o mesmo seletor. Com a autorização real, **Abrir cofre** carrega o índice de nomes e caminhos permitidos pelo perfil. O navegador usa esse índice em memória para navegar e buscar enquanto o cofre estiver aberto. Separe os termos por espaços. Uma busca por `rodrigo msn` encontra entradas que contenham ambos os termos, em qualquer ordem, independentemente de maiúsculas e acentos. A busca mostra apenas os resultados. **Fechar busca** restaura a árvore e a pasta selecionada.

O ícone ao lado do caminho da pasta ou da entrada copia aquele caminho. Os ícones de usuário, chave e relógio consultam o Gateway para copiar o usuário, a senha e o TOTP vigente. O olho abre a tabela de detalhes. A senha começa mascarada e pode ser exibida ou ocultada pelo olho ao lado do valor. **Trocar cofre** volta ao seletor. Com a senha de disfarce, a tentativa de abertura sempre exibe **“Falha ao acessar o KeePass. Verifique a versão da ferramenta.”** [Plano da ferramenta](keepass-access-plan.md)

## Abas com endereço próprio

- Dê a cada aba um link direto com `section` e `tab`, como `?section=cloudflare&tab=contas`. A aba selecionada deve ser restaurada ao abrir ou recarregar o endereço e ao usar **Voltar** ou **Avançar**.
- Use `data-portal-tabs` no grupo, `data-portal-tab` nos links e `data-portal-panel` nos painéis. Use `role="tablist"`, `role="tab"` e `role="tabpanel"`. Ligue cada aba ao painel com `aria-controls` e cada painel à aba com `aria-labelledby`. Indique a seleção com `aria-selected`.
- O foco entra no grupo pela aba selecionada. As setas esquerda e direita, Home e End movem o foco. Enter ou Espaço ativa a aba e atualiza o endereço.

## Links externos

- Abra todo link para uma página externa em uma nova aba, com `target="_blank"` e `rel="noopener noreferrer"`.
- Depois do texto do link, inclua o ícone de link externo. Marque o SVG com `aria-hidden="true"` e `focusable="false"`. Informe **abre em nova aba** no nome acessível do link.
- Use o link **Localizar Account ID e Zone ID no painel da Cloudflare** como referência.

## Campos e formulários

- Para formulários em diálogo, use `data-portal-dialog` no modal, `portal-dialog-form` no formulário e `portal-dialog-body` na área rolável. O cabeçalho e a área de ações ficam visíveis enquanto a pessoa percorre os campos.
- Use `input` com o tipo adequado ao dado, `select` para listas de opções e `textarea` para texto multilinha. O tema aplica a aparência de cada controle em `public/assets/app.css`, inclusive aos campos inseridos por JavaScript. Caixas de seleção, botões de opção e controles como os de arquivo e de cor recebem tratamento próprio.
- Use `form-field` para dispor um rótulo e seu controle quando precisarem desse agrupamento. Reserve classes adicionais para necessidades do componente, como layout, dimensionamento ou comportamento.
- Use `disabled` nos campos que a pessoa não pode editar. Isso inclui valores derivados automaticamente e campos que dependem de uma validação anterior. Habilite o controle assim que a edição ficar disponível.
- Mantenha as dependências na ordem em que serão usadas. Deixe a ação de validação junto aos dados que ela verifica e habilite a próxima etapa após a confirmação do servidor.
- Campos desabilitados ficam fora da submissão. O servidor deve recuperar valores protegidos da configuração ou do cofre. Para indicar que uma credencial já existe, use uma máscara fixa em um campo desabilitado, com o valor real mantido no servidor.

## Botões

- Use `primary-button` na ação principal do painel ou do diálogo, como **Salvar**, **Salvar padrões** e **Confirmar e salvar**. O preenchimento dourado indica a ação em destaque.
- Use `primary-button secondary-button` em ações auxiliares como **Procurar**, **Cancelar** e **Tentar novamente**. O botão usa fundo neutro, borda discreta e texto dourado.
- Prefira manter os botões ativos. Ao acionar um botão, valide os pré-requisitos e mostre uma notificação se algo precisar ser corrigido. Informe a causa e o próximo passo. Valide também no servidor antes de alterar dados.
- Quando precisar desabilitar um botão, deixe claro por que a ação está indisponível. Preserve as dimensões do botão e habilite-o assim que o impedimento terminar.
- Use `form-footer` nos grupos de ações e deixe a ação principal à direita. Mantenha a ordem dos botões no HTML coerente com a ordem visual e preserve o anel de foco para navegação por teclado.

Em **Atualização do sistema**, **Consultar upstream** usa o botão auxiliar à esquerda da ação principal. **Atualizar Shikigami** tem prioridade enquanto houver integração do upstream pendente. **Reiniciar daemon** aparece quando falta somente carregar a versão instalada no daemon. Nos diálogos, **Fechar** e **Adiar** usam o botão auxiliar.

Durante a atualização, o botão mostra **Atualizando…** e o painel acompanha a preservação local, a integração do upstream, a retomada do daemon e a recarga da interface. O check marca as etapas concluídas e o X acompanha o motivo de uma falha. A retomada tem um contador de até dois minutos e uma perda temporária da conexão durante essa espera aparece no próprio painel. Quando a nova versão estiver pronta e o portal responder, o navegador recarrega a página e busca os recursos da nova versão. Consultar o upstream ou iniciar outra tentativa limpa o progresso anterior.

Arquivos TOML versionados usam finais de linha LF em todas as plataformas. A atualização confere o conteúdo dos arquivos marcados como modificados pelo Git. Quando a diferença se limita a metadados do índice ou a finais de linha equivalentes, o painel avança para a etapa de integração e revalida o estado antes de aplicar a versão. A revisão continua exigida para edições no índice e na cópia de trabalho.

Ao confirmar o salvamento ou a publicação das alterações locais, o diálogo fecha e a lista exibe o andamento. Quando a publicação é iniciada pela revisão manual, a lista mostra somente a etapa de salvar alterações locais.

O portal usa URLs baseadas no conteúdo de cada módulo JavaScript, inclusive das dependências importadas. Depois de uma atualização, a página solicita as dependências correspondentes à instalação atual mesmo se o navegador ou o Cloudflare ainda guardar versões anteriores.

Use o ícone de setas circulares para atualização do sistema e o ícone de ramificação para criar um ramo a partir de uma resposta no chat.

Na barra superior, as setas circulares ficam verdes quando a instância está atualizada e amarelas quando uma atualização está disponível. O texto do controle informa o estado e a consulta em andamento tem um indicador próprio.

Na **Visão geral**, **Sistema** exibe a versão instalada e usa o resultado da consulta do cabeçalho. O check verde confirma que a versão está atualizada. A exclamação amarela abre **Atualização do sistema** quando há uma atualização disponível. Na tela de atualização, a seta verde acompanha a versão que precisa mudar. Ela aparece em **Versão instalada** quando o upstream oferece uma versão mais recente e em **Versão do daemon** quando o processo precisa carregar a versão instalada.

O painel **Alterações locais** e o diálogo de revisão usam o losango do Git, criado por Jason Long e adaptado ao dourado dos cabeçalhos do portal. [Logomarca do Git](https://git-scm.com/community/logos) · [Licença Creative Commons Attribution 3.0](https://creativecommons.org/licenses/by/3.0/)

Em **MCP: Integrações**, os SVGs do Forward Email, do Notion, do Omie e do Todoist herdam a cor do tema no menu e nos cabeçalhos das seções. O mascote do Forward Email foi simplificado para manter o rosto legível em tamanho reduzido. Notion e seu logotipo são marcas da Notion Labs, Inc. [SVG do Forward Email](https://github.com/forwardemail/forwardemail.net/blob/master/assets/img/favicon.svg) · [Licença do Forward Email](https://github.com/forwardemail/forwardemail.net/blob/master/LICENSE.md) · [SVG do Omie](https://cdn.omie.com.br/images/2021/favicon.svg) · [SVG do Notion](https://www.notion.com/front-static/shared/logos/block-sticker.svg)

### Controle de ativação

Use **Ativar** e **Inativar** para ações sobre contas. Exiba **Ativa** ou **Inativa** como estado da conta. Para o controle, combine `primary-button secondary-button catalog-icon-button activation-switch` com `role="switch"` e `aria-checked` para representar o estado atual. O nome acessível identifica a ativação do item e permanece estável. O `title` informa a próxima ação.

Use `activation-switch-icon` dentro do botão. O ícone é verde (`--mint`) quando o item está ativo e vermelho (`--red`) quando está inativo. A cor acompanha o estado atual. A moldura, o fundo e qualquer texto usam o estilo do botão secundário nos dois estados. O indicador se move para a direita quando o item está ativo e para a esquerda quando está inativo.

### Botão em execução

Quando uma ação continuar após o clique, mantenha a aparência primária ou secundária do botão, bloqueie um novo acionamento e mostre o indicador de execução.

- Use `data-portal-busy-button="keep-label"` com um `data-portal-busy-label` vazio para mostrar o indicador ao lado do rótulo original, como em **Procurar** no Codex CLI. O indicador é decorativo e respeita a preferência de movimento reduzido pelo CSS compartilhado.
- Durante a operação, aplique `disabled` e `data-portal-busy` ao botão. Marque também `aria-busy="true"` no botão ou no formulário. O portal gerencia esse estado durante requisições de `data-portal-form`. Em fluxos próprios, mantenha o estado enquanto a tarefa estiver ativa, inclusive entre consultas ao servidor.
- Ao concluir, falhar ou cancelar, remova o bloqueio temporário e `data-portal-busy`. Volte `aria-busy` a `false` ou remova o atributo.
- Para exibir um rótulo curto de execução como **Verificando…**, use `data-portal-busy-button` com o rótulo original no primeiro `span` e o texto de execução no `span` com `data-portal-busy-label`.

```html
<button class="primary-button secondary-button" type="button" data-portal-busy-button="keep-label">
    <span data-portal-busy-label aria-hidden="true"></span>Procurar
</button>
```

Enquanto o botão sinaliza que a ação está em execução, o painel pode anunciar a etapa, resultados parciais e orientações em uma região local com `role="status"`.

## Painéis e ações

- Alinhe à direita, por padrão, os botões do rodapé dos painéis e dos diálogos. Preserve esse alinhamento em telas estreitas e deixe os botões quebrarem em mais de uma linha quando necessário.
- Use as ações AJAX do portal e atualize os blocos afetados pela resposta.
- Ao carregar uma seção, mostre o indicador no corpo da página e mantenha o menu disponível. Quando um painel carregar ou atualizar dados de forma independente, coloque o indicador dentro do próprio painel. Retire o indicador quando a requisição terminar.
- Mantenha o detalhamento do andamento perto do conteúdo afetado. Em tarefas que continuam no servidor, mantenha esse estado entre as consultas. Anuncie estados transitórios em uma região local com `role="status"`.
- Reserve as notificações do portal para avisos, falhas e resultados de ações. Use o diálogo para escolhas ou confirmações que exigem uma decisão antes de continuar.
- Se uma verificação impedir a confirmação, mostre no diálogo o motivo e as ações disponíveis. Se a falha encerrar o fluxo, feche o diálogo ao notificar ou exiba o motivo nele com **Fechar**. Use **Cancelar** enquanto houver uma ação pendente que o usuário possa abandonar.
- Explique o problema com o motivo que a validação identificou e indique como resolver. Use mensagens como “Configure uma conta Cloudflare em Contas e Zonas antes de cadastrar túneis” ou “A Cloudflare recusou a autenticação. Confira o API Token da conta no KeePass”. Evite mensagens genéricas como “Falha ao inserir túnel”.

### Separadores

- Reserve a linha de margem a margem para a borda abaixo do título e para dividir seções com funções distintas dentro do mesmo painel.
- Separe os campos e os botões da mesma seção com espaçamento. No template de painel, o rodapé do formulário acompanha a seção sem uma linha inteira acima.
- Use `detail-list detail-list-plain` para listas tabulares de rótulos e valores. Alinhamento e espaçamento vertical compacto distinguem os itens, como em **Estado atual** e **Configuração do executável** do Codex CLI.

## Cadastros e listagens

Todas as tabelas da interface usam fundos alternados nas linhas do corpo (`tbody`): a primeira linha usa `--table-row-odd` (`--surface`) e a segunda usa `--table-row-even` (`--surface-hover`), repetindo a sequência. O padrão compartilhado fica em `public/assets/app.css` e cobre tabelas do portal, diálogos, detalhes do cofre, mensagens de Conversas e prévias Markdown de Skills, inclusive linhas inseridas ou substituídas por JavaScript.

Aplique o mesmo fundo à linha inteira e às suas células `th` e `td`; o cabeçalho e a legenda mantêm seus estilos próprios. No responsivo, preserve a faixa de cor quando uma linha virar uma grade, como em Túneis, incluindo a área das ações. Use os tokens do tema, sem cores locais por tela e sem alterar as cores semânticas de texto, estados ou botões. Novas tabelas devem usar `thead` e `tbody` para herdar esse padrão automaticamente.

Use `$renderDataTable($headings, $renderRows, caption: $caption)` para uma tabela de leitura, como a revisão de alterações locais. O template fornece a estrutura, os títulos de coluna e o estilo do cabeçalho. O corpo informa as linhas e usa `th scope="row"` no identificador. Informe `caption` para apresentar o nome da tabela ou `headingId` para associá-la a um título visível do painel. Use quebra de linha para caminhos longos.

Use **Contas** e **Zonas** do Cloudflare como referência para tabelas de cadastro. O template `$renderCatalogTable($headingId, $identifierTitle, $rows, $renderActions)` recebe o ID do título do painel, o título da primeira coluna, as linhas com `id` e `label` e a função que renderiza as ações de cada linha.

- Use o template de painel com a classe `catalog-panel`. A tabela fica próxima às bordas do painel e seu cabeçalho usa um fundo discreto. Use espaçamento entre os itens e antes do rodapé.
- O identificador usa a largura disponível, fica alinhado à esquerda e é marcado com `th scope="row"`. A coluna **Ações** ocupa a largura necessária ao conteúdo. Alinhe seu título e o grupo de botões à direita de cada item. Quando as ferramentas passarem para uma linha própria no celular, mantenha o grupo à direita.
- Inclua apenas ações que se aplicam ao item. Use `primary-button secondary-button catalog-icon-button` para **Editar** com o lápis e **Testar** com o frasco. Use `primary-button catalog-icon-button danger-button` para **Excluir** com a lixeira. Reserve o check para indicar resultados.
- Abra a edição em um diálogo modal e peça confirmação em um diálogo antes da exclusão. Inclua `title` e um `aria-label` que identifique a ação e o item em cada botão de ícone. Durante o teste, use o estado de botão em execução.
- Em **Contas** e **Zonas**, mantenha a lixeira visível e deixe o servidor validar os vínculos ao confirmar a exclusão.
- Use `form-footer catalog-footer` para as ações do catálogo, como **Incluir**. Deixe a ação principal à direita e mantenha a ordem visual dos controles na navegação por teclado.
