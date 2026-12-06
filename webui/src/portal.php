<?php

declare(strict_types=1);

function portalJson(array $payload, int $status = 200): never
{
    http_response_code($status);
    header('Content-Type: application/json; charset=UTF-8');
    echo json_encode($payload, JSON_UNESCAPED_UNICODE | JSON_INVALID_UTF8_SUBSTITUTE | JSON_THROW_ON_ERROR);
    exit;
}

/** Seleciona os blocos que refletem o resultado da ação, incluindo suas dependências. */
function portalPublicationFragments(string $section, string $action): array
{
    if ($section === 'tuneis') {
        $catalogFragments = ['cloudflare-tunnels', 'cloudflare-tunnel-editors'];
        if (in_array($action, ['configure', 'miniapps_bind', 'diagnose', 'inspect_publication', 'adopt_publication',
            'provision', 'rollback_publication', 'operation_status'], true)) {
            return ['cloudflare-notice', ...$catalogFragments, 'integrated-tunnel-status', 'integrated-tunnel-bind',
                'integrated-tunnel-publication', 'integrated-tunnel-operations', 'integrated-tunnel-diagnostics'];
        }
        return ['cloudflare-notice', ...match ($action) {
            'test_registered_tunnel' => ['cloudflare-registered-tunnel-diagnostic'],
            'repair_registered_tunnel' => ['cloudflare-registered-tunnel-diagnostic', ...$catalogFragments],
            default => $catalogFragments,
        }];
    }

    if (in_array($action, ['validate_account_keepass', 'test_account_credentials', 'test_saved_account', 'test_zone_credentials'], true)) {
        return [];
    }

    return ['cloudflare-notice', ...match ($action) {
        'diagnose_executable' => ['cloudflare-executable-diagnostic'],
        'inspect_binary', 'use_binary', 'install_binary', 'update_binary', 'uninstall_binary', 'rollback_binary' => [
            'cloudflare-executable-current', 'cloudflare-executable-selection', 'cloudflare-executable-install',
        ],
        'save_account', 'delete_account', 'save_zone', 'delete_zone', 'import_gateway' => ['cloudflare-contas', 'cloudflare-tuneis'],
        'diagnose_access' => ['cloudflare-contas'],
        'list_tunnels' => ['cloudflare-remote-tunnels'],
        'inspect_remote_tunnel' => ['cloudflare-remote-tunnel-details'],
        'prepare_remote_tunnel_delete', 'cleanup_remote_tunnel_connections' => ['cloudflare-remote-delete-confirmation'],
        'delete_remote_tunnel' => ['cloudflare-remote-tunnels', 'cloudflare-remote-delete-confirmation'],
        'list_dns_records' => ['cloudflare-remote-dns'],
        default => ['cloudflare-tuneis'],
    }];
}
