# Controle do daemon

O ciclo de vida do supervisor pertence a `management.daemon_action`. Setup, assistentes e CLI usam esse contrato para iniciar, parar e reiniciar a mesma instância, respeitando seu modo de execução:

| Registro da instância | Controle utilizado |
| --- | --- |
| Serviço registrado em `configs/daemon/service.json` | systemd no escopo registrado ou Serviço do Windows |
| Sem serviço registrado | Processo local em segundo plano |

A existência de um serviço impede a inicialização e a finalização pelo motor de processo local, inclusive a finalização forçada. Uma falha no serviço não cria um processo alternativo. No Linux, o controle de um serviço de sistema usa sudo somente com autorização; um serviço de usuário mantém `systemctl --user`. O runtime Python e a conta operacional configurados continuam sendo usados nas consultas do setup.

## Uso

No setup, use **Daemon > Processo/Serviço do Daemon**. Os roteiros que oferecem reinício após salvar configurações usam o mesmo controle, assim como a retomada após uma atualização. O submenu de serviço mantém as ações específicas de instalação, conta e limites de recursos.

Para scripts, o CLI oferece as ações abaixo com `--onmyoji-root <instância>`. As ações de controle aceitam `--use-sudo` quando necessário:

```text
python -B -m onmyoji_daemon.cli --onmyoji-root <instância> daemon-status
python -B -m onmyoji_daemon.cli --onmyoji-root <instância> daemon-start
python -B -m onmyoji_daemon.cli --onmyoji-root <instância> daemon-restart
python -B -m onmyoji_daemon.cli --onmyoji-root <instância> daemon-restart --background
python -B -m onmyoji_daemon.cli --onmyoji-root <instância> daemon-stop
```

`daemon-status` retorna JSON com modo, atividade, disponibilidade RPC e registro do processo. Atividade do gerenciador e disponibilidade do supervisor são condições distintas: um serviço pode estar iniciando sem que seu RPC já responda. Os comandos legados `service-*` também verificam o resultado efetivo; `process-*` permanecem restritos à execução local.

## Reinício solicitado pelo próprio daemon

Use `daemon-restart --background` de uma tarefa ou sessão que o daemon executa. O comando chama o RPC autenticado `daemon.restart` e retorna após o aceite. `daemon-restart` e `service-restart` também usam esse caminho quando o chamador herda a identidade do supervisor. Acompanhe com `daemon-status` até o serviço responder com um novo `process.instance` e a versão esperada em `process.setup_version`.

No Windows e no modo de processo local, o supervisor abre um executor independente antes da parada. O executor confirma a saída da execução anterior, inicia o daemon e registra o resultado em `state/daemon/runtime/logs/supervisor-restart.log`. O serviço Windows exige que sua conta já possa parar e iniciar o próprio serviço. No Linux com systemd, o gerenciador recebe o reinício sem esperar pela saída do chamador. Consulte o journal da unidade para diagnosticar falhas nesse modo.

Se o setup incorporar uma atualização a partir de um processo supervisionado, ele entrega ao executor também a verificação e migração do layout antes da nova partida. Para serviços systemd, inicie a atualização pelo painel ou por um terminal independente, de modo que o processo de migração permaneça disponível durante a parada. Caso a versão em execução ainda não ofereça a entrega independente, o setup informa a limitação e mantém o daemon em execução.

## Confirmação da operação

O aceite de `systemctl` ou do Serviço do Windows não encerra a verificação. A inicialização precisa confirmar que o RPC autenticado e `process.json` identificam a mesma raiz, PID e execução. A execução deve ter carregado a versão atual do setup e a revisão salva do manifesto do daemon; no modo serviço, o PID também deve coincidir com o informado pelo gerenciador.

Cada inicialização gera um UUID, publicado no lock, em `process.json` e no RPC `ping`, sem expor o token de autenticação. O reinício exige um UUID novo e a saída dos processos anteriores. A comparação do UUID permite distinguir inicializações mesmo quando o sistema reutiliza um PID. A parada verifica a saída dos processos, a ausência de RPC e, para serviços, o estado do gerenciador. No Windows, o reinício aguarda `STOPPED` antes de solicitar a nova partida.

> [!IMPORTANT]
> Uma resposta do daemon antigo, uma versão desatualizada ou um RPC cujo PID difere do serviço produz erro. O controle não finaliza automaticamente um processo fora do serviço para ocultar o conflito. Consulte o status e os logs da instância, identifique e encerre o processo conflitante pelo sistema operacional antes de iniciar novamente o serviço.

Essa confirmação cobre o supervisor. A prontidão de módulos, como o Telegram, continua sendo verificada separadamente pelos respectivos roteiros. Reiniciar um módulo interno, como `restart gateway`, não reinicia o supervisor.

## Controle pela Web UI

A página **Daemon** usa os componentes compartilhados do portal e apresenta estado do supervisor, modo serviço/processo, tempo ativo, versões instalada e carregada, configuração pendente, vínculo com o gestor e serviços internos habilitados ou desabilitados. PID e início da execução ficam em detalhes expansíveis. O estado é atualizado com a página visível; o painel não confunde um serviço ativo com um supervisor cuja identidade foi confirmada.

**Iniciar**, **Parar** e **Reiniciar** exigem sessão administrativa, CSRF e confirmação em diálogo. O servidor revalida o estado antes de enfileirar a operação. O worker independente chama `management.daemon_action`, sem elevar privilégios nem trocar um serviço por processo local. A conta do painel precisa ter as permissões já configuradas para controlar o serviço. Falhas de permissão orientam o uso do setup; a Web não altera ACLs ou a conta do serviço.

O worker registra o resultado em `tmp/web-ui/update/daemon-job.json` e usa o mesmo lock das atualizações do sistema. Uma operação pendente impede controles duplicados e a atualização concorrente. Uma recuperação de atualização pendente bloqueia os controles até ser concluída na tela de atualização. A última operação continua visível ao navegar ou recarregar a página. Uma operação que exceda quatro minutos é apresentada como falha de confirmação; o lock continua protegendo o trabalho que ainda estiver ativo.

O acesso remoto pode cair durante o reinício. O navegador consulta novamente o resultado quando a conexão volta, sem reenviar o comando automaticamente. Parar o daemon também pode parar o túnel usado para acessar o painel; nesse caso, a retomada exige o endereço local do painel ou o setup. O worker confirma o resultado pelo contrato de ciclo de vida, independentemente da conexão com o navegador. Logs detalhados, diagnósticos de prontidão e reinício individual de módulos não fazem parte desta página.
