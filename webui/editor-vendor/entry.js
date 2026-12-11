import { StreamLanguage } from '@codemirror/language';
import { cssLanguage } from '@codemirror/lang-css';
import { htmlLanguage } from '@codemirror/lang-html';
import { javascriptLanguage, jsxLanguage, tsxLanguage, typescriptLanguage } from '@codemirror/lang-javascript';
import { jsonLanguage } from '@codemirror/lang-json';
import { php } from '@codemirror/lang-php';
import { pythonLanguage } from '@codemirror/lang-python';
import { StandardSQL } from '@codemirror/lang-sql';
import { yamlLanguage } from '@codemirror/lang-yaml';
import { powerShell } from '@codemirror/legacy-modes/mode/powershell';
import { shell } from '@codemirror/legacy-modes/mode/shell';
import { classHighlighter, highlightTree } from '@lezer/highlight';

const languages = new Map();
for (const [aliases, factory] of [
    ['js javascript', () => javascriptLanguage], ['jsx', () => jsxLanguage],
    ['ts typescript', () => typescriptLanguage], ['tsx', () => tsxLanguage],
    ['python py', () => pythonLanguage], ['json jsonc', () => jsonLanguage], ['sql sqlite', () => StandardSQL.language],
    ['html xml', () => htmlLanguage], ['css', () => cssLanguage], ['yaml yml', () => yamlLanguage],
    ['php', () => php({ plain: true }).language], ['sh shell bash zsh', () => StreamLanguage.define(shell)],
    ['ps ps1 pwsh powershell', () => StreamLanguage.define(powerShell)],
]) {
    let language;
    for (const alias of aliases.split(' ')) languages.set(alias, () => (language ??= factory()));
}

export function codeLanguage(name) { return languages.get(name.toLowerCase())?.() ?? null; }

export function highlightCode(text, name, style) {
    const language = codeLanguage(name);
    if (language) highlightTree(language.parser.parse(text), classHighlighter, style);
}

export { EditorState, Compartment, StateField, RangeSetBuilder } from '@codemirror/state';
export { StateEffect, EditorSelection } from '@codemirror/state';
export { Decoration, EditorView, WidgetType, keymap } from '@codemirror/view';
export { bracketMatching, indentOnInput, syntaxTree } from '@codemirror/language';
export { defaultKeymap, history, historyKeymap, indentWithTab } from '@codemirror/commands';
export { search, searchKeymap, openSearchPanel } from '@codemirror/search';
export { lineNumbers, highlightActiveLine, highlightActiveLineGutter, drawSelection } from '@codemirror/view';
export { HighlightStyle, syntaxHighlighting } from '@codemirror/language';
export { markdown, markdownLanguage } from '@codemirror/lang-markdown';
export { json } from '@codemirror/lang-json';
export { GFM } from '@lezer/markdown';
export { tags } from '@lezer/highlight';
