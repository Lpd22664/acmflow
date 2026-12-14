'use strict';
// Loaded by the private copy of TradingView's main process, never by websites.
const { app } = require('electron');
const fs = require('fs');
const path = require('path');
const palettePath = path.join(app.getPath('home'), '.var/app/io.github.lpd22664.acmterminal/config/io.github.lpd22664.acmterminal/theme.json');
const kittyPath = path.join(app.getPath('home'), '.config/kitty/themes/noctalia.conf');
const bridgePath = path.join(__dirname, 'desktop-bridge.js');
const script = fs.readFileSync(bridgePath, 'utf8');
const validColor = s => typeof s === 'string' && /^#[\da-f]{6}$/i.test(s);
function palette() {
  const colors = JSON.parse(fs.readFileSync(palettePath, 'utf8')).colors;
  const kitty = fs.readFileSync(kittyPath, 'utf8');
  const down = /^color1\s+(#[\da-f]{6})\s*$/im.exec(kitty)?.[1];
  const result = { ...colors, down };
  if (!['background', 'surface', 'text', 'accent', 'down'].every(k => validColor(result[k]))) throw Error('Invalid Noctalia palette');
  return result;
}
function eligible(url) {
  try { const u = new URL(url); return u.protocol === 'https:' && (u.hostname === 'tradingview.com' || u.hostname.endsWith('.tradingview.com')) && u.pathname.startsWith('/chart/'); } catch { return false; }
}
function update(contents) {
  if (contents.isDestroyed() || !eligible(contents.getURL())) return;
  try {
    const colors = palette();
    contents.executeJavaScript(`(${script})(${JSON.stringify(colors)})`).catch(() => {});
  } catch (e) { console.error('[Noctalia]', e.message); }
}
app.on('web-contents-created', (_event, contents) => {
  const updatePage = () => update(contents);
  contents.on('did-finish-load', updatePage);
  const timer = setInterval(updatePage, 5000);
  contents.once('destroyed', () => clearInterval(timer));
});
