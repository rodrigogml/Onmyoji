<?php

declare(strict_types=1);

require_once __DIR__ . '/python-operation.php';

/** Consulta a página pedida e carrega ocorrências somente para o item selecionado. */
function readSchedules(string $root, array $instance, array $query): array
{
    $page = filter_var($query['schedules_page'] ?? 1, FILTER_VALIDATE_INT, ['options' => ['min_range' => 1, 'max_range' => 100000]]) ?: 1;
    $id = $query['schedule'] ?? null;
    if (!is_string($id) || preg_match('/\A[A-Za-z0-9][A-Za-z0-9._-]{0,127}\z/', $id) !== 1) {
        $id = null;
    }
    $context = ['page' => $page, 'id' => $id];
    try {
        return $context + webPythonOperation($root, $instance, 'onmyoji_daemon.task_scheduler.web', 'de agendamentos', 'inspect',
            14, ['page' => $page, 'id' => $id]);
    } catch (RuntimeException) {
        return $context + ['error' => 'Não foi possível consultar os agendamentos.'];
    }
}

/** As operações deste painel sempre se dirigem ao serviço interno do agendador. */
function schedulerRpc(string $root, string $method, float $timeout = 0.6, array $params = []): array
{
    $path = resolveOnmyojiPath($root, 'state/daemon/runtime/endpoint.json');
    if ($path === null) {
        throw new RuntimeException('O daemon está indisponível.');
    }
    if (!str_contains($method, '.')) {
        $params = ['service' => 'task-scheduler'];
    }
    $reply = webDaemonRpc($path, $method, $params, $timeout);
    if (!$reply['ok'] || !is_array($reply['result'] ?? null)) {
        if ($method === 'task.check-now') {
            $message = match ($reply['error_code'] ?? null) {
                'service_unavailable' => 'O agendador está parado. Inicie-o na aba Agendador para checar agora.',
                'not_found', 'email_check_inactive' => 'A checagem automática deste agendamento já não está ativa.',
                default => 'O agendador não confirmou a solicitação de checagem. Consulte o histórico antes de repetir.',
            };
            throw new RuntimeException($message);
        }
        throw new RuntimeException('O daemon não confirmou a operação do agendador.');
    }
    return $reply['result'];
}

/** Solicita uma checagem de e-mail pelo mesmo agendador a partir das duas telas. */
function submitEmailCheckNow(string $root, ?string $id = null): string
{
    if ($id !== null && preg_match('/\A[A-Za-z0-9][A-Za-z0-9._-]{0,127}\z/', $id) !== 1) {
        throw new RuntimeException('Agendamento inválido.', 400);
    }
    $result = schedulerRpc($root, 'task.check-now', timeout: 6, params: $id === null ? [] : ['id' => $id]);
    $queued = (int) ($result['queued'] ?? 0);
    $existing = (int) ($result['existing'] ?? 0);
    $blocked = (int) ($result['blocked'] ?? 0);
    if ($queued + $existing === 0) {
        throw new RuntimeException($blocked > 0 ? 'Há uma execução incerta. Consulte o histórico da checagem.'
            : 'Nenhuma checagem automática de e-mail está ativa.');
    }
    $messages = [];
    if ($queued > 0) {
        $messages[] = $queued === 1 ? 'Checagem solicitada ao agendador.' : "$queued checagens solicitadas ao agendador.";
    }
    if ($existing > 0) {
        $messages[] = $existing === 1 ? 'Uma checagem já está na fila ou em andamento.' : "$existing checagens já estão na fila ou em andamento.";
    }
    if ($blocked > 0) {
        $messages[] = 'Algumas checagens aguardam a resolução de uma execução incerta. Consulte o histórico.';
    }
    return implode(' ', $messages);
}

