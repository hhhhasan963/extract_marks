// يثبّت إصدارات package.json على ما هو مثبّت فعلاً في node_modules (بصيغة ^x.y.z) دون اتصال بالإنترنت.
// الاستعمال (بعد npm install ونجاح البناء): cd frontend && npm run pin
import {readFileSync, writeFileSync, existsSync} from 'node:fs';
const pkg = JSON.parse(readFileSync('package.json', 'utf8'));
let changed = 0;
for (const group of ['dependencies', 'devDependencies']) {
  for (const name of Object.keys(pkg[group] || {})) {
    const file = `node_modules/${name}/package.json`;
    if (!existsSync(file)) { console.error(`تخطّي ${name}: غير مثبّت في node_modules (شغّل npm install أولاً)`); continue; }
    const version = JSON.parse(readFileSync(file, 'utf8')).version;
    if (pkg[group][name] !== `^${version}`) { pkg[group][name] = `^${version}`; changed++; }
    console.log(`${name} ^${version}`);
  }
}
writeFileSync('package.json', JSON.stringify(pkg, null, 2) + '\n');
console.log(changed ? `تم تثبيت ${changed} إصدار. احتفظ بـpackage-lock.json بجانبه.` : 'لا تغيير: الإصدارات مثبّتة مسبقاً.');
