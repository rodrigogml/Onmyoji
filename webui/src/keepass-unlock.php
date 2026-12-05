<?php

declare(strict_types=1);

require_once __DIR__ . '/auth.php';

const KEEPASS_UNLOCK_MIN_IDLE_MINUTES = 1;
const KEEPASS_UNLOCK_MAX_IDLE_MINUTES = 30;
const KEEPASS_UNLOCK_DEFAULT_IDLE_MINUTES = 5;
const KEEPASS_UNLOCK_MAX_SECONDS = 30 * 60;
const KEEPASS_UNLOCK_REAL_MIN_LENGTH = 6;
const KEEPASS_UNLOCK_DECOY_MIN_LENGTH = 4;
const KEEPASS_UNLOCK_RECORD_LIMIT = 4096;
const KEEPASS_UNLOCK_CONFIG = 'keepass-unlock.json';
const KEEPASS_UNLOCK_ATTEMPTS = 'keepass-unlock-attempts.json';

/** Informa se o acesso aos cofres tem as duas senhas configuradas. */
function keepassUnlockConfigured(string $root): bool
{
    return keepassUnlockCredentials($root) !== null;
}

/** Retorna o limite de inatividade compartilhado pelas duas telas. */
function keepassUnlockIdleMinutes(string $root): int
{
    return keepassUnlockCredentials($root)['idleMinutes'] ?? KEEPASS_UNLOCK_DEFAULT_IDLE_MINUTES;
}

/** Grava o limite com o grant real de Configurações e conserva os verificadores e seu epoch. */
function keepassUnlockSaveIdleMinutes(string $root, mixed $value): void
{
    webAuthLocked($root, static function () use ($root, $value): void {
        $record = keepassUnlockCredentials($root);
        if ($record === null || (keepassUnlockState($root, 'settings')['mode'] ?? null) !== 'real') {
            throw new RuntimeException('Desbloqueie as configurações dos cofres para alterar o bloqueio automático.', 403);
        }
        $minutes = is_string($value) && preg_match('/\A[0-9]{1,2}\z/', $value) === 1 ? (int) $value : 0;
        if (!keepassUnlockValidIdleMinutes($minutes)) {
            throw new RuntimeException('Informe um tempo de inatividade entre ' . KEEPASS_UNLOCK_MIN_IDLE_MINUTES
                . ' e ' . KEEPASS_UNLOCK_MAX_IDLE_MINUTES . ' minutos inteiros.');
        }
        $record['idleMinutes'] = $minutes;
        keepassUnlockPublishCredentials($root, $record);
        $_SESSION[keepassUnlockSessionKey('settings')]['touched'] = time();
    });
}

