import { build } from 'esbuild';
import { readdir, readFile, writeFile } from 'node:fs/promises';
import { join } from 'node:path';

const options = {
    format: 'esm',
    bundle: true,
    minify: true,
    target: ['es2022'],
    legalComments: 'none',
    metafile: true,
};
const bundles = await Promise.all([
    build({ ...options, entryPoints: ['entry.js'], outfile: 'skills-code-editor.js',
        banner: { js: '/* CodeMirror 6 and dependencies. See webui/licenses/skills-code-editor.txt. */' } }),
    build({ ...options, entryPoints: ['yaml-entry.js'], outfile: 'skills-yaml.js',
        banner: { js: '/* YAML. See webui/licenses/skills-code-editor.txt. */' } }),
]);

const packages = new Set();
for (const bundle of bundles) {
    for (const file of Object.keys(bundle.metafile.inputs)) {
        const parts = file.split('/');
        const lastModules = parts.lastIndexOf('node_modules');
        if (lastModules < 0) continue;
        const depth = parts[lastModules + 1].startsWith('@') ? 3 : 2;
        packages.add(join(...parts.slice(0, lastModules + depth)));
    }
}

const notices = [];
for (const folder of [...packages].sort()) {
    const manifest = JSON.parse(await readFile(join(folder, 'package.json'), 'utf-8'));
    const licenses = (await readdir(folder)).filter((name) => /^(?:licen[cs]e|copying|notice)(?:\.|$)/i.test(name));
    if (licenses.length === 0) throw new Error(`Missing license file for ${manifest.name}`);
    for (const name of licenses.sort()) {
        const license = (await readFile(join(folder, name), 'utf-8')).trim();
        notices.push(`${manifest.name} ${manifest.version} (${name}, ${manifest.license})\n\n${license}`);
    }
}
await writeFile('skills-code-editor.txt', `${notices.join('\n\n-----\n\n')}\n`);
