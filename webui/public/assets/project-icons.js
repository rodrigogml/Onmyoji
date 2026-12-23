// Os índices persistem nos projetos. Os símbolos desta coleção são reservados a projetos.
const glyphs = [
    'M3.5 4v16.5h17L3.5 4Zm4 9v3.5H11L7.5 13Zm-1.5 6v1.5m8-1.5v1.5m3-1.5v1.5',
    'm12 3 4 2.3V10l-4 2.3L8 10V5.3L12 3Zm0 9.3v4.6L8 19.2l-4-2.3v-4.6L8 10m8 0 4 2.3v4.6l-4 2.3-4-2.3',
    'M12 6c-2.5-2-5.5-2.5-9-1v14c3.5-1.5 6.5-1 9 1 2.5-2 5.5-2.5 9-1V5c-3.5-1.5-6.5-1-9 1Zm0 0v14',
    'M4 4v16h16M8 15v-3m4 3V8m4 7V5m4 10v-4',
    'M13 3c1 4 .4 6.2 3.4 8.4.1-1.3.7-2 1.3-2.6 2.1 2.9 3 5.2 1.8 8.4A7.8 7.8 0 0 1 4.4 15c.1-3 1.6-5.4 3.8-7.1-.2 2.3.4 3.5 1.6 4.2C9.1 8.1 11.5 5 13 3Zm.2 11c.2 2-2.3 2.4-2.3 4.5 0 1.3.9 2.5 2.6 2.5',
    'M4 5l4 2a8 8 0 0 1 8 0l4-2v9a8 8 0 0 1-16 0V5Zm7 7-2-2-2 2 2 2 2-2Zm6 0-2-2-2 2 2 2 2-2Zm-7 5 2 2 2-2',
    'm9 4 2-2 4.5 4.5-2 2L9 4Zm2.7 3-2.2 2.2 1.8 1.8 2.2-2.2m2.4.2a5 5 0 0 1-2.8 9H9m-4 3h15m-10-3v3m-5-7h8',
    'M9 18h6m-5 3h4m1-6.5a5.5 5.5 0 1 0-6 0l.5 1.5h5l.5-1.5Z',
    'M2.5 19 9 7l5 8 3-5 4.5 9H2.5Zm4.6-8.5L9 13l1.8-2.2',
    'M9 15c-1-4.8 2-10.5 10.5-11.5C19 12 13 16 9 15Zm1.5 1.2-4 2.2.6-4.2 2-1.6m2.6 4.6L13 21l2.8-3.6V14M4 20l2-2m10-9h.1',
    'M18 12a6 6 0 1 0-12 0 6 6 0 0 0 12 0ZM6 10C2 13 1.7 16.4 4 17c2.4.8 7.5-1.1 12.4-4.4 4.2-2.9 6.1-5.5 5-6.6-.8-.8-2.8-.4-5.2.6',
    'M5 18C1 10 8 5 20 4c-1 11-6 16-13 14m-3 2 9-10',
    'M5 7h3l1.5-2h5L16 7h3a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V9a2 2 0 0 1 2-2Zm10 6a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z',
    'M7 7h10v10H7zM10 3v4m4-4v4M10 17v4m4-4v4M3 10h4m-4 4h4m10-4h4m-4 4h4m-10-3h2v2h-2z',
    'M18.5 10c0 4.5-6.5 11-6.5 11S5.5 14.5 5.5 10a6.5 6.5 0 1 1 13 0Zm-4 0a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0Z',
    'M4 4h4v9a4 4 0 0 0 8 0V4h4v9a8 8 0 0 1-16 0V4Zm0 4h4m8 0h4',
    'M3 21h18M5 21V7l9-4v18m5 0V11h-5M8 9h3m-3 4h3m-3 4h3m5-3h1m-1 3h1',
    'M5 7h4a2.5 2.5 0 1 1 5 0h5v4a2.5 2.5 0 1 0 0 5v4h-5a2.5 2.5 0 1 0-5 0H5v-4a2.5 2.5 0 1 0 0-5V7Z',
    'M12 3v12m0-12-7 12h7m2-8 5 8h-5M3 17h18l-3 4H6l-3-4Z',
    'M5 21h14m-9 0V7a2 2 0 0 1 4 0v6h2V9a1.5 1.5 0 0 1 3 0v5a2 2 0 0 1-2 2h-3v5m-4-7H7a2 2 0 0 1-2-2V8a1.5 1.5 0 0 1 3 0v3h2',
    'M4 8h12v7a4 4 0 0 1-4 4H8a4 4 0 0 1-4-4V8Zm12 1h2a2.5 2.5 0 0 1 0 5h-2M3 21h16M8 5c-1-1-.8-2 .1-3m4 3c-1-1-.8-2 .1-3',
    'm12 2 8 7-8 8-8-8 8-7Zm0 0v15M4 9h16m-8 8c0 2.5 3.5 1 3.5 4m-2-2-2 2m2-2 2-.5',
    'M9 16a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0Zm13 0a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0ZM5.5 16l4-7 4 7h5l-4-10H12M8 8h4',
    'M3 12a9 9 0 0 1 18 0H3Zm4 0c0-5 2.5-9 5-9s5 4 5 9m-5 0v7a2 2 0 0 0 4 0',
    'M3 18h18M5 18V9m14 9V9M2 10c5 0 6 4 10 4s5-4 10-4M9 13v5m6-5v5m-8 2v1m10-1v1',
    'M3 12c2.8-4.2 8.8-5.5 13-2l5-3v10l-5-3c-4.2 3.5-10.2 2.2-13-2Zm4.5 0h.1',
    'M4 15v-3a8 8 0 0 1 16 0v3M4 13h2a2 2 0 0 1 2 2v3a2 2 0 0 1-2 2H4a1 1 0 0 1-1-1v-5a1 1 0 0 1 1-1Zm16 0h-2a2 2 0 0 0-2 2v3a2 2 0 0 0 2 2h2a1 1 0 0 0 1-1v-5a1 1 0 0 0-1-1Z',
    'M12 3c4 0 7 2.6 7 6 0 3.2-2.4 5.5-4.5 8h-5C7.4 14.5 5 12.2 5 9c0-3.4 3-6 7-6Zm0 0c-2 1.2-3.5 3.6-3.5 6 0 2.8 1.7 5.5 3.5 8 1.8-2.5 3.5-5.2 3.5-8 0-2.4-1.5-4.8-3.5-6Zm-2.5 16h5l-.5 2h-4l-.5-2Z',
    'M12 4c-2 3-5 5-9 7m9-7c2 3 5 5 9 7m-9-1v10m0-6h6m-11 0v6M4 20h16',
    'M5 2h14v14H5zM9 7v1m6-1v1m-5 3q2 2 4 0M9 16v2l-2 2v2h10v-2l-2-2v-2',
    'M6.5 13.5C6.3 10.7 5.4 8.9 4.1 9.8 4 5.4 7.7 4.5 9.5 7.9c.5-1.7 1.3-2.5 2.5-3.2 1.2.7 2 1.5 2.5 3.2 1.8-3.4 5.5-2.5 5.4 1.9-1.3-.9-2.2.9-2.4 3.7Z'
        + 'M6.5 13.5v2a5.5 5.5 0 0 0 11 0v-2M9.5 15.8h.1m4.8 0h.1M10.5 18q1.5 1.4 3 0'
        + 'M13.3 3.4a1.3 1.3 0 1 1-2.6 0 1.3 1.3 0 1 1 2.6 0ZM4.4 10.7a1.3 1.3 0 1 1-2.6 0 1.3 1.3 0 1 1 2.6 0Zm17.8 0a1.3 1.3 0 1 1-2.6 0 1.3 1.3 0 1 1 2.6 0Z',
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
