<?php

declare(strict_types=1);

require_once __DIR__ . '/python-operation.php';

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

/** O módulo Python é o único executor das operações da página Cloudflare. */
function cloudflareCall(string $root, array $instance, string $action, array $input = []): array
{
    $timeout = match ($action) {
        'status', 'operation_status' => 12,
        'install_binary', 'update_binary' => 240,
        'inspect_binary' => 50,
        'register_tunnel' => 90,
        default => 65,
    };
    try {
        return webPythonOperation($root, $instance, 'onmyoji_daemon.cloudflare_tunnel.web', 'Cloudflare', $action, $timeout, $input, ['api_token']);
    } catch (WebPythonOperationException $error) {
        $ticket = $error->details['confirmation_ticket'] ?? null;
        $confirmation = $action === 'save_account' && $error->reason === 'confirmation_required' && isCloudflareAccountConfirmationTicket($ticket)
            ? $ticket : null;
        throw new CloudflareWebException($error->reason, $error->getMessage(), $confirmation);
    }
}

/** Encaminha somente os campos de uma ação autorizada para sua superfície. */
function submitCloudflare(string $root, string $tab, string $action, array $form, ?array &$results): array
{
    $binary = ['inspect_binary', 'use_binary', 'install_binary', 'update_binary', 'uninstall_binary', 'rollback_binary', 'diagnose_executable'];
    $accounts = ['validate_account_keepass', 'save_account', 'test_account_credentials', 'test_saved_account', 'delete_account',
        'save_zone', 'test_zone_credentials', 'delete_zone', 'diagnose_access'];
    $remoteDeleteActions = ['prepare_remote_tunnel_delete', 'cleanup_remote_tunnel_connections', 'delete_remote_tunnel'];
    $remoteTunnelActions = ['inspect_remote_tunnel', ...$remoteDeleteActions];
    $queries = ['list_tunnels', 'list_dns_records', ...$remoteTunnelActions];
    $tunnels = ['save_tunnel', 'register_tunnel', 'update_tunnel', 'set_tunnel_active', 'delete_registered_tunnel',
        'test_registered_tunnel', 'repair_registered_tunnel', 'start_connector', 'stop_connector', 'restart_connector'];
    $allowed = match ($tab) {
        'executavel' => $binary,
        'contas' => $accounts,
        'tuneis' => $tunnels,
        'consultas' => $queries,
        'mcp' => ['save_mcp_scope'],
        default => [],
    };
    $managementActions = [...$accounts, ...$tunnels, ...$queries];
    if ($allowed === [] || ($action !== 'operation_status' && !in_array($action, $allowed, true))) {
        throw new RuntimeException('Operação indisponível nesta seção.');
    }
    if ($action === 'save_mcp_scope') {
        $revision = $form['revision'] ?? null;
        if (!is_string($revision) || !preg_match('/\A[0-9]{1,14}\z/', $revision)
            || ($form['confirm'] ?? null) !== '1') {
            throw new RuntimeException('Atualize a aba antes de salvar a exposição MCP.');
        }
        $input = ['revision' => (int) $revision, 'confirm' => true];
        foreach (['accounts', 'zones'] as $group) {
            $selection = $form[$group] ?? [];
            if (!is_array($selection) || !array_is_list($selection)) {
                throw new RuntimeException('Seleção de recursos MCP inválida.');
            }
            foreach ($selection as $alias) {
                if (!is_string($alias) || !preg_match('/\A[a-z0-9][a-z0-9_-]{0,63}\z/', $alias)) {
                    throw new RuntimeException('Seleção de recursos MCP inválida.');
                }
            }
            $input[$group] = $selection;
        }
        $response = cloudflareCall($root, readInstance($root), $action, $input);
        if (($response['saved'] ?? false) !== true) {
            throw new RuntimeException('O catálogo não confirmou a configuração do MCP.');
        }
        return ['action' => $action, 'kind' => 'success', 'text' => 'Exposição MCP salva.'];
    }
    $credentialReference = ['alias', 'credential_profile', 'credential_path_mode', 'credential_entry_path'];
    $accountCredentials = ['account_id', 'credential_mode', 'keepass_ticket', 'api_token'];
    $savedAccountReference = ['credential_profile', 'credential_entry_path'];
    $zoneAction = in_array($action, ['save_zone', 'test_zone_credentials'], true);
    $zoneReference = ($form['credential_source'] ?? null) === 'account' ? ['alias'] : $credentialReference;
    $tunnelDefinition = ['revision', 'hostname_label', 'zone', 'destination_type', 'revalidation_interval_minutes',
        ...match ($form['destination_type'] ?? null) {
            'forward' => ['destination_url', 'origin_windows_service'],
            'mini-app' => ['mini_app'],
            default => [],
        }];
    $fields = match ($action) {
        'inspect_binary', 'use_binary' => ['path', 'version'],
        'update_binary' => ['binary_revision'],
        'operation_status' => ['operation_id'],
        'validate_account_keepass' => ['revision', ...$credentialReference],
        'save_account', 'test_account_credentials' => ['revision', ...$credentialReference, ...$accountCredentials],
        'test_saved_account' => ['revision', 'alias', ...$savedAccountReference],
        'delete_account', 'delete_zone' => ['revision', 'alias'],
        'save_zone', 'test_zone_credentials' => ['revision', 'account', 'zone_id', 'domain', 'credential_source', ...$zoneReference],
        'save_tunnel' => ['revision', 'alias', 'account', 'name', 'tunnel_id'],
        'register_tunnel' => [...$tunnelDefinition, ...(isset($form['tunnel_id']) && $form['tunnel_id'] !== '' ? ['tunnel_id'] : [])],
        'update_tunnel' => ['alias', ...$tunnelDefinition],
        'set_tunnel_active' => ['revision', 'alias', 'active'],
        'delete_registered_tunnel', 'test_registered_tunnel' => ['revision', 'alias'],
        'repair_registered_tunnel' => ['revision', 'alias', 'repair_id'],
        'diagnose_access' => ['account', 'zone'],
        'list_tunnels' => ['account'],
        'inspect_remote_tunnel' => ['account', 'tunnel_id'],
        'list_dns_records' => ['zone', 'query', 'record_type', 'page'],
        'prepare_remote_tunnel_delete' => ['account', 'tunnel_id'],
        'cleanup_remote_tunnel_connections' => ['account', 'tunnel_id', 'cleanup_ticket'],
        'delete_remote_tunnel' => ['account', 'tunnel_id', 'delete_ticket'],
        'start_connector', 'stop_connector', 'restart_connector' => ['tunnel'],
        'diagnose_executable', 'install_binary', 'uninstall_binary', 'rollback_binary' => [],
        default => throw new RuntimeException('Operação Cloudflare inválida.'),
    };
    $input = [];
    foreach ($fields as $name) {
        if (in_array($name, ['origin_windows_service', 'revalidation_interval_minutes'], true) && !array_key_exists($name, $form)) {
            continue;
        }
        if ($zoneAction && $name !== 'revision') {
            if (!array_key_exists($name, $form) || ($name === 'credential_entry_path' && ($form['credential_path_mode'] ?? null) === 'standard')) {
                continue;
            }
        }
        if ($action === 'test_saved_account' && in_array($name, $savedAccountReference, true) && !array_key_exists($name, $form)) {
            continue;
        }
        $value = $form[$name] ?? ($name === 'page' ? '1' : '');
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
        if ($name === 'revision' && in_array($action, $managementActions, true)) {
            if (!preg_match('/\A[0-9]{1,14}\z/', $value)) {
                throw new RuntimeException('Atualize a aba antes de salvar a configuração.');
            }
            $input[$name] = (int) $value;
        } elseif ($name === 'revalidation_interval_minutes') {
            if (!preg_match('/\A[0-9]{1,4}(?:[.,][0-9])?\z/', $value)) {
                throw new RuntimeException('Informe de 0,5 a 1440 minutos, com até uma casa decimal.');
            }
            $minutes = (float) str_replace(',', '.', $value);
            if ($minutes < 0.5 || $minutes > 1440) {
                throw new RuntimeException('Informe de 0,5 a 1440 minutos.');
            }
            $input[$name] = $minutes;
        } elseif ($name === 'binary_revision') {
            if (!preg_match('/\A[a-f0-9]{64}\z/', $value)) {
                throw new RuntimeException('Recarregue a aba para confirmar o executável em uso.');
            }
            $input[$name] = $value;
        } elseif ($name === 'page') {
            if (!preg_match('/\A[1-9][0-9]{0,4}\z/', $value) || (int) $value > 10_000) {
                throw new RuntimeException('A página de DNS deve estar entre 1 e 10.000. Refine a busca pelo nome ou tipo de registro.');
            }
            $input[$name] = (int) $value;
        } elseif ($value !== '' || !in_array($name, ['version', 'credential_mode', 'credential_path_mode', 'keepass_ticket', 'api_token'], true)) {
            $input[$name] = trim($value);
        }
    }
    if (!in_array($action, ['inspect_binary', 'diagnose_executable', 'diagnose_access', 'list_tunnels', 'list_dns_records', 'test_registered_tunnel',
        'operation_status', 'inspect_remote_tunnel', 'prepare_remote_tunnel_delete', 'validate_account_keepass', 'test_account_credentials', 'test_saved_account', 'test_zone_credentials'], true)) {
        if (($form['confirm'] ?? null) !== '1') {
            throw new RuntimeException('Confirme a operação Cloudflare antes de continuar.');
        }
        $input['confirm'] = true;
    }
    if ($action === 'delete_account') {
        $deleteKeePass = $form['delete_keepass'] ?? '0';
        if (!in_array($deleteKeePass, ['0', '1'], true)) {
            throw new RuntimeException('Opção de exclusão do KeePass inválida.');
        }
        $input['delete_keepass'] = $deleteKeePass === '1';
    }
    if ($action === 'set_tunnel_active') {
        if (!in_array($input['active'], ['0', '1'], true)) {
            throw new RuntimeException('Informe se o túnel deve ficar ativo ou inativo.');
        }
        $input['active'] = $input['active'] === '1';
    }
    if ($action === 'repair_registered_tunnel' && !preg_match('/\A[a-f0-9]{32}\z/', $input['repair_id'])) {
        throw new RuntimeException('Faça um novo diagnóstico e selecione uma correção disponível.');
    }

    $results ??= [];
    if (in_array($action, $remoteTunnelActions, true)) {
        $inventory = $results['list_tunnels']['result'] ?? [];
        if (($inventory['account'] ?? null) !== $input['account']
            || !in_array($input['tunnel_id'], array_column($inventory['tunnels'] ?? [], 'tunnel_id'), true)) {
            throw new RuntimeException('Consulte novamente os túneis da conta para selecionar o túnel.');
        }
    }
    if (in_array($action, ['cleanup_remote_tunnel_connections', 'delete_remote_tunnel'], true)) {
        $ticketField = $action === 'delete_remote_tunnel' ? 'delete_ticket' : 'cleanup_ticket';
        $verification = $results[$results['_remote_tunnel_delete_step'] ?? 'prepare_remote_tunnel_delete'] ?? [];
        $target = $verification['result'] ?? [];
        if (!preg_match('/\A[a-f0-9]{32}\z/', $input[$ticketField])
            || ($verification['state'] ?? null) !== 'succeeded'
            || ($target['account'] ?? null) !== $input['account']
            || ($target['tunnel_id'] ?? null) !== $input['tunnel_id']
            || ($target[$ticketField] ?? null) !== $input[$ticketField]) {
            throw new RuntimeException('Verifique as conexões do túnel de novo antes de confirmar esta ação.');
        }
    }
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
        if (!in_array($resultKey, $allowed, true)) {
            throw new RuntimeException('Operação Cloudflare indisponível nesta sessão.');
        }
        if (in_array($resultKey, $managementActions, true)) {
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
        $text = ($response['credential_source'] ?? null) === 'account'
            ? 'Zona e leitura de DNS confirmadas com o token da conta.'
            : 'A Cloudflare confirmou a zona na conta e a leitura dos registros DNS.';
        return ['action' => $action, 'kind' => 'success', 'text' => $text];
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
    if ($action === 'delete_zone') {
        if (($response['deleted'] ?? false) !== true) {
            throw new RuntimeException('O catálogo Cloudflare não confirmou a exclusão da zona.');
        }
        return ['action' => $action, 'kind' => 'success', 'text' => 'Zona Cloudflare excluída do catálogo.'];
    }
    if ($action === 'register_tunnel') {
        if (($response['registered'] ?? false) !== true) {
            throw new RuntimeException('O catálogo Cloudflare não confirmou o cadastro do túnel.');
        }
        return ['action' => $action, 'kind' => 'success', 'text' => 'Túnel cadastrado.'];
    }
    if (in_array($resultKey, ['test_registered_tunnel', 'repair_registered_tunnel'], true)) {
        $response['requested_tunnel_alias'] = $input['alias'] ?? ($results[$resultKey]['requested_tunnel_alias'] ?? '');
        if ($action === 'test_registered_tunnel') {
            unset($results['repair_registered_tunnel']);
        }
        if ($resultKey === 'repair_registered_tunnel') {
            $response['requested_repair_id'] = $input['repair_id'] ?? ($results[$resultKey]['requested_repair_id'] ?? '');
        }
    }
    if (in_array($resultKey, ['list_tunnels', 'list_dns_records', ...$remoteTunnelActions], true)) {
        $response['request'] = $action === 'operation_status'
            ? ($results[$resultKey]['request'] ?? [])
            : array_diff_key($input, ['delete_ticket' => true, 'cleanup_ticket' => true, 'confirm' => true]);
    }
    if (in_array($action, $remoteDeleteActions, true)) {
        $results['_remote_tunnel_delete_step'] = $action;
    }
    $identifier = $response['operation_id'] ?? null;
    if (is_string($identifier)) {
        $results['_operations'] ??= [];
        $results['_operations'][$identifier] = $resultKey;
        $results['_operations'] = array_slice($results['_operations'], -100, null, true);
    }
    if ($action !== 'operation_status' || ($results[$resultKey]['operation_id'] ?? null) === $identifier) {
        $results[$resultKey] = $response;
        if (in_array($resultKey, ['uninstall_binary', 'update_binary'], true) && ($response['state'] ?? 'succeeded') === 'succeeded') {
            unset($results['inspect_binary']);
        }
        if ($resultKey === 'repair_registered_tunnel' && ($response['state'] ?? null) === 'succeeded'
            && ($response['result']['alias'] ?? null) === $response['requested_tunnel_alias']) {
            $results['test_registered_tunnel'] = [
                'state' => 'succeeded', 'result' => $response['result'], 'requested_tunnel_alias' => $response['requested_tunnel_alias'],
            ];
        }
        if ($resultKey === 'delete_remote_tunnel') {
            $target = $response['request'];
            $deleted = $response['result'] ?? [];
            if (($response['state'] ?? null) === 'succeeded' && ($deleted['deleted'] ?? false) === true
                && ($deleted['account'] ?? null) === $target['account'] && ($deleted['tunnel_id'] ?? null) === $target['tunnel_id']) {
                if ($target === ($results['inspect_remote_tunnel']['request'] ?? null)) {
                    unset($results['inspect_remote_tunnel']);
                }
                if ($target['account'] === ($results['list_tunnels']['result']['account'] ?? null)) {
                    foreach ($results['list_tunnels']['result']['tunnels'] ?? [] as $index => $tunnel) {
                        if (($tunnel['tunnel_id'] ?? null) === $target['tunnel_id']) {
                            array_splice($results['list_tunnels']['result']['tunnels'], $index, 1);
                            break;
                        }
                    }
                }
            }
        }
    }
    if ($action === 'operation_status' || (in_array($action, $remoteDeleteActions, true) && isset($response['state']))) {
        $state = $response['state'] ?? '';
        $message = match ($state) {
            'queued', 'running' => ['kind' => 'pending', 'text' => $response['progress'] ?? 'Operação em andamento.'],
            'failed', 'interrupted', 'cancelled' => ['kind' => 'error', 'text' => $response['error'] ?? 'Operação interrompida.'],
            default => cloudflareCompletion($resultKey, $response['result'] ?? []),
        };
        return ['action' => $resultKey, ...$message];
    }
    $message = $identifier === null
        ? cloudflareCompletion($resultKey, $response)
        : ['kind' => 'pending', 'text' => $response['progress'] ?? 'Operação em andamento.'];
    return ['action' => $resultKey, ...$message];
}

function cloudflareCompletedBinaryUpdate(array $results): array
{
    $operation = $results['update_binary'] ?? [];
    return ($operation['state'] ?? 'succeeded') === 'succeeded' ? ($operation['result'] ?? $operation) : [];
}

/** Descarta a versão da sessão quando o inventário contradiz o resultado da atualização. */
function cloudflareBinaryUpdateIsStale(array $results, array $state): bool
{
    $updated = cloudflareCompletedBinaryUpdate($results);
    $path = $updated['executable'] ?? '';
    if ($path === '') {
        return false;
    }
    $active = $state['active_binary'] ?? null;
    $observedVersion = $state['active_binary_version'] ?? '';
    if (($active !== null && $active !== $path) || ($state['active_binary_available'] ?? null) === false
        || ($observedVersion !== '' && ltrim($observedVersion, 'v') !== ltrim($updated['version'] ?? '', 'v'))) {
        return true;
    }
    foreach ($state['binary_candidate_errors'] ?? [] as $error) {
        if (($error['executable'] ?? null) === $path && ($error['code'] ?? null) !== 'unverified_executable') {
            return true;
        }
    }
    return false;
}

/** Descreve a conclusão da ação com o tipo de notificação correspondente ao resultado. */
function cloudflareCompletion(string $action, array $result): array
{
    if ($action === 'install_binary' && ($result['status'] ?? null) === 'already_current') {
        return ['kind' => 'info', 'text' => 'A instalação gerenciada do cloudflared já está atualizada.'];
    }
    if ($action === 'update_binary' && is_string($result['message'] ?? null) && $result['message'] !== '') {
        return ['kind' => 'warning', 'text' => $result['message']];
    }
    if ($action === 'update_binary' && ($result['status'] ?? null) === 'already_current') {
        return ['kind' => 'info', 'text' => 'A instalação atual do cloudflared já está atualizada.'];
    }
    if ($action === 'repair_registered_tunnel') {
        $reason = $result['followup_error'] ?? null;
        if (is_string($reason) && $reason !== '' && strlen($reason) <= 800 && !preg_match('/[\x00-\x1f\x7f]/', $reason)) {
            return ['kind' => 'warning', 'text' => 'O diagnóstico encontrou outra pendência após a correção. ' . $reason];
        }
    }
    if ($action === 'delete_remote_tunnel' && ($result['deleted'] ?? false) !== true) {
        return ['kind' => 'error', 'text' => 'A Cloudflare não confirmou a exclusão. Consulte os túneis da conta antes de tentar novamente.'];
    }
    $version = $result['version'] ?? '';
    $binary = is_string($version) && $version !== '' ? 'cloudflared ' . $version : 'cloudflared';
    $text = match ($action) {
        'inspect_binary' => 'Verificação do executável concluída.',
        'diagnose_executable' => '',
        'test_registered_tunnel' => '',
        'repair_registered_tunnel' => 'Verificação após a correção concluída.',
        'install_binary' => $binary . ' instalado e selecionado.',
        'update_binary' => $binary . ' atualizado.',
        'uninstall_binary' => 'Instalação gerenciada do cloudflared removida.',
        'use_binary' => $binary . ' selecionado.',
        'save_account' => 'Conta Cloudflare salva.',
        'update_tunnel' => 'Configuração do túnel salva.',
        'delete_registered_tunnel' => 'Túnel excluído.',
        'list_dns_records', 'inspect_remote_tunnel', 'prepare_remote_tunnel_delete', 'cleanup_remote_tunnel_connections' => '',
        'delete_remote_tunnel' => 'Definição do túnel excluída na Cloudflare.',
        'set_tunnel_active' => ($result['active'] ?? false) === true ? 'Túnel marcado como ativo.' : 'Túnel desativado.',
        'save_zone', 'save_tunnel' => 'Configuração salva.',
        default => 'Operação concluída.',
    };
    return ['kind' => 'success', 'text' => $text];
}
