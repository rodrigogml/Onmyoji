<?php

declare(strict_types=1);

const WEBUI_UPDATE_JOB_FILE = 'job.json';

function updateJobPath(string $root): string
{
    return updateDirectory($root) . DIRECTORY_SEPARATOR . WEBUI_UPDATE_JOB_FILE;
}

function updateReadJob(string $root): ?array
{
    $path = updateJobPath($root);
    $raw = !is_link($path) && is_file($path) ? @file_get_contents($path, false, null, 0, 8192) : false;
    $job = is_string($raw) ? json_decode($raw, true) : null;
    if (!is_array($job) || !in_array($job['status'] ?? null, ['queued', 'running', 'success', 'error'], true)
        || !is_string($job['id'] ?? null) || preg_match('/\A[a-f0-9]{32}\z/', $job['id']) !== 1) {
        return null;
    }
    if (in_array($job['status'], ['queued', 'running'], true) && time() - ($job['created'] ?? 0) > 900) {
        $job['status'] = 'error';
        $job['message'] = 'A atualização excedeu o tempo esperado. Confira o estado do serviço e a recuperação.';
    }
    return $job;
}

function updateWriteJob(string $root, array $job): void
{
    $path = updateJobPath($root);
    $temp = updateDirectory($root) . DIRECTORY_SEPARATOR . 'job-' . bin2hex(random_bytes(8));
    $data = json_encode($job, JSON_UNESCAPED_UNICODE | JSON_THROW_ON_ERROR);
    if (is_link($path) || @file_put_contents($temp, $data, LOCK_EX) === false || !@rename($temp, $path)) {
        @unlink($temp);
        throw new RuntimeException('Não foi possível registrar o andamento da atualização.');
    }
}

function updateStartJob(string $root, string $revision, bool $local, string $preservation, string $message): string
{
    $current = updateReadJob($root);
    if ($current !== null && in_array($current['status'], ['queued', 'running'], true)) {
        throw new RuntimeException('Já existe uma atualização em andamento.');
    }
    $id = bin2hex(random_bytes(16));
    $job = ['id' => $id, 'status' => 'queued', 'created' => time(), 'message' => 'Preparando atualização.',
        'revision' => $revision, 'local' => $local, 'preservation' => $preservation, 'commitMessage' => $message];
    updateWriteJob($root, $job);
    $python = updateWindowsPython($root);
    $php = updateExecutable('php', $root);
    if ($php === null) {
        $job['status'] = 'error';
        $job['message'] = 'PHP executável não encontrado para iniciar a atualização.';
        updateWriteJob($root, $job);
        throw new RuntimeException($job['message']);
    }
    $launcher = $root . '/webui/update_launch.py';
    $result = updateProcess($root, [$python, '-B', '-I', '-X', 'utf8', $launcher, $php, $id], 10);
    if ($result['code'] !== 0) {
        $job['status'] = 'error';
        $job['message'] = 'Não foi possível iniciar o processo independente de atualização.';
        updateWriteJob($root, $job);
        throw new RuntimeException($job['message']);
    }
    return 'Atualização iniciada. O andamento continuará durante o reinício do daemon.';
}
