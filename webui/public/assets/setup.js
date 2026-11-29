const progress = document.querySelector('[data-setup-progress]');
const card = document.querySelector('.setup-card');
const submitButtons = document.querySelectorAll('.setup-main button[type="submit"]');
let busy = false;

document.addEventListener('submit', (event) => {
    if (busy) {
        event.preventDefault();
        return;
    }

    if (!['catalog', 'complete'].includes(event.submitter?.value)) {
        return;
    }

    busy = true;
    progress.textContent = event.target.dataset.progress;
    progress.hidden = false;
    card.setAttribute('aria-busy', 'true');
    setTimeout(() => {
        submitButtons.forEach((button) => { button.disabled = true; });
    }, 0);
});

window.addEventListener('pageshow', () => {
    busy = false;
    progress.hidden = true;
    card.removeAttribute('aria-busy');
    submitButtons.forEach((button) => { button.disabled = false; });
});
