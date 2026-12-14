/* Prototype. Paste in the TradingView chart's own developer console. */
(() => {
  if (window.noctaliaTradingView) window.noctaliaTradingView.stop();
  let previous = '', timer, style;
  const status = { chart: 'not checked', ui: 'not applied', error: null };
  const overrides = p => ({
    'paneProperties.backgroundType': 'solid',
    'paneProperties.background': p.background,
    'scalesProperties.textColor': p.text,
    'mainSeriesProperties.candleStyle.upColor': p.accent,
    'mainSeriesProperties.candleStyle.downColor': '#ffb4ab',
    'mainSeriesProperties.candleStyle.borderUpColor': p.accent,
    'mainSeriesProperties.candleStyle.borderDownColor': '#ffb4ab',
    'mainSeriesProperties.candleStyle.wickUpColor': p.accent,
    'mainSeriesProperties.candleStyle.wickDownColor': '#ffb4ab',
    'mainSeriesProperties.barStyle.upColor': p.accent,
    'mainSeriesProperties.barStyle.downColor': '#ffb4ab'
  });
  async function refresh() {
    try {
      const response = await fetch('http://127.0.0.1:18765/palette', {cache: 'no-store'});
      if (!response.ok) throw new Error(`Palette HTTP ${response.status}`);
      const p = await response.json();
      if (JSON.stringify(p) === previous) return;
      if (!style) { style = document.createElement('style'); style.id = 'noctalia-tradingview'; document.head.appendChild(style); }
      style.textContent = `:root { --tv-color-platform-background: ${p.background}; --tv-color-pane-background: ${p.surface}; --tv-color-toolbar-button-text: ${p.text}; --tv-color-toolbar-button-text-hover: ${p.accent}; }`;
      status.ui = 'CSS variables installed; effect depends on TradingView version';
      // Advanced Charts' public widget API, if the desktop page actually exposes it.
      const widget = window.tvWidget;
      if (widget && typeof widget.applyOverrides === 'function') {
        widget.applyOverrides(overrides(p));
        status.chart = 'overrides sent to window.tvWidget';
      } else status.chart = 'no compatible window.tvWidget found';
      previous = JSON.stringify(p);
      status.error = null;
      console.info('[Noctalia TradingView]', status);
    } catch (e) { status.error = String(e); console.warn('[Noctalia TradingView]', status.error); }
  }
  window.noctaliaTradingView = { status, refresh: () => { previous = ''; return refresh(); }, stop: () => { clearInterval(timer); style?.remove(); delete window.noctaliaTradingView; } };
  refresh();
  timer = setInterval(refresh, 5000);
})();
