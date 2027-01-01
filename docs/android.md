# Onmyōji para Android

O aplicativo exige Android 10 ou mais recente e Android System WebView atualizado. O painel usa a mesma interface da PWA em uma WebView. O código Kotlin cuida da chamada, do reconhecimento local dos comandos, do compartilhamento, dos downloads e das notificações. A variante de teste para Android Auto usa a Android for Cars App Library.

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
| pilot | `bundle/pilot/` | AAB sem assinatura com integração automotiva, para assinatura do responsável e teste interno ou fechado |
| release | `apk/release/` | APK sem assinatura para telefone, sem templates automotivos |

Mantenha as chaves de assinatura fora do repositório. As variantes compartilham o identificador do app. Use aparelhos ou perfis de teste separados ao trocar de assinatura para preservar os dados.

### Verificações antes de ampliar o teste

- Execute os testes de navegador em `tests/test_web_native_bridge_browser.py` e os testes de voz do servidor com `python -B -m pytest`. Use um emulador descartável sem entrada de áudio e sem login para `connectedDebugAndroidTest`.
- Em uma instância de teste com voz ativa, abra uma conversa existente e crie outra. Verifique o envio de uma única nota por turno, o retorno narrado, a reprodução manual e a ausência de reprodução automática de mensagens antigas.
- No DHU com telefone compatível, confira autorização do host, listas, seleção de projeto e especialista, confirmação, tela de chamada, mudo, espera, retomada e encerramento. Teste também a chamada iniciada no telefone antes da abertura dos menus da central.
- No veículo parado, valide roteamento Bluetooth, eco, interrupção, comandos com ruído, outra ligação, rede intermitente, bloqueio da tela e desconexão. Confira a liberação do microfone e a ausência de envio tardio antes de considerar a integração validada.
