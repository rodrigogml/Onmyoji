const glyphs = [
    'M12 2.5V5m-1.2 4.7L5 21m8.2-11.3L19 21M7.8 15.5h8.4M14.5 7.5a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0Z',
    'm12 3 8.5 4.7v8.6L12 21l-8.5-4.7V7.7L12 3Zm-8.5 4.7 8.5 4.8 8.5-4.8M12 12.5V21m-4.2-15.6 8.4 4.7',
    'M12 6c-2.5-2-5.5-2.5-9-1v14c3.5-1.5 6.5-1 9 1 2.5-2 5.5-2.5 9-1V5c-3.5-1.5-6.5-1-9 1Zm0 0v14',
    'M4 4v16h16M8 15v-3m4 3V8m4 7V5m4 10v-4',
    'm8 7-5 5 5 5m8-10 5 5-5 5m-3-12-2 14',
    'm10 3 4 0 .6 2.6 2 .9 2.2-1.4 2 3.5-2 1.8v2.2l2 1.8-2 3.5-2.2-1.4-2 .9L14 21h-4l-.6-2.6-2-.9-2.2 1.4-2-3.5 2-1.8v-2.2l-2-1.8 2-3.5 2.2 1.4 2-.9L10 3Zm5 9a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z',
    'M9 3h6m-5 0v7l-4.7 7.4A2.3 2.3 0 0 0 7.2 21h9.6a2.3 2.3 0 0 0 1.9-3.6L14 10V3M8 14h8',
    'M9 18h6m-5 3h4m1-6.5a5.5 5.5 0 1 0-6 0l.5 1.5h5l.5-1.5Z',
    'M2.5 19 9 7l5 8 3-5 4.5 9H2.5Zm4.6-8.5L9 13l1.8-2.2',
    'M9 15c-1-4.8 2-10.5 10.5-11.5C19 12 13 16 9 15Zm1.5 1.2-4 2.2.6-4.2 2-1.6m2.6 4.6L13 21l2.8-3.6V14M4 20l2-2m10-9h.1',
    'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM3 12h18m-5 0c0 5-1.8 9-4 9s-4-4-4-9 1.8-9 4-9 4 4 4 9Z',
    'M5 18C1 10 8 5 20 4c-1 11-6 16-13 14m-3 2 9-10',
    'M5 7h3l1.5-2h5L16 7h3a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V9a2 2 0 0 1 2-2Zm10 6a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z',
    'M7 7h10v10H7zM10 3v4m4-4v4M10 17v4m4-4v4M3 10h4m-4 4h4m10-4h4m-4 4h4m-10-3h2v2h-2z',
    'M18.5 10c0 4.5-6.5 11-6.5 11S5.5 14.5 5.5 10a6.5 6.5 0 1 1 13 0Zm-4 0a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0Z',
    'M11.7 14a5 5 0 1 1 2.8-4.5H21v3h-2v3h-3v-3h-2.6l-1.7 1.5Zm-4-4.5h.1',
    'M3 21h18M5 21V7l9-4v18m5 0V11h-5M8 9h3m-3 4h3m-3 4h3m5-3h1m-1 3h1',
    'M5 7h4a2.5 2.5 0 1 1 5 0h5v4a2.5 2.5 0 1 0 0 5v4h-5a2.5 2.5 0 1 0-5 0H5v-4a2.5 2.5 0 1 0 0-5V7Z',
];

export const PROJECT_ICON_COUNT = glyphs.length;
export const DEFAULT_PROJECT_ICON = 1;

export function paintProjectIcon(container, value) {
    const icon = Number.isInteger(value) && value >= 1 && value <= PROJECT_ICON_COUNT ? value : DEFAULT_PROJECT_ICON;
    if (container.firstElementChild?.dataset.projectIcon === String(icon)) return;
    const namespace = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(namespace, 'svg');
    const attributes = { width: 24, height: 24, viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor',
        'stroke-width': 1.6, 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true', focusable: 'false' };
    for (const [key, attribute] of Object.entries(attributes)) svg.setAttribute(key, attribute);
    svg.dataset.projectIcon = icon;
    const path = document.createElementNS(namespace, 'path');
    path.setAttribute('d', glyphs[icon - 1]);
    svg.append(path);
    container.replaceChildren(svg);
}
