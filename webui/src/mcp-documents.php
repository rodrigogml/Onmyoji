<?php

declare(strict_types=1);

require_once __DIR__ . '/python-operation.php';

const MCP_DOCUMENT_SECTIONS = ['mcp-pdf', 'mcp-ocr', 'mcp-excel'];
const MCP_EXCEL_POLICIES = [
    'allow_write' => 'Gravar planilhas',
    'allow_vba_source' => 'Ler e editar o código-fonte VBA',
    'allow_refresh' => 'Atualizar conexões de dados externas',
    'allow_object_api' => 'Usar a API de objetos do Excel',
    'allow_signature_changes' => 'Permitir alterações que invalidem assinaturas',
    'allow_macros' => 'Executar macros VBA e funções definidas pelo usuário',
    'allow_unverified_active_content' => 'Aceitar conteúdo ativo que não possa ser inspecionado',
    'allow_addins' => 'Carregar suplementos',
    'trusted_content' => 'Confirmo que o conteúdo deste perfil é confiável',
];

function mcpDocumentLimits(string $section): array
{
    $specific = $section === 'mcp-excel' ? [
        'max_cells' => 'Células',
        'max_operations' => 'Operações por lote',
        'max_result_bytes' => 'Resultado (bytes)',
        'max_package_bytes' => 'Pacote descompactado (bytes)',
        'max_zip_entries' => 'Entradas no ZIP',
        'max_memory_bytes' => 'Memória (bytes)',
    ] : ['max_pages' => 'Páginas', 'max_pixels' => 'Pixels por imagem'];
    return [
        'max_input_bytes' => 'Arquivo de entrada (bytes)',
        ...$specific,
        'timeout_seconds' => 'Tempo por tarefa (segundos)',
        'retention_hours' => 'Retenção (horas)',
        'max_queue' => 'Tarefas na fila',
    ];
}

function mcpDocumentCall(string $root, array $instance, string $section, string $action, array $input = []): array
{
    $namespace = substr($section, strlen('mcp-'));
    return webPythonOperation($root, $instance, 'onmyoji_daemon.mcp.document_processing.web',
        'do MCP ' . strtoupper($namespace), $namespace . ':' . $action, $action === 'diagnose' ? 120 : 25,
        $input, maxInputBytes: 32768, maxOutputBytes: 1048576);
}

/** O runtime valida a revisão, os vínculos e os caminhos antes de gravar ou preparar bibliotecas. */
function submitMcpDocument(string $root, array $instance, string $section, string $action, array $form): array
{
    $specific = match ($section) {
        'mcp-pdf' => ['ocr_profile', 'ghostscript_path', 'verapdf_path', 'icc_profile_path'],
        'mcp-ocr' => ['engine', 'languages', 'dpi', 'tesseract_path', 'tessdata_dir', 'advanced_model_directory',
            'rotate_pages', 'deskew'],
        'mcp-excel' => array_keys(MCP_EXCEL_POLICIES),
    };
    $fields = match ($action) {
        'create', 'edit' => ['name', 'description', 'readable_roots', 'writable_roots', 'work_directory', ...$specific],
        'enable', 'disable', 'diagnose' => ['name'],
        'remove' => ['name', 'confirm'],
        'limits' => array_keys(mcpDocumentLimits($section)),
        'install' => ['tier', 'confirm', 'runtime_mode'],
        'installation' => [],
        default => throw new RuntimeException('Operação do MCP inválida.', 400),
    };
    if ($action !== 'installation') {
        $fields[] = 'revision';
    }
    $input = array_intersect_key($form, array_flip($fields));
    foreach ($input as $key => $value) {
        $limit = in_array($key, ['readable_roots', 'writable_roots'], true) ? 4096 : 2048;
        if (!is_string($value) || strlen($value) > $limit || !preg_match('//u', $value) || str_contains($value, "\0")) {
            throw new RuntimeException('Dados do MCP inválidos.', 400);
        }
    }
    if (!in_array($action, ['diagnose', 'installation'], true)) {
        ignore_user_abort(true);
    }
    $execute = static fn (): array => mcpDocumentCall($root, $instance, $section, $action, $input);
    return $action === 'install' ? withPythonMaintenanceLock($root, $execute) : $execute();
}
