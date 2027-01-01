# Onmyōji para Android

O aplicativo exige Android 10 ou mais recente e Android System WebView atualizado. O painel usa a mesma interface da PWA em uma WebView. O código Kotlin cuida da chamada, do reconhecimento local dos comandos, do compartilhamento, dos downloads e das notificações. A variante de teste para Android Auto usa a Android for Cars App Library.

## Obter e atualizar o aplicativo

No navegador do celular, entre no painel, abra **Ferramentas → Aplicativos** e toque em **Baixar APK**. Confira a versão e o tamanho do arquivo. Abra o APK baixado e confirme a instalação no Android. O mesmo pacote contém as funções do celular e a integração experimental com Android Auto. O [Android App Bundle](https://developer.android.com/guide/app-bundle) serve à publicação no Google Play. Ele fica fora da página de downloads.

O primeiro APK de desenvolvimento, versão 1.0.0, usava uma chave de teste. Se ele estiver instalado, preserve os rascunhos locais e remova essa versão antes de instalar o primeiro APK assinado pelo publicador. Será preciso entrar de novo. O histórico das conversas fica na instância. Nas próximas versões, o Android reconhece a mesma assinatura e oferece a atualização pelo novo APK.

A partir de `Onmyoji-1.0.1.apk`, o nome do instalador indica a versão do aplicativo. A página mostra separadamente a versão do Onmyōji que o distribui. O APK assinado anterior, identificado como `2027.01.01.2`, aceita a atualização para 1.0.1 porque o código numérico do Android continua crescendo.

Depois de atualizar a instância, reabra ou recarregue o painel para receber alterações web, como layout, estilos e funcionalidades implementadas no servidor ou na PWA. Uma página já aberta pode continuar com os recursos anteriores. Mudanças em Kotlin, permissões, Android Auto, ícone do instalador, modelo de voz local ou novos recursos da ponte exigem instalar o APK atualizado. A distribuição acompanha toda versão do Onmyōji, inclusive quando a mudança é exclusiva da Web. O app já instalado continua na versão anterior até a confirmação da atualização pelo usuário.

## Primeiro uso no celular

1. Atualize o painel e o daemon juntos. Confira se Conversas está habilitado, se a instância tem transcrição e narração configuradas e se permite anexos de voz WAV. O telefone precisa alcançar a origem HTTPS e confiar no certificado.
2. Abra o app e informe apenas o endereço do painel, incluindo a porta quando necessária, como `https://painel.exemplo.org`. Não use caminhos, credenciais nem parâmetros na URL. Faça login pelo painel.
3. Com o veículo estacionado, abra ou prepare uma conversa. Escolha **Ligar**, confirme o destino e conceda o microfone. É possível testar pelo celular sem conectar uma central. O botão de telefone volta à ligação em curso.
4. Aguarde **Pode falar**. O microfone detecta o início da fala. Faça uma pausa curta depois da mensagem, diga **Câmbio** isoladamente e aguarde. Uma pausa comum mantém a gravação aberta. O comando de envio reconhecido sai da gravação antes do envio.
5. Para desistir, diga **Cancela a fala** e faça dois segundos de silêncio. Se continuar falando antes do prazo, o cancelamento perde efeito. Um comando isolado também pode retirar a última nota ainda na fila. O app não interrompe uma execução já iniciada.
6. Use **Pausar** ou **Retomar**, **Cancelar** e **Enviar** para controlar a gravação pelo celular. O histórico reúne os áudios por autor e hora. Toque para ouvir ou pausar. A duração aparece após carregar. A ligação omite texto e transcrições.
7. Encerre pela interface de chamada, pela notificação ou pelo celular. Ao encerrar, gravações locais sem envio são descartadas. Mensagens aceitas pelo servidor permanecem na conversa.

Em **Áudio → Conversação por voz**, personalize os comandos, a sensibilidade, a interrupção da reprodução, a retomada após cancelar e os intervalos de silêncio. O envio automático por silêncio vem desligado. Ao habilitá-lo, o intervalo inicial é de três segundos. As preferências ficam no aparelho e valem a partir da próxima chamada.

Com cancelamento de eco disponível e interrupção habilitada, falar durante a reprodução pausa a resposta. Cancelar retoma do ponto anterior se a opção estiver ligada. Enviar outra fala mantém a anterior no histórico. Sem cancelamento de eco, a escuta ignora o período de reprodução para evitar que o app grave a própria voz.

## Conexão e privacidade

- A ponte `OnmyojiNative` versão 1 atende o documento principal do painel configurado. Downloads autenticados e solicitações ao servidor respeitam a origem HTTPS. O compartilhamento recebido abre um rascunho para revisão.
- A sessão usa o login do painel e proteção CSRF. O serviço renova a sessão de voz a cada 25 segundos. A autorização expira no servidor em 90 segundos sem renovação. Uma nova conversa é criada no primeiro envio.
- Cada fala usa uma nota WAV mono de 16 kHz. O limite é o menor entre a política de anexos e cinco minutos. No limite, a captura pausa para uma decisão. Em caso de falha, confira a conversa antes de tentar novamente. A tentativa reutiliza os identificadores do envio enquanto a ligação estiver ativa.
- O reconhecimento dos comandos é local. A transcrição do conteúdo e a narração da resposta dependem da instância. Só a narração final vinculada a uma fala da chamada atual entra na reprodução automática. Outros anexos ficam para reprodução manual.
- Os canais **Ligações**, **Conversas** e **Eventos** usam as configurações do Android. A consulta a novos avisos ocorre com o painel ativo ou durante a ligação. Sem FCM, não há garantia de aviso nativo com o app encerrado. O navegador mantém o Web Push.
- Em caso de falha de conexão, confira endereço, certificado e rede na tela de reconexão. Se o painel recusar a sessão, faça login novamente. Se o botão de ligação estiver ausente, confira a versão do painel e a atualização do WebView.

## Android Auto em teste

Na variante com projeção, escolha **Continuar**, **Favoritas**, **Recentes** ou **Nova conversa**. Os títulos identificam as conversas. Não há prévias de mensagens. O catálogo do painel fornece projeto, modelo, especialista, trabalho, skills, esforço, velocidade, aprendizado e planejamento conforme disponibilidade. As listas respeitam os limites da central. A configuração extensa deve ser feita com o veículo estacionado.

A categoria experimental `CALLING` exige uma ligação integrada ao Telecom. Durante a chamada, [o Android Auto substitui as telas do aplicativo pela interface do sistema](https://developer.android.com/training/cars/communication/calling). Os controles detalhados e o histórico ficam no telefone. A central pode restringir o início da chamada. Nesse caso, inicie pelo celular antes de dirigir. Confirme a rota de áudio no veículo.

A aceitação de chamadas para um agente de IA ainda precisa ser validada. Mantenha a variante com templates em teste interno ou fechado. Para validar em veículo, use uma origem de instalação aceita pelo Android Auto. A opção de fontes desconhecidas não se aplica a apps com templates. Consulte [testes em veículos](https://developer.android.com/training/cars/testing) e [Desktop Head Unit](https://developer.android.com/training/cars/testing/dhu). Instalar o APK diretamente permite testar o telefone, sem garantir a projeção.

## Compilação e validação

Use Python 3.11+, JDK 21, Gradle 8.14.3 e Android SDK 36. Configure `JAVA_HOME` e `ANDROID_HOME` e deixe o Gradle no PATH ou indique o executável em `GRADLE`. Na raiz do repositório, execute

```text
python -B android-app/build.py testDebugUnitTest lintDebug assembleDebug assembleDebugAndroidTest bundlePilot assembleRelease
```

O script baixa e verifica o SHA-256 do [modelo português vosk-model-small-pt-0.3 da Alpha Cephei](https://alphacephei.com/vosk/models) e o inclui no pacote. O modelo e o Vosk usam a [licença Apache 2.0](https://www.apache.org/licenses/LICENSE-2.0). A primeira compilação também precisa das dependências Android. Os resultados ficam em `tmp/android/build/outputs/`.

| Variante | Artefato | Destino |
| --- | --- | --- |
| debug | `apk/debug/` | APK de desenvolvimento assinado com chave de teste, com integração automotiva |
| pilot | `apk/pilot/` e `bundle/pilot/` | APK para assinatura e distribuição pelo painel e AAB opcional para teste interno ou fechado no Google Play |
| release | `apk/release/` | APK sem assinatura para telefone, sem templates automotivos |

### Identidade visual

O mesmo APK atende a diferentes instâncias. No primeiro acesso, a tela de conexão usa a identidade do Onmyōji. O aplicativo guarda a origem HTTPS informada nas preferências privadas do aparelho e abre o painel em uma WebView. A sessão é a do painel. A tela de login e as páginas Web usam a Skin oferecida pela instância. O ícone do aplicativo, a abertura do sistema e os controles nativos de voz continuam usando os recursos comuns do APK.

### Publicação pelo repositório da base

A máquina que publica a base usa JDK 21, Gradle 8.14.3 e Android SDK Build Tools 36.0.0. Instâncias que recebem as versões pelo Git dispensam essas ferramentas. O diretório `android-app/distribution/` contém o produto final, com um único APK assinado e seu manifesto JSON. O histórico de versões fica no Git. A compilação intermediária usa `tmp/android/`.

1. Preserve uma cópia de segurança privada de `configs/android-publisher/` no publicador. A chave e a senha ficam fora do Git, do APK e da área de downloads. Em uma troca de máquina, restaure ambas antes de publicar. O comando `python -B android-app/distribute.py --init-key` é exclusivo da criação inicial de uma identidade. Ele recusa substituir uma identidade ou um instalador existente.
2. Em uma nova cópia do repositório de publicação, habilite o hook local com `python -B android-app/distribute.py --install-hook`. Se já houver um hook próprio, integre a chamada `python -B android-app/distribute.py --staged` ao pre-commit do publicador. Os repositórios das instâncias conservam seus próprios hooks.
3. Incremente `SETUP_VERSION` e prepare para commit os arquivos validados. O `versionCode` continua derivado da data e revisão da base, com 10 mil revisões por dia a partir de 2020. Android usa esse número para ordenar atualizações.
4. Escolha o próximo `versionName` em `android-app/version.txt`. Para correções e recompilações de distribuição, o hook incrementa automaticamente a revisão se mantiver o valor anterior. Para uma funcionalidade compatível, aumente o segundo número e zere o último. Para uma mudança incompatível, aumente o primeiro e zere os demais. Por exemplo, a partir de 1.3.7, as escolhas são 1.3.8, 1.4.0 e 2.0.0. Prepare qualquer alteração explícita do arquivo antes do commit.
5. O hook compila a variante pilot, assina, verifica e inclui o arquivo de versão, o APK `Onmyoji-X.Y.Z.apk` e o manifesto no mesmo commit. Substitui apenas o pacote da publicação anterior. Uma troca de certificado, regressão de versão ou falha na compilação interrompe a publicação.
6. Para pré-validar a distribuição antes do commit, use `python -B android-app/distribute.py --publish` e `python -B android-app/distribute.py --check`. Inclua a atualização de `version.txt` e a troca do APK e do manifesto no índice do Git. A pré-validação e o commit da mesma publicação usam a mesma versão. A verificação funciona sem acesso à chave. Execute `python -B -m pytest tests/test_android_distribution.py tests/test_web_applications_http.py` para validar o download e a integridade.

O painel autenticado confere versão, estrutura do pacote, tamanho e SHA-256. Se a atualização for interrompida e os arquivos divergirem, a página informa a indisponibilidade. Em uma instância antiga com conexão lenta, o primeiro download da base pode superar o limite do atualizador web anterior. Nesse caso use a atualização pelo setup.

### Verificações antes de ampliar o teste

- Execute os testes de navegador em `tests/test_web_native_bridge_browser.py` e os testes de voz do servidor com `python -B -m pytest`. Use um emulador descartável sem entrada de áudio e sem login para `connectedDebugAndroidTest`.
- Em uma instância de teste com voz ativa, abra uma conversa existente e crie outra. Verifique o envio de uma única nota por turno, o retorno narrado, a reprodução manual e a ausência de reprodução automática de mensagens antigas.
- No DHU com telefone compatível, confira autorização do host, listas, seleção de projeto e especialista, confirmação, tela de chamada, mudo, espera, retomada e encerramento. Teste também a chamada iniciada no telefone antes da abertura dos menus da central.
- No veículo parado, valide roteamento Bluetooth, eco, interrupção, comandos com ruído, outra ligação, rede intermitente, bloqueio da tela e desconexão. Confira a liberação do microfone e a ausência de envio tardio antes de considerar a integração validada.
