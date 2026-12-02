<?php

declare(strict_types=1);

final class CloudflareWebException extends RuntimeException
{
    public function __construct(public readonly string $reason, string $message, public readonly ?string $confirmationTicket = null)
    {
        parent::__construct($message);
    }
}

function isCloudflareAccountConfirmationTicket(mixed $ticket): bool
{
    return is_string($ticket) && preg_match('/\A[0-9]{1,12}\.[a-f0-9]{64}\z/', $ticket) === 1;
}

function isCloudflareKeePassTicket(mixed $ticket): bool
{
    return is_string($ticket) && preg_match('/\A[0-9]{1,12}(?:\.[a-f0-9]{64}){2}\z/', $ticket) === 1;
}

/** Seleciona o Python configurado na instância ou o Python-base disponível para diagnóstico. */
function cloudflarePython(string $root, array $instance): string
{
    $windows = PHP_OS_FAMILY === 'Windows';
    $absolutePath = static fn (string $path): bool => $windows
        ? preg_match('~\A[A-Za-z]:[/\\\\]~', $path) === 1
        : str_starts_with($path, '/');
    $global = $instance['pythonMode'] === 'global';
    $runtime = $global ? $instance['pythonExecutable'] : $root . ($windows ? '/venv/Scripts/python.exe' : '/venv/bin/python');
    $candidates = $global ? [$runtime] : [$runtime, $instance['pythonBase']];
    if (!$global) {
        foreach (explode(PATH_SEPARATOR, (string) getenv('PATH', true)) as $directory) {
            if (!$absolutePath($directory)) {
                continue;
            }
            foreach ($windows ? ['python.exe'] : ['python3', 'python'] as $name) {
                $candidates[] = $directory . DIRECTORY_SEPARATOR . $name;
            }
        }
    }
    foreach ($candidates as $candidate) {
        if (str_starts_with($candidate, '~/') || ($windows && str_starts_with($candidate, '~\\'))) {
            $home = getenv($windows ? 'USERPROFILE' : 'HOME', true);
            $candidate = is_string($home) ? $home . substr($candidate, 1) : '';
        }
        if ($absolutePath($candidate) && is_file($candidate) && ($windows || is_executable($candidate))) {
            return $candidate;
        }
    }
    throw new RuntimeException('Python da instância indisponível. Verifique Python e bibliotecas no setup.');
}

