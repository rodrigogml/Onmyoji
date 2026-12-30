# Gravação e modo rádio nas conversas Web

O rádio funciona por turnos. Envie uma mensagem, digitada ou falada, e continue usando o painel enquanto o agente trabalha. O texto completo aparece primeiro. A narração fica na mesma resposta e pode ser ouvida novamente no histórico.

## Escolher a modalidade

Configure o [EccoVox no Gateway Web](ui-guide.md#eccovox), habilite **Permitir respostas sintetizadas** e reinicie o daemon. No menu de três pontos da conversa, escolha uma modalidade. A seleção vale para os próximos envios daquela conversa na aba, inclusive após recarregar a página quando o armazenamento da sessão estiver disponível.

| Modalidade | Resultado |
| --- | --- |
| Texto | A leitura por mensagem continua disponível sob demanda. |
| Texto e áudio | O Gateway solicita uma resposta concisa quando possível e prepara a voz para reprodução manual. |
| Modo rádio | O agente responde normalmente. O Gateway prepara a versão falada e a aba que enviou a mensagem tenta reproduzi-la uma vez. O indicador ao lado do título identifica a modalidade. |

Desativar o rádio interrompe a reprodução automática e descarta as oportunidades de tocar ainda pendentes. Uma narração já solicitada continua sendo preparada no servidor.

## Gravar com interrupções

1. Abra o chat por HTTPS ou em loopback e toque no microfone.
2. Use **Pausar gravação** para interromper a captura. O relógio para e o intervalo em pausa fica fora da nota. O navegador pode manter o indicador de acesso ao microfone porque a sessão continua aberta.
3. Use **Retomar gravação** para continuar a mesma nota. Mesmo em pausa, é possível parar e revisar a gravação, transcrevê-la no rascunho ou descartá-la.

Ao trocar de conversa, uma nota em andamento é encerrada no rascunho de origem. Uma gravação pausada pode permanecer aberta ao alternar de aba. O navegador ou o sistema operacional pode interromper o acesso ao microfone durante uma chamada ou descartar a página. Para preservar a nota antes de fechar a página, pare a gravação e aguarde o rascunho.

Enviar a nota do microfone preserva o áudio e a identificação de transcrição automática quando habilitada. **Transcrever áudio** converte a gravação em texto editável antes do envio. Arquivos de áudio enviados pelo clipe continuam sendo referências. Essas escolhas são independentes da modalidade de resposta.

## Quando a voz toca

O rádio acompanha a resposta final de cada envio feito nesta aba. A conversa precisa estar selecionada, visível e em foco na conclusão e na chegada da narração. Uma gravação, inclusive pausada ou aguardando autorização, e outra mídia em reprodução impedem o início automático. Abrir o microfone tem prioridade e pausa a fala do rádio.

> [!IMPORTANT]
> O player continua disponível se a oportunidade de tocar passar. Fechar o gravador, encerrar outra mídia, voltar ao chat ou recarregar o histórico não inicia uma fila de reprodução. Se o navegador bloquear o som, toque em **Reproduzir**.

Ao recuperar o foco, o painel consulta o estado do pedido. Se o turno ainda estiver em andamento, a nova resposta poderá tocar. Se o texto foi recebido em foco e a voz ainda está sendo preparada, a consulta acompanha a narração. Em navegadores com Web Locks, a proteção contra sobreposição também considera as outras abas da mesma origem do painel. Reprodutores externos ao painel estão fora desse controle.

## Contrato de entrega

O envio usa `reply_mode: "radio"` inclusive nas ações de blocos. O Gateway registra a escolha com a mensagem na admissão. Envios de rádio só são agrupados com outros envios de rádio. A migração automática para o esquema 47 preserva as mensagens e as sínteses pendentes anteriores. A preferência de rádio permanece separada da orientação de concisão do modo de áudio manual.

O [processador de voz](../../onmyoji-daemon/src/onmyoji_daemon/web_conversations/voice.py) retoma pendências após reinício e publica a narração na resposta final. Ela pode coexistir com uma música ou um arquivo de voz da própria resposta. Apenas a narração é elegível para tocar automaticamente. A aba associa a resposta ao envio por `in_reply_to` e conserva essa autorização apenas em memória.

O [preparo da narração](../../onmyoji-daemon/src/onmyoji_daemon/web_conversations/narration.py) aplica as preferências de omitir, mencionar, resumir ou detalhar por componente, inclusive para tabelas e diagramas Mermaid. Quando a fala ultrapassa o orçamento, a prosa pode ser condensada em uma chamada isolada de adaptação de texto. Uma adaptação que altere a sequência de números ou perca trechos é descartada. O texto original e os componentes do chat permanecem intactos.

A síntese respeita o menor limite de caracteres do canal e do MCP. O rádio pode reunir até oito segmentos em um único anexo. WAV usa a biblioteca do Python. MP3 e FLAC precisam do FFmpeg para a junção. Se a fala completa não couber ou a junção falhar, o primeiro trecho aproveitável é identificado como **Trecho da resposta**. Quando a síntese ou as cotas impedem a publicação, o texto continua disponível.

## Evolução futura da transcrição

A avaliação de vocabulários é uma etapa separada. Uma proposta é comparar, com autorização, o mesmo conjunto de gravações no EccoVox e em uma transcrição de referência, conferindo as divergências com a fala original e as correções do operador. Medir separadamente nomes próprios, termos em outras línguas, siglas e segmentação. Avaliar vocabulários por projeto e por usuário sem promover automaticamente um termo privado para outro contexto.

O rádio não cria um acervo adicional de vozes, nem envia gravações para comparação ou treinamento.
