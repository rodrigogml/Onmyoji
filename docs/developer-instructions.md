# Developer instructions

O Codex-CLI nativo, o Console interativo Onmyōji e as conversas Web e Telegram compartilham a composição-base. A composição comum inclui regras versionadas do Onmyōji, identidade da instância, instruções locais do Shikigami e contribuições dos MCPs ativos. Na Web, a fonte opcional `operations.md` na raiz da instância reúne as orientações compartilhadas. Uma [chamada especializada](../onmyoji-daemon/docs/especialistas-web.md) substitui a identidade e as instruções particulares do Shikigami pelo papel do BigHeads e, quando selecionado, pelo trabalho escolhido. Na Web, as instruções adicionais de projeto e conversa entram antes do contrato do canal. No Telegram, o Gateway de Conversas acrescenta o contrato do canal, suas capacidades e os metadados confiáveis do turno. Mensagens, anexos e transcrições chegam como entradas do turno.

Os recursos comuns estão em `onmyoji-daemon/resources/instructions/`. A personalização opcional do Shikigami fica em `instructions.md`, na raiz da instância. Quando o arquivo não existir, a composição segue somente com as regras comuns e do canal. Nas conversas Web que já usaram especialistas, a troca do contrato efetivo abre uma nova sessão interna com o histórico público autorizado. Nos demais fluxos, ao mudar a composição estrutural, o Gateway retoma a thread existente e atualiza a revisão auditada na próxima mensagem; alteração de modo texto/áudio reaplica apenas o overlay do canal. Somente `/new` ou ausência confirmada da thread descarta a referência de contexto. Falha transitória de retomada preserva essa referência.

> [!WARNING]
> Em um ensaio local no Windows com `codex-cli 0.179.0`, o Gateway Web enviou as novas instruções de projeto em `thread/resume`, mas o provedor continuou recebendo as instruções originais. A prévia e a revisão auditada identificam a composição preparada pelo Gateway. Em conversas sem a troca automática de sessão, para alterações que exigem aplicação imediata, confira a versão do runtime e inicie uma nova conversa com as instruções atualizadas. Consulte o [ensaio de retomada e troca de contexto](draft/especialistas-por-mensagem.md#o-que-o-app-server-efetivamente-entregou).

O Gateway de Conversas exige App Server. No menu Codex-CLI, `Executar Codex-CLI` abre o cliente nativo com o `CODEX_HOME`, o bloco nativo gerenciado em `config.toml`, a composição de developer instructions injetada por `--config` e diretórios adicionais já configurados. `Console interativo Onmyōji` é o modo opcional `onmyoji_daemon.cli interactive`, que usa exatamente a mesma composição-base por meio do protocolo App Server.

Com a memória MCP ativa, o servidor e o Composer publicam a rota de consulta `memory-decision`. O agente pode pesquisar, obter e listar as instruções autorizadas. A busca aceita até 50 itens. A busca híbrida opcional usa um resumo curto da ação e os termos de pesquisa. Cada resultado exige conferir a condição de aplicação. O limite padrão vem do setup ou do painel. O Gateway executa o aprendizado em uma chamada independente com instruções próprias e sem ferramentas, fora do contexto de trabalho. O modo Isolado remove também a rota de consulta. Reabra sessões nativas para carregar as rotas vigentes.

## Consulta e edição pelo painel

Abra **Configurações › Developer Instructions** e selecione o canal. Com o Gateway disponível, selecione também um projeto ou conversa Web, ou uma conversa Telegram cadastrada. Na Web, o projeto ou a conversa selecionada determina quais especialistas locais aparecem ao lado dos globais. A origem distingue pacotes com o mesmo ID. Selecione o especialista com **Sem trabalho** para conferir o atendimento livre ou escolha uma das opções de trabalho do catálogo. A prévia informa o tamanho da composição e uma revisão calculada sobre o texto público. **Ver detalhes** mostra a fonte, a condição de inclusão e o texto de cada etapa. **Visualizar composição** mostra o valor que a montagem produziria para esse contexto, preservando a ordem e as quebras de linha. Os metadados do turno Telegram e os cenários de notificações são simulados. A prévia oculta o token operacional de Tarefas e indica essa substituição. Com o Gateway parado, os contextos disponíveis são compostos a partir da configuração em disco.

**Editar Markdown** abre somente as fontes estáticas do catálogo. **Revisar e salvar** apresenta a comparação e grava após confirmação. Se outra operação mudar a fonte enquanto o editor estiver aberto, recarregue a versão atual antes de salvar. O `instructions.md` ausente pode ser criado a partir do modelo da instância. Mudanças nos três Markdown de `resources/instructions/` alteram as fontes versionadas da base neste checkout e seguem a revisão do repositório antes da publicação. Os blocos gerados em código são apresentados para consulta e mudam junto com a configuração correspondente.

## Delegação e capacidades do canal

As regras comuns incentivam delegação quando houver ganho concreto por
paralelismo, redução de contexto, verificação independente ou responsividade
suportada pelo canal. Tarefas curtas e fortemente dependentes da conversa ficam
com o principal. Cada delegação define contexto e procedência, objetivo, escopo,
autonomia, responsabilidades e entrega verificável; o principal acompanha,
confere e consolida os resultados. Perfis não são obrigatórios e não ampliam
permissões, sandbox, aprovação ou MCPs herdados.

O overlay do Telegram informa a política efetiva e as capacidades certificadas.
Conteúdo de steering conserva procedência por entrada e não atualiza developer
instructions com texto de usuário. Resultados de filhos são dados, sem nova
autorização do owner. A composição não promete sobrevivência depois do turno ou
do processo nem encaminhamento automático da fala de subagente ao canal.

As fontes opcionais de perfis ficam em `shikigami-agents/<id>.toml`; habilitação
e manifesto ficam em `configs/shikigami/`, e a cópia gerenciada proposta é
`<workspace>/.codex/agents/<id>.toml`. A publicação exige certificado de descoberta
e snapshot seguro. No runtime validado, perfis são relidos durante a mesma
thread; portanto G4 reprova snapshot de abertura e o materializador recusa
habilitados sem uma modalidade segura comprovada. Instância sem perfis continua
válida. `.agents/agents` não é um destino adotado.

Consulte o [contrato do Gateway](../onmyoji-daemon/docs/Telegram.md), a
[validação de capacidades](../onmyoji-daemon/docs/validation/delegacao-app-server.md)
e o [inventário de implementação](../onmyoji-daemon/docs/implementation/delegacao-gateway-subagentes.md).