/** O módulo Python é o único executor das operações da página Cloudflare. */
function cloudflareCall(string $root, array $instance, string $action, array $input = []): array
{
    $source = resolveOnmyojiPath($root, 'onmyoji-daemon/src');
    $directory = resolveOnmyojiPath($root, 'tmp/web-ui');
    $unavailable = 'Não foi possível executar a operação Cloudflare. Verifique o runtime Python da instância.';
    if ($source === null || $directory === null || !function_exists('proc_open')) {
        throw new RuntimeException($unavailable);
    }
    $python = cloudflarePython($root, $instance);
    $payload = json_encode((object) $input, JSON_UNESCAPED_UNICODE | JSON_INVALID_UTF8_SUBSTITUTE);
    if ($payload === false || strlen($payload) > 8192) {
        throw new RuntimeException('Dados Cloudflare inválidos.');
    }

    // O caminho de importação vem do checkout, e os valores do formulário seguem apenas por stdin.
    $loader = 'import runpy, sys; sys.path.insert(0, sys.argv.pop(1)); runpy.run_module("onmyoji_daemon.cloudflare_tunnel.web", run_name="__main__")';
    $arguments = [$python, '-B', '-I', '-X', 'utf8', '-c', $loader, $source, '--home', $root, $action];
    $timeout = match ($action) {
        'status', 'operation_status' => 12,
        'install_binary' => 240,
        'diagnose', 'inspect_binary', 'configure' => 50,
        default => 65,
    };
    $file = $directory . DIRECTORY_SEPARATOR . 'cloudflare-' . bin2hex(random_bytes(16));
    $output = @fopen($file, 'x+b');
    if ($output === false) {
        throw new RuntimeException($unavailable);
    }
    if (PHP_OS_FAMILY !== 'Windows') {
        @chmod($file, 0600);
    }

    $process = null;
    try {
        $discard = PHP_OS_FAMILY === 'Windows' ? 'NUL' : '/dev/null';
        $environment = getenv(null, true);
        unset($environment['ONMYOJI_WEBUI_PROXY_TOKEN'], $environment['ONMYOJI_WEBUI_READY_TOKEN'],
            $environment['ONMYOJI_SETUP_PASSWORD'], $environment['ONMYOJI_SETUP_HEALTH_TOKEN']);
        set_time_limit($timeout + 5);
        $process = @proc_open($arguments, [['pipe', 'r'], $output, ['file', $discard, 'wb']], $pipes,
            $root, $environment, ['bypass_shell' => true]);
        if (!is_resource($process)) {
            throw new RuntimeException($unavailable);
        }
        $written = @fwrite($pipes[0], $payload);
        fclose($pipes[0]);
        if ($written !== strlen($payload)) {
            throw new RuntimeException($unavailable);
        }
        $deadline = hrtime(true) + $timeout * 1_000_000_000;
        while (($processStatus = proc_get_status($process))['running']) {
            clearstatcache(true, $file);
            if (hrtime(true) >= $deadline || filesize($file) > 262144) {
                throw new RuntimeException('A operação Cloudflare excedeu o limite. Consulte o diagnóstico antes de repetir.');
            }
            usleep(25000);
        }
        rewind($output);
        $raw = stream_get_contents($output, 262145);
        $response = is_string($raw) && strlen($raw) <= 262144 ? json_decode($raw, true, 16) : null;
        if (($response['ok'] ?? null) === false) {
            $error = $response['error']['message'] ?? null;
            if (is_string($error) && !empty($input['api_token'])) {
                $error = str_replace($input['api_token'], '[redigido]', $error);
            }
            if (is_string($error) && $error !== '' && strlen($error) <= 1000 && !preg_match('/[\x00-\x1f\x7f]/', $error)) {
                $code = $response['error']['code'] ?? '';
                $reason = is_string($code) && preg_match('/\A[a-z0-9_]{1,80}\z/', $code) ? $code : 'operation_failed';
                $ticket = $response['error']['details']['confirmation_ticket'] ?? null;
                $confirmation = $action === 'save_account' && $reason === 'confirmation_required' && isCloudflareAccountConfirmationTicket($ticket)
                    ? $ticket : null;
                throw new CloudflareWebException($reason, $error, $confirmation);
            }
        }
        if (($response['ok'] ?? null) !== true || !is_array($response['data'] ?? null) || $processStatus['exitcode'] !== 0) {
            throw new RuntimeException($unavailable);
        }
        return $response['data'];
    } finally {
        if (is_resource($process)) {
            if (proc_get_status($process)['running']) {
                @proc_terminate($process, 9);
            }
            proc_close($process);
        }
        fclose($output);
        @unlink($file);
    }
}

