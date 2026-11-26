import fs from 'node:fs/promises';
import { FileBlob, SpreadsheetFile } from '@oai/artifact-tool';

const [template, input, output, preview] = process.argv.slice(2);
const data = JSON.parse(await fs.readFile(input, 'utf8'));
const workbook = await SpreadsheetFile.importXlsx(await FileBlob.load(template));
const sheet = workbook.worksheets.getItemAt(0);
// Keep the template's nine headers and font; size columns for usable IP/name text.
for (const [column, width] of Object.entries({A:22,B:22,C:18,D:22,E:22,F:30,G:24,H:45,I:18})) {
  sheet.getRange(`${column}:${column}`).format.columnWidth = width;
}
sheet.getRange('A1:I1').format.wrapText = true;
sheet.getRange('A1:I1').format.rowHeight = 30;
const literal = value => String(value || '').startsWith('=') ? "'" + value : String(value || '');
const rows = data.assets.map(a => [a.ip, a.mappedIp, a.type, a.model, a.vendor, a.domain, a.location, data.name, a.owner].map(literal));
if (rows.length) {
  const range = sheet.getRange(`A2:I${rows.length + 1}`);
  range.setNumberFormat('@');
  range.values = rows;
  range.format.wrapText = true;
  range.format.autofitRows();
}
await workbook.recalculate();
if (preview) {
  console.log((await workbook.inspect({kind:'region',sheetId:sheet.name,range:'A1:I3',maxChars:2500})).ndjson);
  const image = await workbook.render({sheetName:sheet.name,range:'A1:I3',scale:1,format:'png'});
  await fs.writeFile(preview, new Uint8Array(await image.arrayBuffer()));
}
await (await SpreadsheetFile.exportXlsx(workbook)).save(output);
