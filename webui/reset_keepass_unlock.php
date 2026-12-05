<?php

declare(strict_types=1);

if (PHP_SAPI !== 'cli') {
    http_response_code(404);
    exit;
}

if ($argc !== 2 || $argv[1] !== '--confirm') {
    fwrite(STDERR, "O comando remove as duas senhas de acesso e bloqueia as sessões da ferramenta.\n");
    fwrite(STDERR, "Para confirmar, execute php webui/reset_keepass_unlock.php --confirm.\n");
    exit(2);
}

require __DIR__ . '/src/keepass-unlock.php';

try {
    keepassUnlockReset(dirname(__DIR__));
} catch (RuntimeException $error) {
    fwrite(STDERR, $error->getMessage() . "\n");
    exit(1);
}

fwrite(STDOUT, "Acesso redefinido. Cadastre as duas senhas em Configurações › Geral › Cofres KeePass.\n");