/** Publica os verificadores. A troca exige a autorização real das configurações e confirma a senha atual. */
function keepassUnlockSave(string $root, #[SensitiveParameter] array $form): void
{
    webAuthLocked($root, static function () use ($root, $form): void {
        $account = keepassUnlockRequireAdministrator($root);
        $previous = keepassUnlockCredentials($root);
        if ($previous !== null && (keepassUnlockState($root, 'settings')['mode'] ?? null) !== 'real') {
            throw new RuntimeException('Desbloqueie as configurações dos cofres para alterar as senhas.', 403);
        }
        $real = $form['real_password'] ?? null;
        $decoy = $form['decoy_password'] ?? null;
        if (!keepassUnlockValidPassword($real, KEEPASS_UNLOCK_REAL_MIN_LENGTH)) {
            throw new RuntimeException('A senha real deve ter pelo menos ' . KEEPASS_UNLOCK_REAL_MIN_LENGTH . ' caracteres, sem caracteres de controle.');
        }
        if (!keepassUnlockValidPassword($decoy, KEEPASS_UNLOCK_DECOY_MIN_LENGTH)) {
            throw new RuntimeException('A senha de disfarce deve ter pelo menos ' . KEEPASS_UNLOCK_DECOY_MIN_LENGTH . ' caracteres, sem caracteres de controle.');
        }
        if (($form['real_confirmation'] ?? null) !== $real || ($form['decoy_confirmation'] ?? null) !== $decoy) {
            throw new RuntimeException('As confirmações das senhas não conferem.');
        }
        if (hash_equals($real, $decoy)) {
            throw new RuntimeException('As duas senhas de acesso aos cofres precisam ser diferentes.');
        }
        if ($previous !== null) {
            keepassUnlockAuthenticate($root, $account, $previous, $form['current_password'] ?? null, requireReal: true);
        }
        $id = bin2hex(random_bytes(32));
        $argon = in_array('argon2id', password_algos(), true);
        $algorithm = $argon ? PASSWORD_ARGON2ID : PASSWORD_BCRYPT;
        $options = $argon ? ['memory_cost' => 65536, 'time_cost' => 3, 'threads' => 1] : ['cost' => 12];
        $next = [
            'version' => 1,
            'id' => $id,
            'realHash' => password_hash(keepassUnlockProof($id, $real), $algorithm, $options),
            'decoyHash' => password_hash(keepassUnlockProof($id, $decoy), $algorithm, $options),
        ];
        if (isset($previous['idleMinutes'])) {
            $next['idleMinutes'] = $previous['idleMinutes'];
        }
        keepassUnlockPublishCredentials($root, $next);
        keepassUnlockClear();
    });
}

/** Verifica a senha e autoriza somente a tela solicitada na sessão administrativa atual. */
function keepassUnlockStart(string $root, #[SensitiveParameter] mixed $password, string $scope = 'access'): void
{
    $key = keepassUnlockSessionKey($scope);
    keepassUnlockClear($scope);
    webAuthLocked($root, static function () use ($root, $password, $scope, $key): void {
        $account = keepassUnlockRequireAdministrator($root);
        $credentials = keepassUnlockCredentials($root);
        if ($credentials === null) {
            throw new RuntimeException('Configure as senhas de acesso aos cofres.');
        }
        $mode = keepassUnlockAuthenticate($root, $account, $credentials, $password);
        $now = time();
        $_SESSION[$key] = [
            'scope' => $scope,
            'account' => $account,
            'session' => hash('sha256', session_id()),
            'boot' => keepassUnlockBoot(),
            'epoch' => $credentials['id'],
            'started' => $now,
            'touched' => $now,
            'mode' => $mode,
            'grant' => bin2hex(random_bytes(32)),
            'selected' => null,
            'revision' => null,
        ];
    });
}

/** Consulta a autorização da tela. O resultado é exclusivo do servidor. */
function keepassUnlockState(string $root, string $scope = 'access'): ?array
{
    $state = $_SESSION[keepassUnlockSessionKey($scope)] ?? null;
    if (!is_array($state)) {
        return null;
    }
    $selected = $state['selected'] ?? null;
    $revision = $state['revision'] ?? null;
    if (($selected !== null || $revision !== null) && (($state['mode'] ?? null) !== 'real'
        || !keepassUnlockIdentifier($revision) || !keepassUnlockProfileName($selected))) {
        keepassUnlockClear($scope);
        return null;
    }
    $now = time();
    try {
        if (session_status() === PHP_SESSION_ACTIVE && ($state['session'] ?? null) === hash('sha256', session_id())
            && ($state['scope'] ?? 'access') === $scope
            && ($state['boot'] ?? null) === keepassUnlockBoot()
            && is_int($state['started'] ?? null) && $state['started'] <= $now && $state['started'] > $now - KEEPASS_UNLOCK_MAX_SECONDS
            && is_int($state['touched'] ?? null) && $state['touched'] >= $state['started'] && $state['touched'] <= $now
            && in_array($state['mode'] ?? null, ['real', 'decoy'], true) && keepassUnlockIdentifier($state['grant'] ?? null)
            && ($state['account'] ?? null) === keepassUnlockRequireAdministrator($root)) {
            $record = keepassUnlockCredentials($root);
            $idleMinutes = $record['idleMinutes'] ?? KEEPASS_UNLOCK_DEFAULT_IDLE_MINUTES;
            $expiresAt = min($state['touched'] + $idleMinutes * 60, $state['started'] + KEEPASS_UNLOCK_MAX_SECONDS);
            if ($record !== null && ($state['epoch'] ?? null) === $record['id'] && $expiresAt > $now) {
                return [
                    'mode' => $state['mode'],
                    'grant' => $state['grant'],
                    'selected' => $selected,
                    'revision' => $revision,
                    'expiresAt' => $expiresAt,
                    'idleMinutes' => $idleMinutes,
                ];
            }
        }
    } catch (RuntimeException) {
        // Registros indisponíveis invalidam a autorização local.
    }
    keepassUnlockClear($scope);
    return null;
}

/** Renova a inatividade após uso autorizado e registra opcionalmente o perfil aberto. */
function keepassUnlockTouch(string $root, ?string $catalogRevision = null, ?string $profile = null, string $scope = 'access'): void
{
    $state = keepassUnlockState($root, $scope);
    if ($state === null) {
        throw new RuntimeException('Desbloqueie o acesso aos cofres novamente.');
    }
    $key = keepassUnlockSessionKey($scope);
    if ($catalogRevision !== null || $profile !== null) {
        if ($state['mode'] !== 'real' || !keepassUnlockIdentifier($catalogRevision) || !keepassUnlockProfileName($profile)) {
            throw new RuntimeException('Não foi possível abrir o cofre selecionado.');
        }
        $_SESSION[$key]['selected'] = $profile;
        $_SESSION[$key]['revision'] = $catalogRevision;
    }
    $_SESSION[$key]['touched'] = time();
}

/** Volta ao seletor dentro da mesma autorização, sem conservar o perfil anterior. */
function keepassUnlockForgetProfile(string $root): void
{
    keepassUnlockTouch($root);
    $key = keepassUnlockSessionKey('access');
    $_SESSION[$key]['selected'] = null;
    $_SESSION[$key]['revision'] = null;
}

/** Remove a configuração de acesso pela recuperação local e invalida todos os grants. */
function keepassUnlockReset(string $root): void
{
    if (PHP_SAPI !== 'cli') {
        throw new RuntimeException('Use o terminal local para redefinir o acesso aos cofres.');
    }
    webAuthLocked($root, static function () use ($root): void {
        $config = webAuthDirectory($root, ['configs', 'web-ui'], false);
        $temporary = webAuthDirectory($root, ['tmp', 'web-ui'], true);
        $paths = [$temporary . DIRECTORY_SEPARATOR . KEEPASS_UNLOCK_ATTEMPTS];
        if ($config !== null) {
            $paths[] = $config . DIRECTORY_SEPARATOR . KEEPASS_UNLOCK_CONFIG;
        }
        foreach ($paths as $path) {
            clearstatcache(true, $path);
            if ((file_exists($path) || is_link($path)) && (is_link($path) || !is_file($path) || !@unlink($path))) {
                throw new RuntimeException('Não foi possível redefinir o acesso aos cofres. Confira as permissões da instância.');
            }
        }
        keepassUnlockClear();
    });
}

/** Revoga a autorização indicada ou ambas as autorizações da sessão. */
function keepassUnlockClear(?string $scope = null): void
{
    if ($scope === null) {
        unset($_SESSION[keepassUnlockSessionKey('access')], $_SESSION[keepassUnlockSessionKey('settings')]);
        return;
    }
    unset($_SESSION[keepassUnlockSessionKey($scope)]);
}

function keepassUnlockSessionKey(string $scope): string
{
    return match ($scope) {
        'access' => 'keepassUnlock',
        'settings' => 'keepassSettingsUnlock',
        default => throw new RuntimeException('Operação KeePass inválida.', 400),
    };
}

function keepassUnlockValidPassword(#[SensitiveParameter] mixed $password, int $minimum): bool
{
    return is_string($password) && preg_match('/\A[^\p{C}]{' . $minimum . ',}+\z/u', $password) === 1;
}

function keepassUnlockIdentifier(mixed $value): bool
{
    return is_string($value) && preg_match('/\A[0-9a-f]{64}\z/', $value) === 1;
}

function keepassUnlockProfileName(mixed $value): bool
{
    return is_string($value) && preg_match('/\A[A-Za-z0-9_-]{1,1024}\z/', $value) === 1;
}

function keepassUnlockProof(string $id, #[SensitiveParameter] string $password): string
{
    // Os 64 bytes preservam a senha completa também no bcrypt.
    return hash_hmac('sha256', "onmyoji-web-keepass\0" . $password, $id);
}

function keepassUnlockBoot(): string
{
    $ready = getenv('ONMYOJI_WEBUI_READY_TOKEN', true);
    return hash('sha256', $ready === false || $ready === '' ? 'pid:' . getmypid() : 'ready:' . $ready);
}

function keepassUnlockRequireAdministrator(string $root): string
{
    $admin = $_SESSION['webAuth'] ?? null;
    if (!is_array($admin) || !in_array($admin['transport'] ?? null, ['http', 'https'], true)) {
        throw new RuntimeException('Entre no painel novamente.');
    }
    $transport = $admin['transport'];
    webAuthRequireSession($root, $transport === 'https');
    $account = webAuthRead($root);
    $now = time();
    $selector = $admin['selector'] ?? null;
    if ($account === null || ($admin['account'] ?? null) !== $account['id']
        || !is_int($admin['expires'] ?? null) || $admin['expires'] <= $now
        || ($selector !== null && (!is_string($selector) || webAuthValidToken($account, $selector, $transport, $now) === null))) {
        throw new RuntimeException('Entre no painel novamente.');
    }
    return $account['id'];
}

function keepassUnlockValidIdleMinutes(mixed $minutes): bool
{
    return is_int($minutes) && $minutes >= KEEPASS_UNLOCK_MIN_IDLE_MINUTES && $minutes <= KEEPASS_UNLOCK_MAX_IDLE_MINUTES;
}

function keepassUnlockCredentials(string $root): ?array
{
    $directory = webAuthDirectory($root, ['configs', 'web-ui'], false);
    if ($directory === null) {
        return null;
    }
    $invalid = 'O registro das senhas de acesso aos cofres está inválido ou indisponível.';
    $record = keepassUnlockReadRecord($directory . DIRECTORY_SEPARATOR . KEEPASS_UNLOCK_CONFIG, $invalid);
    if ($record === null) {
        return null;
    }
    $hasIdleMinutes = array_key_exists('idleMinutes', $record);
    if (count($record) !== ($hasIdleMinutes ? 5 : 4) || ($record['version'] ?? null) !== 1 || !keepassUnlockIdentifier($record['id'] ?? null)
        || ($hasIdleMinutes && !keepassUnlockValidIdleMinutes($record['idleMinutes']))
        || !is_string($record['realHash'] ?? null) || !is_string($record['decoyHash'] ?? null)) {
        throw new RuntimeException($invalid);
    }
    $real = password_get_info($record['realHash']);
    $decoy = password_get_info($record['decoyHash']);
    if (!in_array($real['algoName'], ['argon2id', 'bcrypt'], true) || $real !== $decoy || $record['realHash'] === $record['decoyHash']) {
        throw new RuntimeException($invalid);
    }
    return $record;
}

/** Deve ser chamado com a trava administrativa. */
function keepassUnlockPublishCredentials(string $root, array $record): void
{
    $directory = webAuthDirectory($root, ['configs', 'web-ui'], true);
    webAuthPublishFile($root, $directory . DIRECTORY_SEPARATOR . KEEPASS_UNLOCK_CONFIG, json_encode($record, JSON_THROW_ON_ERROR) . "\n");
}

function keepassUnlockReadRecord(string $path, string $invalid): ?array
{
    clearstatcache(true, $path);
    if (!file_exists($path) && !is_link($path)) {
        return null;
    }
    $data = is_file($path) && !is_link($path) ? @file_get_contents($path, false, null, 0, KEEPASS_UNLOCK_RECORD_LIMIT + 1) : false;
    try {
        $record = $data === false || strlen($data) > KEEPASS_UNLOCK_RECORD_LIMIT ? null : json_decode($data, true, 8, JSON_THROW_ON_ERROR);
    } catch (JsonException $error) {
        throw new RuntimeException($invalid, 0, $error);
    }
    if (!is_array($record)) {
        throw new RuntimeException($invalid);
    }
    return $record;
}

/** Verifica ambos os hashes com o mesmo custo e aplica o limite da conta sob a trava administrativa. */
function keepassUnlockAuthenticate(
    string $root, string $account, array $credentials, #[SensitiveParameter] mixed $password, bool $requireReal = false
): string {
    $directory = webAuthDirectory($root, ['tmp', 'web-ui'], true);
    $path = $directory . DIRECTORY_SEPARATOR . KEEPASS_UNLOCK_ATTEMPTS;
    $invalid = 'O controle de tentativas de acesso aos cofres está indisponível.';
    $attempts = keepassUnlockReadRecord($path, $invalid);
    $now = time();
    if ($attempts !== null && (count($attempts) !== 3 || !keepassUnlockIdentifier($attempts['account'] ?? null)
        || !is_int($attempts['count'] ?? null) || $attempts['count'] < 0 || $attempts['count'] > WEB_AUTH_ATTEMPT_LIMIT
        || !is_int($attempts['expires'] ?? null))) {
        throw new RuntimeException($invalid);
    }
    if ($attempts === null || $attempts['account'] !== $account || $attempts['expires'] <= $now) {
        $attempts = ['account' => $account, 'count' => 0, 'expires' => $now + WEB_AUTH_ATTEMPT_SECONDS];
    }
    $limited = 'Muitas tentativas de acesso aos cofres. Aguarde alguns minutos e tente novamente.';
    if ($attempts['count'] >= WEB_AUTH_ATTEMPT_LIMIT) {
        throw new RuntimeException($limited, 429);
    }

    $minimum = $requireReal ? KEEPASS_UNLOCK_REAL_MIN_LENGTH : KEEPASS_UNLOCK_DECOY_MIN_LENGTH;
    $valid = keepassUnlockValidPassword($password, $minimum);
    $proof = keepassUnlockProof($credentials['id'], $valid ? $password : '');
    $real = password_verify($proof, $credentials['realHash']);
    $decoy = password_verify($proof, $credentials['decoyHash']);
    if ($valid && $real !== $decoy && ($real || !$requireReal)) {
        if ($attempts['count'] > 0) {
            $attempts['count'] = 0;
            webAuthPublishFile($root, $path, json_encode($attempts, JSON_THROW_ON_ERROR) . "\n");
        }
        return $real ? 'real' : 'decoy';
    }

    $attempts['count']++;
    webAuthPublishFile($root, $path, json_encode($attempts, JSON_THROW_ON_ERROR) . "\n");
    if ($attempts['count'] >= WEB_AUTH_ATTEMPT_LIMIT) {
        throw new RuntimeException($limited, 429);
    }
    throw new RuntimeException($requireReal ? 'Senha de acesso atual inválida.' : 'Senha de acesso inválida.');
}
