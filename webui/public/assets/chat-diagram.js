const diagram = document.getElementById('diagram');
const mermaid = globalThis.mermaid;

if (mermaid) mermaid.initialize({
    startOnLoad: false, securityLevel: 'strict', htmlLabels: false, maxTextSize: 12_000, maxEdges: 200,
    suppressErrorRendering: true,
});

window.addEventListener('message', async function render(event) {
    const source = event.data?.diagram;
    if (event.source !== window.parent || typeof source !== 'string' || source.length > 12_000) return;
    window.removeEventListener('message', render);
    try {
        if (!mermaid || /%%\s*\{|^\s*---/m.test(source)) throw new Error();
        const { svg } = await mermaid.render('response-diagram', source);
        const parsed = new DOMParser().parseFromString(svg, 'image/svg+xml');
        if (parsed.documentElement.localName !== 'svg') throw new Error();
        diagram.replaceChildren(document.importNode(parsed.documentElement, true));
        event.ports[0]?.postMessage('rendered');
    } catch {
        diagram.textContent = 'Não foi possível renderizar o diagrama. Consulte o código Mermaid.';
        event.ports[0]?.postMessage('unavailable');
    } finally {
        event.ports[0]?.close();
    }
});
