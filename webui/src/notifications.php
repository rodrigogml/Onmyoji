<?php

declare(strict_types=1);

/** Publica feedback da tela inteira ou de um fragmento para o mesmo apresentador do portal. */
function renderPortalMessage(string $kind, string $text, string $key = '', string $action = '', string $retry = '', bool $fallback = true): void
{
    if (trim($text) === '') {
        return;
    }
    $escape = static fn (string $value): string => htmlspecialchars($value, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
    $attributes = ['data-portal-message' => $kind, 'data-portal-notification-key' => $key,
        'data-portal-notification-action' => $action, 'data-portal-notification-retry' => $retry];
    echo '<span hidden';
    foreach ($attributes as $name => $value) {
        if ($value !== '') {
            echo ' ' . $name . '="' . $escape($value) . '"';
        }
    }
    echo '>' . $escape($text) . '</span>';

    if ($fallback && $action === '') {
        $GLOBALS['portalFallbackNotices'][$key !== '' ? $key : $text] = [$kind, $text];
    }
}

/** O ponto de apresentação fica fora do fluxo da página, inclusive sem JavaScript. */
function renderPortalNotificationStack(bool $standalone = false): void
{
    echo '<div id="portal-notifications" data-portal-notifications' . ($standalone ? ' data-portal-standalone' : '') . '></div>';
    $messages = $GLOBALS['portalFallbackNotices'] ?? [];
    if (!$messages) {
        return;
    }
    $types = ['error' => 'Erro', 'warning' => 'Aviso', 'success' => 'Sucesso', 'info' => 'Informação', 'pending' => 'Em andamento'];
    echo '<noscript><div data-portal-notifications>';
    foreach ($messages as [$kind, $text]) {
        $kind = isset($types[$kind]) ? $kind : 'info';
        echo '<details open class="portal-notification-fallback" data-portal-notification="' . $kind . '">'
            . '<summary title="Fechar notificação"><strong>' . $types[$kind] . '</strong><span aria-hidden="true">×</span><span>'
            . htmlspecialchars($text, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8') . '</span></summary></details>';
    }
    echo '</div></noscript>';
    unset($GLOBALS['portalFallbackNotices']);
}
