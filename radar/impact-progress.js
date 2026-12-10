const impactForm = document.querySelector('form[action="/impact"]');
const impactButton = impactForm.querySelector('button');
const impactProgress = document.getElementById('impact-progress');
const impactButtonLabel = impactButton.textContent;

impactForm.addEventListener('submit', (event) => {
    if (impactButton.disabled) {
        event.preventDefault();
        return;
    }
    impactButton.disabled = true;
    impactButton.textContent = 'Analisando impacto…';
    impactProgress.textContent = 'A análise pode levar alguns minutos. O Radar compara as versões da NT, busca evidências no código e cruza os achados na revisão.';
});

window.addEventListener('pageshow', () => {
    impactButton.disabled = false;
    impactButton.textContent = impactButtonLabel;
    impactProgress.textContent = '';
});
