# Experimental desktop launcher

This launcher expects the Linux TradingView desktop app under `/usr/lib/tradingview`. Enable the Noctalia exports for ACMTerminal and Kitty before use. Run `./launch` from this directory, or copy `tradingview-noctalia.desktop` to `~/.local/share/applications/` and replace its example executable path with the absolute path to `launch` in your checkout.

Quit every TradingView window and the application completely, then open **TradingView (Noctalia)** from the application menu. The standard TradingView entry is untouched and starts the unmodified app. A running unmodified instance can take over a new launch, so it must be closed before testing this launcher.

The launcher rebuilds a private cache copy from the installed app and installs a hook in that copy. It reads the current Noctalia-generated acmterminal and kitty palette files and updates eligible TradingView chart pages every five seconds without a debugging port or a palette HTTP service. It uses an internal, unsupported chart collection; TradingView updates can break it. Custom chart settings may be saved or synced by TradingView. The CSS variables and the chart overrides require live verification. The private copy rebuilds each launch, including after an app update.

To remove: quit the app, delete `~/.local/share/applications/tradingview-noctalia.desktop` and `~/.cache/noctalia-tradingview`, then use the normal TradingView entry. Chart appearance changes already saved to a layout may need to be restored in TradingView.
