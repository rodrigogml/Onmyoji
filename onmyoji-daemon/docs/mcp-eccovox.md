# EccoVox no MCP interno

O módulo `eccovox` oferece transcrição de áudio e síntese de fala pelo runtime local EccoVox. O MCP atua como cliente desse runtime; criar um perfil não instala nem inicia o EccoVox.

> [!NOTE]
> A configuração ausente ou inválida produz `invalid_config`; perfil ausente ou
> desabilitado produz `profile_unavailable`. Falhas de conexão e timeout
> preservam `runtime_unavailable` e `timeout`. Na transcrição, HTTP 404, 405 e
> 501 produzem `transcription_unsupported`; outros erros HTTP continuam como
> `runtime_error`. O Gateway Telegram usa esses códigos para distinguir
> suporte não configurado, endpoint sem suporte e falhas de processamento.

## Configuração

Use **Configurações › MCP: Integrações › EccoVox** na WebUI ou **MCP › EccoVox** no setup. Cada perfil tem nome, descrição de contexto, estado, endpoint HTTP, voz e idioma padrão, pasta de saída e raízes autorizadas no Work. A saída automática usa `.onmyoji/eccovox/output` em uma raiz de escrita autorizada. O endpoint sugerido é `http://127.0.0.1:8870`. A opção de rede privada permite selecionar um IP literal de uma LAN ou VPN confiável.

A configuração fica em `configs/mcp/eccovox.toml`. A aba **Integração** edita os limites compartilhados de processamento. Na aba **MCP**, perfis novos são salvos inativos, inclusive quando o runtime estiver indisponível. **Testar conexão** consulta saúde e capacidades. A ativação exige que o teste passe. Voz e idioma podem herdar o runtime ou usar opções anunciadas em `GET /v1/capabilities`.

Sem perfil habilitado, nenhuma ferramenta é publicada. Um único perfil é selecionado implicitamente; com vários, `eccovox.list_profiles` apresenta os contextos e as chamadas exigem `profile`.

## Ferramentas e dados

| Ferramenta | Comportamento |
| --- | --- |
| `eccovox.get_health` | Consulta saúde, versão e capacidades informadas pelo runtime. |
| `eccovox.transcribe_audio` | Lê `audio_path` em uma raiz autorizada e retorna texto e metadados disponíveis. Aceita `language` e `runtime_profile` opcionais. |
| `eccovox.synthesize_speech` | Converte `text` em áudio no `output_path` autorizado ou, sem esse campo, na pasta padrão de saída do perfil. Aceita formato, voz, idioma, velocidade e perfil do runtime; exige `confirm=true`. |

Na transcrição, os formatos aceitos são WAV, MP3, M4A, MP4, OGG, Opus, WebM e FLAC. Na síntese, são MP3, WAV, Opus e FLAC; a extensão de saída deve coincidir com o formato solicitado. O perfil MCP escolhe a conexão, as permissões locais e a voz usada quando a chamada não a substitui; `runtime_profile` seleciona um perfil do próprio EccoVox.

## Arquivos e uso pelo Telegram

O serviço confere os caminhos resolvidos contra `readable_roots` e `writable_roots` e aplica os limites configurados de áudio, texto e timeout. A síntese pode substituir o arquivo de saída existente dentro da raiz autorizada.

O Gateway usa o mesmo catálogo para Web e Telegram. Cada canal pode selecionar um perfil ativo e definir voz e idioma próprios ou herdar os valores do perfil. Os ajustes dos canais ficam em `configs/daemon/services/gateway/media.json` e são carregados no reinício do daemon.

Ao confirmar um vínculo que precisa de acesso à pasta temporária do canal, o painel concede somente a leitura da pasta Web ou a leitura e escrita da pasta Telegram. Troque ou remova os vínculos antes de inativar ou excluir um perfil. Após trocar o vínculo de um canal em uso, reinicie o daemon antes de desativar o perfil anterior. [Configuração de voz do Telegram](Telegram.md#voz)
