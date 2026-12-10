# Respostas finais por blocos

O Gateway envia um `outputSchema` no início dos turnos interativos da Web e do Telegram. O Codex retorna um objeto com `version: 1` e um array `blocks` na ordem de apresentação. O Gateway valida a mensagem final de um turno concluído e resolve os arquivos antes de confirmar sua publicação. A Web guarda uma mensagem de assistente, mesmo quando ela contém vários componentes.

```json
{
  "version": 1,
  "blocks": [
    { "type": "markdown", "text": "O **relatório** está disponível." },
    { "type": "file", "source": "outbox", "reference": "relatorio.pdf", "caption": "Versão consolidada" },
    { "type": "sticker", "sticker_id": "confirmado" }
  ]
}
```

O contrato anuncia os tipos compatíveis com o canal. No Telegram, mídia exige a capacidade habilitada e o contexto autorizado. Arquivos referenciam o nome no outbox, um caminho autorizado no workspace ou o ID de um anexo da conversa. Figurinhas referenciam o catálogo já configurado. O agente pode consultar o catálogo, reservar o outbox e gerar artefatos com suas ferramentas. A publicação da resposta final ocorre quando o turno termina.

## Componentes disponíveis na Web

| Bloco | Comportamento |
| --- | --- |
| `text` e `markdown` | Texto literal ou conteúdo formatado com os controles existentes de código. |
| `html` | Fragmento sanitizado, com elementos semânticos e seções recolhíveis. |
| `svg` e `mermaid` | Imagem vetorial e diagrama com descrição para leitura alternativa. Mermaid tem visualização isolada e acesso ao código. |
| `table`, `grid` e `chart` | Tabela copiável, grid com busca e ordenação, e gráfico de barras com valores visíveis. Um grid editável envia mudanças por célula e exibe os valores aceitos. |
| `question` | Escolha única ou múltipla e campo livre opcional. |
| `file`, `image`, `audio`, `voice` e `sticker` | Download, visualizador, reprodução ou figurinha, conforme o tipo. PDFs são anexos. |
| `image_edit` | Visualizador, rotação, recortes predefinidos e reenvio da versão em PNG. |
| `miniapp` | Abertura de um Mini App publicado. Experiências com scripts e fluxo próprio usam esse ambiente. |

Blocos interativos mantêm sua identidade na mensagem. A Web submete a ação na API autenticada de mensagens com `block_reply`, incluindo o identificador da mensagem, do bloco e o valor da ação. A pergunta usa `selected` e `text`. O grid usa `changes` com coordenadas iniciadas em zero. A imagem editada usa um anexo enviado pelo fluxo normal da conversa. O Gateway valida a ação contra o bloco original e admite uma nova entrada pela fila. O mesmo `client_message_id` devolve o recibo da tentativa em caso de retry.

No Telegram, o Gateway entrega texto, mídia e figurinhas na ordem dos blocos. Perguntas de escolha única podem usar botões na DM do owner. Cada botão referencia a própria entrega e fica disponível por até 24 horas. Escolhas múltiplas e perguntas sem botões são apresentadas em texto. Interações que precisam de uma resposta antes de o turno acabar continuam usando o fluxo de perguntas do turno ativo.

> [!NOTE]
> Respostas antigas em texto continuam legíveis no histórico. O envio dinâmico durante o trabalho e a composição nos fluxos sem `turn/start` explícito continuam disponíveis, inclusive em metas nativas. Uma resposta estruturada recuperada usa o registro de finalização e as mesmas chaves de entrega.

O Gateway limita o envelope a 51 blocos e 64 KiB. Isso permite uma resposta de texto acompanhada de até 50 anexos quando as cotas do canal e da conversa comportarem o lote. Um bloco inválido ou indisponível aparece como aviso na posição original. Uma falha de transporte incerta preserva o registro da entrega para evitar repetir um envio possivelmente concluído.
