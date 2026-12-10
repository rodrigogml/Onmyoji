<?php

declare(strict_types=1);

require_once __DIR__ . '/keepass-gateway.php';

const MCP_NFSE_UPLOAD_BYTES = 65_536;
const MCP_NFSE_PAYLOAD_BYTES = 98_304;
const MCP_NFSE_ENTRY_LENGTH = 512;

/** Aceita o certificado apenas em JSON, sem o armazenamento temporário de uploads multipart. */
function mcpNfseReadImport(): array
{
    $length = $_SERVER['CONTENT_LENGTH'] ?? '';
    if (!preg_match('/\A[0-9]{1,10}\z/D', $length) || (int) $length === 0) {
        throw new RuntimeException('Envio do certificado inválido.', 400);
    }
    if ((int) $length > MCP_NFSE_PAYLOAD_BYTES) {
        throw new RuntimeException('O certificado deve ter no máximo 64 KiB.', 413);
    }
    $raw = file_get_contents('php://input', false, null, 0, (int) $length + 1);
    $input = is_string($raw) && strlen($raw) === (int) $length ? json_decode($raw, true, 4) : null;
    if (!is_array($input) || ($input['action'] ?? null) !== 'mcp-nfse:save') {
        throw new RuntimeException('Envio do certificado inválido.', 400);
    }
    return $input;
}

