# Noctalia TradingView

See [desktop launcher setup](DESKTOP.md) for the desktop integration. The steps below describe the original manual prototype.

This is an experimental, manual prototype. It does not modify the installed TradingView app or launch on login. It serves the Noctalia-generated acmterminal palette already configured on this machine over loopback and polls it from a JavaScript snippet.

1. Run `python3 palette.py` from this directory and keep it open. Stop it with Ctrl+C.
2. Open a TradingView chart's developer console, if the desktop application makes one available, and paste the contents of `bridge.js`. Only paste code you have reviewed. Developer consoles are powerful and can access your account.
3. Inspect `window.noctaliaTradingView.status`. `no compatible window.tvWidget found` means the chart was not themed. CSS variable names and developer-console availability have not been verified on this desktop app. Browser security may block a local HTTP request from an HTTPS page.
4. Run `noctaliaTradingView.stop()` to remove the injected UI CSS and stop polling. This cannot undo chart overrides already applied by TradingView; save or duplicate the chart layout before testing. Close the terminal to stop the palette server.

The palette endpoint exposes only four non-sensitive hex colours, listens on 127.0.0.1, and grants CORS access only to TradingView origins. It does not provide files or accept writes. The prototype uses a fixed red for falling prices for legibility; it does not yet follow Noctalia for that colour. It only detects the conventional `window.tvWidget` API, which is not established to exist in TradingView Desktop. Chart overrides may be saved or synced by TradingView. No automatic startup or live app injection is installed.
