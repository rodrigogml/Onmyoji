<?php

declare(strict_types=1);

require_once __DIR__ . '/python-operation.php';

/** A manutenção é iniciada pelo Python do painel, inclusive durante o reparo do ambiente da instância. */
function pythonMaintenanceController(string $root): ?string
{
    $launcher = getenv('ONMYOJI_WEBUI_PYTHON', true);
    if (is_string($launcher) && is_file($launcher) && (PHP_OS_FAMILY === 'Windows' || is_executable($launcher))) {
        return $launcher;
    }
    return PHP_OS_FAMILY === 'Windows' ? updateExecutable('python', $root)
        : (updateExecutable('python3', $root) ?? updateExecutable('python', $root));
}

function handlePythonMaintenance(string $root, string $method, bool $secure): never
{
    $input = [];
    if ($method === 'GET') {
        $action = $_GET['view'] ?? 'status';
        if (!in_array($action, ['status', 'installation'], true)) {
            portalJson(['ok' => false, 'message' => 'Consulta de manutenção inválida.'], 400);
        }
    } elseif ($method === 'POST') {
        $origin = ($secure ? 'https://' : 'http://') . ($_SERVER['HTTP_HOST'] ?? '');
        $csrf = $_SESSION['csrf'] ?? '';
        if ($csrf === '' || !hash_equals($csrf, $_SERVER['HTTP_X_CSRF_TOKEN'] ?? '')
            || ($_SERVER['HTTP_ORIGIN'] ?? $origin) !== $origin) {
            portalJson(['ok' => false, 'message' => 'Sessão inválida. Recarregue a página.'], 403);
        }
        if (strtolower(trim(explode(';', $_SERVER['CONTENT_TYPE'] ?? '', 2)[0])) !== 'application/json') {
            portalJson(['ok' => false, 'message' => 'Envie a operação em JSON.'], 415);
        }
        $raw = file_get_contents('php://input', false, null, 0, 4097);
        $input = is_string($raw) && strlen($raw) <= 4096 ? json_decode($raw, true, 4) : null;
        $action = $input['action'] ?? null;
        if (!is_array($input) || !in_array($action, ['discover', 'diagnose', 'select', 'prepare'], true)) {
            portalJson(['ok' => false, 'message' => 'Operação de manutenção inválida.'], 400);
        }
        unset($input['action']);
    } else {
        header('Allow: GET, POST');
        portalJson(['ok' => false, 'message' => 'Método inválido.'], 405);
    }

    session_write_close();
    $change = in_array($action, ['select', 'prepare'], true);
    $run = static function () use ($root, $action, $input): array {
        return webPythonOperation($root, readInstance($root), 'onmyoji_daemon.python_web', 'de manutenção do Python',
            $action, $action === 'diagnose' ? 60 : 30, $input, maxInputBytes: 4096, maxOutputBytes: 524288,
            controller: pythonMaintenanceController($root));
    };
    try {
        if ($change) {
            ignore_user_abort(true);
        }
        $data = $change ? withPythonMaintenanceLock($root, $run) : $run();
        portalJson(['ok' => true, 'data' => $data], $action === 'prepare' ? 202 : 200);
    } catch (WebPythonOperationException $error) {
        $status = match ($error->reason) {
            'invalid_request', 'confirmation_required', 'invalid_candidate', 'unsupported_installation' => 400,
            'account_mismatch' => 403,
            'revision_conflict', 'runtime_changed', 'installation_busy', 'configuration_busy' => 409,
            default => 503,
        };
        portalJson(['ok' => false, 'message' => $error->getMessage(), 'code' => $error->reason], $status);
    } catch (RuntimeException $error) {
        portalJson(['ok' => false, 'message' => $error->getMessage()], $change ? 409 : 503);
    }
}