function readSchedulerService(string $root): array
{
    try {
        $status = schedulerRpc($root, 'status');
    } catch (RuntimeException) {
        return ['state' => 'unavailable', 'diagnostic' => 'O painel não conseguiu consultar o agendador no daemon. Confira o estado do daemon.'];
    }

    $result = ['state' => $status['state'], 'enabled' => ($status['enabled'] ?? null) === true, 'diagnostic' => null];
    if ($result['state'] === 'stopped') {
        $result['diagnostic'] = $result['enabled']
            ? 'O serviço está parado e vai iniciar na próxima inicialização do daemon. Use Iniciar para retomar agora.'
            : 'A inicialização automática está desativada. Ative-a para iniciar o agendador junto com o daemon.';
    } elseif ($result['state'] === 'failed') {
        $error = strtolower((string) ($status['last_error'] ?? ''));
        $result['diagnostic'] = match (true) {
            str_contains($error, 'no module named') => 'Faltam dependências no Python do daemon. Confira Configurações → Geral → Python e bibliotecas.',
            str_contains($error, 'workspace'), str_contains($error, 'project_directory'), str_contains($error, 'onmyoji-system.toml') =>
                'Verifique se o workspace do daemon existe e fica fora da pasta da instância.',
            str_contains($error, 'did not become ready'), str_contains($error, 'timed out') =>
                'O processo demorou a responder ao daemon. Consulte o log do agendador antes de tentar novamente.',
            str_contains($error, 'sqlite'), str_contains($error, 'permission'), str_contains($error, 'acesso negado') =>
                'O agendador teve uma falha de acesso. Confira permissões e o histórico local no log do serviço.',
            str_contains($error, 'inválido'), str_contains($error, 'tomldecodeerror') => 'Confira a configuração do agendador na instância.',
            default => 'A inicialização falhou. Consulte o log do agendador no daemon para ver o erro registrado.',
        };
    } elseif ($result['state'] === 'running') {
        try {
            $worker = schedulerRpc($root, 'task.status');
            $result['active'] = $worker['active'] ?? null;
            $result['capacity'] = $worker['max_parallel_actions'] ?? null;
            if (!empty($worker['last_error'])) {
                $result['diagnostic'] = 'O agendador registrou uma falha de manutenção. Consulte o histórico e o log do serviço.';
            }
        } catch (RuntimeException) {
            $result['diagnostic'] = 'O daemon registrou o serviço em execução, mas a consulta interna do agendador falhou.';
        }
    }
    try {
        $gateway = schedulerRpc($root, 'notification.status');
        $result['ingress_enabled'] = $gateway['email_monitor_enabled'] ?? $gateway['enabled'] ?? null;
    } catch (RuntimeException) {
        $result['ingress_enabled'] = null;
    }
    return $result;
}

function submitSchedulerControl(string $root, string $action): string
{
    if (in_array($action, ['enable_email_events', 'disable_email_events'], true)) {
        $enabled = $action === 'enable_email_events';
        $status = schedulerRpc($root, 'notification.configure', timeout: 5, params: ['email_monitor_enabled' => $enabled]);
        if (($status['email_monitor_enabled'] ?? null) !== $enabled) {
            throw new RuntimeException('O Gateway não confirmou o estado do ingresso de e-mail.');
        }
        return $enabled ? 'Ingresso de eventos de e-mail habilitado.' : 'Ingresso de eventos de e-mail desabilitado.';
    }
    $messages = ['start' => 'Agendador iniciado.', 'restart' => 'Agendador reiniciado.', 'stop' => 'Agendador parado.',
        'enable' => 'Inicialização automática ativada.', 'disable' => 'Inicialização automática desativada e agendador parado.'];
    if (!isset($messages[$action])) {
        throw new RuntimeException('Operação do agendador inválida.');
    }
    $status = schedulerRpc($root, $action, timeout: 30);
    $confirmed = match ($action) {
        'enable' => ($status['enabled'] ?? null) === true,
        'disable' => ($status['enabled'] ?? null) === false && ($status['state'] ?? null) === 'stopped',
        'stop' => ($status['state'] ?? null) === 'stopped',
        default => ($status['state'] ?? null) === 'running',
    };
    if (!$confirmed) {
        throw new RuntimeException('O daemon não confirmou a operação. Consulte o diagnóstico do agendador.');
    }
    return $messages[$action];
}
