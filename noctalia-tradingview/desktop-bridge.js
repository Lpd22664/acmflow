function applyNoctalia(p) {
  const collection = window._exposed_chartWidgetCollection;
  if (!collection || typeof collection.applyOverrides !== 'function') return false;
  const chartCount = typeof collection.getAll === 'function' ? collection.getAll().length : 0;
  const key = JSON.stringify([p, chartCount]);
  if (window.__noctaliaPaletteApplied === key) return true;
  const style = document.getElementById('noctalia-tradingview') || document.createElement('style');
  style.id = 'noctalia-tradingview';
  style.textContent = `:root { --tv-color-platform-background: ${p.background}; --tv-color-pane-background: ${p.surface}; --tv-color-toolbar-button-text: ${p.text}; --tv-color-toolbar-button-text-hover: ${p.accent}; }`;
  if (!style.isConnected) document.head.appendChild(style);
  collection.applyOverrides({
    'paneProperties.backgroundType': 'solid',
    'paneProperties.background': p.background,
    'scalesProperties.textColor': p.text,
    'mainSeriesProperties.candleStyle.upColor': p.accent,
    'mainSeriesProperties.candleStyle.downColor': p.down,
    'mainSeriesProperties.candleStyle.borderUpColor': p.accent,
    'mainSeriesProperties.candleStyle.borderDownColor': p.down,
    'mainSeriesProperties.candleStyle.wickUpColor': p.accent,
    'mainSeriesProperties.candleStyle.wickDownColor': p.down,
    'mainSeriesProperties.barStyle.upColor': p.accent,
    'mainSeriesProperties.barStyle.downColor': p.down
  });
  window.__noctaliaPaletteApplied = key;
  return true;
}
