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
    if ($section === 'mini-apps') {
        return match ($action) {
            'diagnose' => ['miniapps-diagnostics'],
            'check_publication', 'inspect_publication' => ['miniapps-operations', 'miniapps-publication'],
            default => ['miniapps-status', 'miniapps-operations', 'miniapps-bind', 'miniapps-publication'],
        };
    }

    if (in_array($action, ['validate_account_keepass', 'test_account_credentials', 'test_saved_account', 'test_zone_credentials'], true)) {
        return [];
    }

    return ['cloudflare-notice', ...match ($action) {
        'diagnose_executable' => ['cloudflare-executable-diagnostic'],
        'test_registered_tunnel' => ['cloudflare-registered-tunnel-diagnostic'],
        'repair_registered_tunnel' => ['cloudflare-registered-tunnel-diagnostic', 'cloudflare-tunnels', 'cloudflare-tunnel-editors'],
        'inspect_binary', 'use_binary', 'install_binary', 'rollback_binary' => [
            'cloudflare-executable-current', 'cloudflare-executable-selection', 'cloudflare-executable-install',
        ],
        'save_account', 'delete_account', 'save_zone', 'delete_zone', 'save_hostname', 'register_tunnel', 'import_gateway' => ['cloudflare-contas', 'cloudflare-tuneis'],
        'update_tunnel', 'set_tunnel_active', 'delete_registered_tunnel' => ['cloudflare-contas', 'cloudflare-tuneis'],
        'diagnose_access' => ['cloudflare-contas'],
        default => ['cloudflare-tuneis'],
    }];
}