/** Encaminha somente os campos de uma ação autorizada para sua superfície. */
function submitCloudflare(string $root, string $section, string $action, array $form, ?array &$results): array
{
    $binary = ['inspect_binary', 'use_binary', 'install_binary', 'rollback_binary', 'diagnose_executable'];
    $catalog = ['validate_account_keepass', 'save_account', 'test_account_credentials', 'test_saved_account', 'delete_account',
        'save_zone', 'test_zone_credentials', 'save_hostname', 'save_origin', 'save_tunnel', 'diagnose_access', 'diagnose_route', 'list_tunnels', 'import_gateway',
        'preview_route', 'apply_route', 'rollback_route', 'start_connector', 'stop_connector', 'restart_connector'];
    $integrated = ['configure', 'miniapps_bind', 'diagnose', 'inspect_publication', 'adopt_publication', 'provision',
        'rollback_publication'];
    $allowed = $section === 'cloudflare' ? [...$binary, ...$catalog] : $integrated;
    if ($action !== 'operation_status' && !in_array($action, $allowed, true)) {
        throw new RuntimeException('Operação indisponível nesta seção.');
    }
    $credentialReference = ['alias', 'credential_profile', 'credential_path_mode', 'credential_entry_path'];
    $accountCredentials = ['account_id', 'credential_mode', 'keepass_ticket', 'api_token'];
    $savedAccountReference = ['credential_profile', 'credential_entry_path'];
    $zoneAction = in_array($action, ['save_zone', 'test_zone_credentials'], true);
    $fields = match ($action) {
        'configure' => ['revision', 'account_id', 'zone_id', 'hostname', 'credential_profile', 'credential_entry_path'],
        'miniapps_bind' => ['revision', 'zone_alias', 'hostname'],
        'inspect_binary', 'use_binary' => ['path', 'version'],
        'adopt_publication', 'provision', 'rollback_publication', 'apply_route', 'rollback_route' => ['preview_id'],
        'operation_status' => ['operation_id'],
        'validate_account_keepass' => ['revision', ...$credentialReference],
        'save_account', 'test_account_credentials' => ['revision', ...$credentialReference, ...$accountCredentials],
        'test_saved_account' => ['revision', 'alias', ...$savedAccountReference],
        'delete_account' => ['revision', 'alias'],
        'save_zone', 'test_zone_credentials' => ['revision', 'account', 'zone_id', 'domain', ...$credentialReference],
        'save_hostname' => ['revision', 'hostname', 'zone'],
        'save_origin' => ['revision', 'alias', 'url'],
        'save_tunnel' => ['revision', 'alias', 'account', 'name', 'tunnel_id'],
        'diagnose_access' => ['account', 'zone'],
        'diagnose_route' => ['hostname'],
        'list_tunnels' => ['account'],
        'preview_route' => ['hostname', 'tunnel', 'origin', 'route_action'],
        'start_connector', 'stop_connector', 'restart_connector' => ['tunnel'],
        'diagnose', 'diagnose_executable', 'inspect_publication', 'install_binary', 'rollback_binary', 'import_gateway' => [],
        default => throw new RuntimeException('Operação Cloudflare inválida.'),
    };
    $input = [];
    foreach ($fields as $name) {
        if ($zoneAction && $name !== 'revision') {
            if (!array_key_exists($name, $form) || ($name === 'credential_entry_path' && ($form['credential_path_mode'] ?? null) === 'standard')) {
                continue;
            }
        }
        if ($action === 'test_saved_account' && in_array($name, $savedAccountReference, true) && !array_key_exists($name, $form)) {
            continue;
        }
        $value = $form[$name] ?? '';
        if (!is_string($value) || strlen($value) > 4096 || preg_match('/[\x00-\x1f\x7f]/', $value)) {
            throw new RuntimeException('Dados Cloudflare inválidos.');
        }
        if ($name === 'api_token' && $value !== '' && !in_array($form['credential_mode'] ?? null, ['provided', 'replace'], true)) {
            throw new RuntimeException('Selecione a opção de informar um API Token para enviar a credencial.');
        }
        if ($name === 'account_id' && in_array($action, ['save_account', 'test_account_credentials'], true)) {
            if ($value !== '' && ($form['credential_mode'] ?? null) === 'existing') {
                throw new RuntimeException('O Account ID será obtido do KeePass.');
            }
            if ($value === '') {
                continue;
            }
        }
        if ($name === 'revision' && in_array($action, $catalog, true)) {
            if (!preg_match('/\A[0-9]{1,14}\z/', $value)) {
                throw new RuntimeException('Atualize a aba antes de salvar a configuração.');
            }
            $input[$name] = (int) $value;
        } elseif ($value !== '' || !in_array($name, ['version', 'credential_mode', 'credential_path_mode', 'keepass_ticket', 'api_token'], true)) {
            $input[$name] = trim($value);
        }
    }
    if (!in_array($action, ['inspect_binary', 'diagnose', 'diagnose_executable', 'diagnose_access', 'diagnose_route', 'list_tunnels',
        'preview_route', 'operation_status', 'validate_account_keepass', 'test_account_credentials', 'test_saved_account', 'test_zone_credentials'], true)) {
        if (($form['confirm'] ?? null) !== '1') {
            throw new RuntimeException('Confirme a operação Cloudflare antes de continuar.');
        }
        $input['confirm'] = true;
    }
    if ($action === 'miniapps_bind' && ($form['register_hostname'] ?? null) === '1') {
        $input['register_hostname'] = true;
    }
    if ($action === 'delete_account') {
        $deleteKeePass = $form['delete_keepass'] ?? '0';
        if (!in_array($deleteKeePass, ['0', '1'], true)) {
            throw new RuntimeException('Opção de exclusão do KeePass inválida.');
        }
        $input['delete_keepass'] = $deleteKeePass === '1';
    }

    $results ??= [];
    if (in_array($action, ['validate_account_keepass', 'test_account_credentials'], true)
        || ($action === 'save_account' && isset($input['credential_mode']))) {
        if ($action !== 'validate_account_keepass' && !isCloudflareKeePassTicket($input['keepass_ticket'] ?? null)) {
            throw new CloudflareWebException('keepass_validation_required', 'Valide a entrada KeePass antes de continuar.');
        }
        $results['_account_confirmation_key'] ??= bin2hex(random_bytes(32));
        $input['confirmation_key'] = $results['_account_confirmation_key'];
    }
    if ($action === 'save_account' && isset($input['credential_mode'])) {
        $ticket = $form['confirmation_ticket'] ?? '';
        if ($ticket !== '' && !isCloudflareAccountConfirmationTicket($ticket)) {
            throw new CloudflareWebException('confirmation_invalid', 'A confirmação é inválida. Clique em Salvar conta para testar novamente.');
        }
        if ($ticket !== '') {
            $input['confirmation_ticket'] = $ticket;
        }
    }
    $resultKey = $action;
    $backendAction = $action;
    if ($action === 'operation_status') {
        $resultKey = $results['_operations'][$input['operation_id']] ?? null;
        if ($resultKey === null) {
            throw new RuntimeException('Operação Cloudflare indisponível nesta sessão.');
        }
        if (in_array($resultKey, $catalog, true)) {
            $backendAction = 'management_operation_status';
        }
    }
    $response = cloudflareCall($root, readInstance($root), $backendAction, $input);
    if ($action === 'validate_account_keepass') {
        $ticket = $response['keepass_ticket'] ?? null;
        $alias = $response['alias'] ?? null;
        $entryPath = $response['credential_entry_path'] ?? null;
        $hasValues = $response['has_values'] ?? null;
        $canReuse = $response['can_reuse'] ?? null;
        if (!isCloudflareKeePassTicket($ticket) || !is_string($alias)
            || !preg_match('/\A[a-z0-9]+(?:-[a-z0-9]+)*\z/', $alias) || strlen($alias) > 64
            || !is_string($entryPath) || $entryPath === '' || strlen($entryPath) > 2048
            || !is_bool($hasValues) || !is_bool($canReuse) || ($canReuse && !$hasValues)) {
            throw new RuntimeException('O KeePass não confirmou a validação da entrada.');
        }
        return ['action' => $action, 'kind' => 'success', 'text' => 'Entrada KeePass validada.',
            'accountKeepass' => ['ticket' => $ticket, 'alias' => $alias, 'entryPath' => $entryPath,
                'hasValues' => $hasValues, 'canReuse' => $canReuse]];
    }
    if (in_array($action, ['test_account_credentials', 'test_saved_account'], true)) {
        if (($response['authenticated'] ?? false) !== true) {
            throw new RuntimeException('A Cloudflare não confirmou o acesso a esta conta.');
        }
        return ['action' => $action, 'kind' => 'success', 'text' => 'A Cloudflare confirmou o acesso a esta conta.'];
    }
    if ($action === 'test_zone_credentials') {
        if (($response['authenticated'] ?? false) !== true || ($response['dns_read'] ?? false) !== true) {
            throw new RuntimeException('A Cloudflare não confirmou o acesso à zona e a leitura de DNS.');
        }
        return ['action' => $action, 'kind' => 'success', 'text' => 'A Cloudflare confirmou a zona na conta e a leitura dos registros DNS.'];
    }
    if ($action === 'save_account') {
        if (($response['saved'] ?? false) !== true) {
            throw new RuntimeException('O catálogo Cloudflare não confirmou que a conta foi salva.');
        }
        if (($response['verified'] ?? null) === false) {
            return ['action' => $action, 'kind' => 'warning', 'text' => 'Conta Cloudflare salva sem acesso validado.'];
        }
        return ['action' => $action, ...cloudflareCompletion($action, [])];
    }
    if ($action === 'delete_account') {
        if (($response['deleted'] ?? false) !== true) {
            throw new RuntimeException('O catálogo Cloudflare não confirmou a exclusão da conta.');
        }
        $entryRemoved = ($response['keepass_deleted'] ?? false) === true;
        $text = $entryRemoved ? 'Conta Cloudflare e entrada KeePass excluídas.' : 'Conta Cloudflare excluída.';
        if (isset($response['keepass_error'])) {
            $reason = $response['keepass_error']['message'] ?? null;
            $detail = is_string($reason) && strlen($reason) <= 800 && !preg_match('/[\x00-\x1f\x7f]/', $reason) ? ' ' . $reason : '';
            return ['action' => $action, 'kind' => 'warning',
                'text' => $text . ($entryRemoved ? '' : ' Verifique o resultado da remoção no KeePass.') . $detail];
        }
        return ['action' => $action, 'kind' => 'success', 'text' => $text];
    }
    if ($action === 'apply_route') {
        $response['requested_preview_id'] = $input['preview_id'];
    } elseif ($action === 'operation_status' && isset($results[$resultKey]['requested_preview_id'])) {
        $response['requested_preview_id'] = $results[$resultKey]['requested_preview_id'];
    }
    $identifier = $response['operation_id'] ?? null;
    if (is_string($identifier)) {
        $results['_operations'] ??= [];
        $results['_operations'][$identifier] = $resultKey;
        $results['_operations'] = array_slice($results['_operations'], -100, null, true);
    }
    if ($action !== 'operation_status' || ($results[$resultKey]['operation_id'] ?? null) === $identifier) {
        $results[$resultKey] = $response;
    }
    if ($action === 'operation_status') {
        $state = $response['state'] ?? '';
        $message = match ($state) {
            'queued', 'running' => ['kind' => 'pending', 'text' => $response['progress'] ?? 'Operação em andamento.'],
            'failed', 'interrupted', 'cancelled' => ['kind' => 'error', 'text' => $response['error'] ?? 'Operação interrompida.'],
            default => cloudflareCompletion($resultKey, $response['result'] ?? []),
        };
        return ['action' => $resultKey, ...$message];
    }
    if (in_array($action, ['configure', 'miniapps_bind', 'provision', 'adopt_publication', 'rollback_publication'], true)) {
        unset($results['inspect_publication'], $results['diagnose']);
    }
    if (in_array($action, ['apply_route', 'rollback_route'], true)) {
        unset($results['preview_route']);
    }
    $message = $identifier === null
        ? cloudflareCompletion($resultKey, $response)
        : ['kind' => 'pending', 'text' => $response['progress'] ?? 'Operação em andamento.'];
    return ['action' => $resultKey, ...$message];
}

