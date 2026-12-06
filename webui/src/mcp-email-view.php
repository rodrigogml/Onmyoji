<?php

declare(strict_types=1);

$renderContentPanel('mcp-email-accounts', 'user', 'Contas de e-mail', static function (): void { ?>
    <div class="form-fields">
        <p>O cadastro pelo painel está em preparação. Para gerenciar contas agora, abra <strong>MCP › E-mail</strong> no configurador do Onmyōji.</p>
    </div>
<?php });

$renderContentPanel('mcp-email-protocols', 'plug', 'Protocolos', static function (): void { ?>
    <dl class="detail-list detail-list-plain">
        <div class="detail-row">
            <dt>Recebimento</dt>
            <dd>IMAP ou POP3</dd>
        </div>
        <div class="detail-row">
            <dt>Envio</dt>
            <dd>SMTP</dd>
        </div>
    </dl>
<?php });
