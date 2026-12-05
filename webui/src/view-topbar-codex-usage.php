<?php

declare(strict_types=1);

?>
<button class="topbar-codex-usage-button" type="button" data-topbar-codex-usage popovertarget="topbar-codex-usage"
        aria-label="Uso do Codex" title="Uso do Codex">
    <svg viewBox="0 0 24 24" fill="none" stroke-width="2.5" stroke-linecap="round" aria-hidden="true" focusable="false">
        <path data-topbar-usage-track="full" d="M12 3a9 9 0 1 1 0 18a9 9 0 1 1 0-18"/>
        <path data-topbar-usage-track="left" d="M10 3.225a9 9 0 0 0 0 17.55" hidden/>
        <path data-topbar-usage-track="right" d="M14 3.225a9 9 0 0 1 0 17.55" hidden/>
        <path data-topbar-usage-fill="full" d="M12 3a9 9 0 1 1 0 18a9 9 0 1 1 0-18" pathLength="100" hidden/>
        <path data-topbar-usage-fill="left" d="M10 3.225a9 9 0 0 0 0 17.55" pathLength="100" hidden/>
        <path data-topbar-usage-fill="right" d="M14 3.225a9 9 0 0 1 0 17.55" pathLength="100" hidden/>
    </svg>
</button>
<section class="topbar-codex-usage-popover" id="topbar-codex-usage" popover="auto" aria-labelledby="topbar-codex-usage-title">
    <h2 id="topbar-codex-usage-title">Uso do Codex</h2>
    <p data-topbar-usage-summary role="status">Consultando limites do Codex…</p>
    <dl class="topbar-codex-usage-windows" data-topbar-usage-windows></dl>
</section>
