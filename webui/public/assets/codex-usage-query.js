export const usageUrl = '/api/codex/usage';
export const usagePercent = new Intl.NumberFormat('pt-BR', { style: 'percent', maximumFractionDigits: 1 });

export function usageStatusMessage(status) {
    switch (status) {
        case 'loading': return 'Consultando limites do Codex…';
        case 'unauthorized': return 'Sessão expirada. Entre novamente no portal.';
        case 'signed_out': return 'Conecte a conta ChatGPT no Codex para consultar a franquia.';
        case 'unsupported': return 'A conta ou a versão do Codex não oferece esta consulta.';
        default: return 'Limites do Codex indisponíveis.';
    }
}

export async function queryCodexUsage(signal, { details = false } = {}) {
    const resource = details ? usageUrl + '?details=1' : usageUrl;
    while (!signal.aborted) {
        const response = await fetch(resource, {
            signal, cache: 'no-store', mode: 'same-origin', redirect: 'error', headers: { Accept: 'application/json' },
        });
        if (!response.ok) return { status: response.status === 401 ? 'unauthorized' : 'unavailable' };
        const usage = await response.json();
        if (usage.status !== 'loading') return usage;
        await new Promise((resolve) => setTimeout(resolve, 1200));
    }
    return { status: 'unavailable' };
}
