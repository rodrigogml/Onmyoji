const ports = {imap: [993, 143], pop3: [995, 110], smtp: [465, 587]};

function updateConnection(group, change = false) {
    const protocol = group.querySelector('[data-mcp-email-protocol]').value;
    const fields = group.querySelector('[data-mcp-email-endpoint]');
    const security = group.querySelector('[data-mcp-email-security]').value;
    const port = group.querySelector('[data-mcp-email-port]');
    const suggestedPort = protocol ? String(ports[protocol][security === 'starttls' ? 1 : 0]) : '';
    if (change && suggestedPort && port.value === group.dataset.mcpEmailSuggestedPort) {
        port.value = '';
    }
    fields.hidden = fields.disabled = protocol === '';
    port.placeholder = suggestedPort;
    if (suggestedPort) group.dataset.mcpEmailSuggestedPort = suggestedPort;
}

document.addEventListener('change', ({target}) => {
    if (target.matches('[data-mcp-email-protocol], [data-mcp-email-security]')) {
        updateConnection(target.closest('[data-mcp-email-connection]'), true);
    }
});

document.addEventListener('click', ({target}) => {
    const trigger = target.closest('[data-portal-show-dialog^="mcp-email-"]');
    if (trigger) {
        document.getElementById(trigger.dataset.portalShowDialog)?.querySelectorAll('[data-mcp-email-connection]')
            .forEach((group) => updateConnection(group));
    }
});