/** Valida a identidade do perfil e só encaminha dados do contrato privado. */
function submitMcpNfse(string $root, array $instance, string $action, #[SensitiveParameter] array $form, bool $isJson): string
{
    $profile = $form['profile'] ?? null;
    $vault = $form['vault_profile'] ?? null;
    if (!is_string($profile) || preg_match('/\A[a-z0-9][a-z0-9_-]{0,39}\z/', $profile) !== 1
        || !keepassUnlockProfileName($vault)) {
        throw new RuntimeException('Informe um nome de perfil e selecione um perfil KeePass válido.', 400);
    }
    $input = ['profile' => $profile, 'vault_profile' => $vault];
    if ($action === 'test') {
        $result = mcpNfseCall($root, $instance, $action, $input);
        return match ($result['status'] ?? null) {
            'reachable' => 'Conexão com o ADN de Produção Restrita confirmada. O ADN encontrou documentos para este perfil.',
            'no_documents' => 'Conexão com o ADN de Produção Restrita confirmada. O ADN informou que não encontrou documentos.',
            default => throw new RuntimeException('O Gateway retornou um resultado de teste inválido.'),
        };
    }
    if ($action !== 'save' || !$isJson) {
        throw new RuntimeException('Abra o formulário de cadastro para enviar o certificado.', 400);
    }
    $cnpj = $form['cnpj'] ?? null;
    $pfx = $form['pfx'] ?? null;
    $password = $form['password'] ?? '';
    if (!is_string($cnpj) || preg_match('/\A(?:[0-9]{14}|[0-9]{2}\.[0-9]{3}\.[0-9]{3}\/[0-9]{4}-[0-9]{2})\z/', $cnpj) !== 1) {
        throw new RuntimeException('Informe o CNPJ do certificado A1 com 14 dígitos.', 400);
    }
    if (!is_string($pfx) || $pfx === '' || strlen($pfx) > 4 * (int) ceil(MCP_NFSE_UPLOAD_BYTES / 3)
        || ($binary = base64_decode($pfx, true)) === false || strlen($binary) > MCP_NFSE_UPLOAD_BYTES
        || base64_encode($binary) !== $pfx || !is_string($password) || strlen($password) > 256 || str_contains($password, "\0")) {
        throw new RuntimeException('Envie um certificado de até 64 KiB e uma senha válida, quando houver.', 400);
    }
    unset($binary);
    if (($form['customize_credential_entry_path'] ?? null) === '1') {
        $entry = $form['credential_entry_path'] ?? null;
        if (!is_string($entry) || trim($entry) === '' || strlen($entry) > MCP_NFSE_ENTRY_LENGTH * 4) {
            throw new RuntimeException('Informe o caminho completo da entrada KeePass.', 400);
        }
        $input['entry_path'] = $entry;
    }
    ignore_user_abort(true);
    mcpNfseCall($root, $instance, $action, $input + [
        'cnpj' => str_replace(['.', '/', '-'], '', $cnpj), 'pfx' => $pfx, 'password' => $password,
    ]);
    return 'Perfil cadastrado e certificado A1 salvo no KeePass.';
}

function mcpNfseCall(string $root, array $instance, string $action, #[SensitiveParameter] array $input): array
{
    try {
        return webPrivateGatewayOperation($root, $instance, 'onmyoji_daemon.gateway.nfse', $action, $input,
            $action === 'test' ? 30 : 20, MCP_NFSE_PAYLOAD_BYTES, 1_048_576, 'A operação da NFS-e está indisponível no Gateway.');
    } catch (KeePassWebException $error) {
        $message = match ($error->reason) {
            'invalid_cnpj' => 'Informe um CNPJ válido.',
            'invalid_pkcs12' => 'Não foi possível abrir o certificado. Confira o arquivo e a senha.',
            'certificate_identity', 'certificate_cnpj_mismatch' => 'O CNPJ do certificado precisa corresponder ao CNPJ do perfil.',
            'certificate_not_a1', 'certificate_usage' => 'O certificado precisa ser do tipo A1 e permitir autenticação de cliente.',
            'certificate_tls_load' => 'Não foi possível preparar o certificado para a conexão TLS.',
            'certificate_not_yet_valid' => 'O certificado ainda está fora do período de validade.',
            'certificate_expired' => 'O certificado está vencido.',
            'profile_exists' => 'Já existe um perfil com esse nome no cofre selecionado.',
            'profile_not_found' => 'Perfil não encontrado. Atualize a lista e tente novamente.',
            'entry_denied' => 'O perfil KeePass selecionado não permite acessar a entrada da NFS-e.',
            'entry_not_unique' => 'Há mais de uma entrada KeePass para este perfil.',
            'entry_occupied' => 'Já existe uma entrada KeePass nesse caminho. Escolha outro caminho para o certificado.',
            'invalid_entry' => 'Informe o caminho completo da entrada KeePass, com as pastas separadas por barras.',
            'vault_changed', 'vault_busy' => 'O cofre KeePass mudou ou está em uso. Atualize a página e tente novamente.',
            'vault_volume_mismatch' => 'Selecione um cofre KeePass no mesmo volume do Onmyōji para gravar o certificado.',
            'vault_unavailable', 'vault_read_failed', 'vault_write_failed', 'auth_unavailable', 'invalid_config' => 'Não foi possível acessar o cofre KeePass. Confira o perfil e o provedor de credenciais configurados.',
            'adn_certificate' => 'O ADN de Produção Restrita rejeitou o certificado de transmissão.',
            'adn_unauthorized' => 'O ADN de Produção Restrita não autorizou a consulta para este CNPJ.',
            'adn_tls' => 'Não foi possível estabelecer a conexão TLS com o ADN de Produção Restrita.',
            'adn_unavailable' => 'O ADN de Produção Restrita está indisponível. Tente novamente mais tarde.',
            'adn_response' => 'O ADN de Produção Restrita retornou uma resposta inesperada.',
            'invalid_request' => 'Os dados do perfil são inválidos.',
            default => 'Não foi possível concluir a operação da NFS-e.',
        };
        throw new KeePassWebException($error->reason, $message);
    }
}

/** Obtém apenas a lista de perfis KeePass e os dados públicos dos certificados do cofre escolhido. */
function mcpNfseCatalog(string $root, array $instance, mixed $requestedVault): array
{
    $catalog = keepassCall($root, $instance, 'access_profiles');
    $vaults = $catalog['profiles'] ?? null;
    if (!is_array($vaults) || !array_is_list($vaults) || $vaults !== array_filter($vaults, 'keepassUnlockProfileName')) {
        throw new RuntimeException('Catálogo de cofres KeePass inválido.');
    }
    $vault = in_array($requestedVault, $vaults, true) ? $requestedVault : ($vaults[0] ?? null);
    if ($vault === null) {
        return ['vaults' => [], 'vault' => null, 'profiles' => []];
    }
    try {
        $catalog = mcpNfseCall($root, $instance, 'list', ['vault_profile' => $vault]);
    } catch (RuntimeException $error) {
        return ['vaults' => $vaults, 'vault' => $vault, 'profiles' => [], 'error' => $error->getMessage()];
    }
    $profiles = $catalog['profiles'] ?? null;
    $entryPrefix = $catalog['entry_prefix'] ?? null;
    $entrySuffix = $catalog['entry_suffix'] ?? null;
    if (!is_array($profiles) || !array_is_list($profiles) || !is_string($entryPrefix) || !is_string($entrySuffix)) {
        throw new RuntimeException('Catálogo de perfis da NFS-e inválido.');
    }
    foreach ($profiles as $profile) {
        if (!is_array($profile) || ($profile['vault_profile'] ?? null) !== $vault
            || preg_match('/\A[a-z0-9][a-z0-9_-]{0,39}\z/', is_string($profile['profile'] ?? null) ? $profile['profile'] : '') !== 1
            || preg_match('/\A[0-9]{14}\z/', is_string($profile['cnpj'] ?? null) ? $profile['cnpj'] : '') !== 1
            || !is_string($profile['subject'] ?? null) || !is_string($profile['expires_at'] ?? null)
            || !is_string($profile['entry_path'] ?? null)) {
            throw new RuntimeException('O Gateway retornou dados de perfil da NFS-e inválidos.');
        }
    }
    return ['vaults' => $vaults, 'vault' => $vault, 'profiles' => $profiles,
        'entry_prefix' => $entryPrefix, 'entry_suffix' => $entrySuffix];
}