/** Descreve a conclusão da ação com o tipo de notificação correspondente ao resultado. */
function cloudflareCompletion(string $action, array $result): array
{
    if ($action === 'import_gateway' && ($result['imported'] ?? true) === false) {
        return ['kind' => 'info', 'text' => 'A publicação atual já está cadastrada no catálogo Cloudflare.'];
    }
    $version = $result['version'] ?? '';
    $binary = is_string($version) && $version !== '' ? 'cloudflared ' . $version : 'cloudflared';
    $text = match ($action) {
        'configure', 'miniapps_bind' => 'Configuração da publicação salva.',
        'inspect_binary' => 'Verificação do executável concluída.',
        'diagnose_executable' => '',
        'diagnose' => 'Diagnóstico concluído.',
        'install_binary' => $binary . ' instalado e selecionado.',
        'use_binary' => $binary . ' selecionado.',
        'inspect_publication' => 'Consulta da publicação concluída.',
        'import_gateway' => 'Publicação atual importada para o catálogo Cloudflare.',
        'save_account' => 'Conta Cloudflare salva.',
        'save_zone', 'save_hostname', 'save_origin', 'save_tunnel' => 'Configuração salva.',
        default => 'Operação concluída.',
    };
    return ['kind' => 'success', 'text' => $text];
}
