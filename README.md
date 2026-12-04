# PDTrading
use at your own discretion, for amusement only
PAPER simulation — not real trading, not financial advice



# PDragonLabs Trading Desk

A paper-trading research desk demo, version 1.9.8. The desk starts in **PAPER** every time. An optional official **Robinhood Crypto Trading API** helper is included but stays **off** until every gate is satisfied (see below). There is no official public Robinhood stock-trading API, so stocks remain paper / ticket-export only. No wallets, and brokerage credentials are never stored in the page or in JSON exports.

This is not financial advice.

## Run locally (one command)

From this folder:

```bash
python3 server.py
```

or

```bash
node server.js
```

Then open **http://127.0.0.1:8787/** in your browser (Firefox or Chrome). Do not open `index.html` as a file (`file://`) if you want stock movers, SEC filings, or a reliable helper connection. The helper serves the desk at `/`.

If you just unzipped a new version, stop any older helper still bound to port 8787 and start it again from this folder.

Set a descriptive SEC User-Agent before using filings:

    export SEC_USER_AGENT="Your Name your.email@example.com"

or `./run.sh` (macOS/Linux) or `run.bat` (Windows). Then open [http://127.0.0.1:8787/](http://127.0.0.1:8787/).

The server binds to **127.0.0.1 only**. Override the port with `PORT=8787` or `--port 8787`.

You can also open `index.html` directly as a file. Crypto quotes can still load in the browser from Binance Vision. **Stock data needs the local server** (Yahoo Finance does not allow browser CORS).

## What the helper provides

| Path | Purpose |
| --- | --- |
| `/api/health` | Liveness |
| `/api/stocks?symbols=SPY,AAPL` | Daily stock bars (Yahoo, Nasdaq fallback) |
| `/api/crypto?symbols=BTCUSDT,ETHUSDT` | Daily crypto bars (Binance Vision) |
| `/api/candles?symbol=AAPL&interval=1d&assetClass=equity` | One symbol, chosen interval |
| `POST /api/ai` | Forwards OpenAI-compatible chat to Jan or xAI so the browser can avoid CORS |
| `POST /api/ticket` | Writes an order ticket to `./tickets/*.json` for later review — **no brokerage calls** |
| `/api/rh/status`, `/test`, `/account`, `/holdings`, `/quotes`, `/pairs` | Read-only official Robinhood Crypto API (credentials on the helper only) |
| `POST /api/rh/unlock`, `/kill`, `/dry-run`, `/orders` | Session unlock, kill switch, sign-without-send, and gated live crypto orders |

Responses are real market data or a clear JSON error. The helper never invents prices. Short in-memory caching (45s) keeps requests rate-limit friendly. API keys sent to `/api/ai` are taken from the request or from `XAI_API_KEY` / `AI_API_KEY`; they are never logged or written to disk.

`picksheet_server.py` is a compatibility shim that starts `server.py`.

## Firefox tips (if the desk feels sluggish)

- Turn on **Use recommended performance settings** (or enable hardware acceleration) in Firefox Settings → General → Performance.
- Visit `about:support` and confirm **Graphics** shows **WebRender** as active / composited.
- Disable heavy extensions on this page, or try a clean profile.
- Avoid a private window if tracking protection blocks market API calls.
- In the desk Settings, set **Performance mode** to Low or Balanced, and optionally show the FPS readout. Minimizing the top agent graphic also frees a lot of work.

## Security notes

- The helper is a localhost proxy, not a public server. Do not bind it to `0.0.0.0`.
- Do not commit `tickets/` or paste API keys into exported settings (export omits the key unless you tick the box).
- Live Robinhood crypto is off by default and is enforced on the helper, not just the UI. Private keys never enter the browser, settings JSON, or logs.
- Paper and live ledgers are kept separate so simulated P&amp;L cannot mix with live results.

## Exports

Settings, pick sheet, playlist, trade ledger, and order tickets include a title, date, time, and timezone (America/Chicago). Filenames look like `pdragon-desk-settings_2026-12-01_18-15-00.json`.


## Jan troubleshooting

Desk AI talks to [Jan](https://jan.ai) (or any OpenAI-compatible local server) through the browser or the local helper at `POST /api/ai`.

1. In Jan, start **Local API Server** and **load/start the model** you want. Fetch models in Settings, or paste the model id (an unloaded model often returns an empty or 404 reply).
2. Default base URL is `http://localhost:1337/v1`. The desk also tries the same host without `/v1` if the first request 404s.
3. If you set an API key in Jan's Local API Server settings, paste the same value in the desk. It is sent as a `Bearer` token. An empty key may come back as HTTP 401.
4. **CORS:** if you open `index.html` as a file (`file://`) or the browser blocks `localhost:1337`, enable CORS in Jan, *or* run `python3 server.py` / `node server.js` and let `/api/ai` proxy the stream. The helper now forwards SSE chunk-by-chunk (it no longer buffers the whole reply as JSON).
5. Reasoning / llama.cpp models may put the answer in `delta.reasoning_content`, `message.reasoning_content`, or `<think>…</think>` with an empty `content` field. The desk shows a collapsible **Thinking** block and still displays that text as the answer when `content` is empty.
6. If a stream finishes with a blank reply, the desk retries once without streaming. You can also turn off **Stream responses** in Settings.
7. Use **Raw response** under the Test connection box (or under a chat reply) and **Copy debug log** to see the HTTP status, useful headers, and the raw body/SSE (API keys are never included).

## Editing the ticker (watchlist)

The row of six chips (the old BASSDROP / HONKYTONK demo tokens) is a live watchlist:

- Click **+** and type a symbol (`AAPL`, `TSLA`, `SPY`, `BTC`, `ETH`, `SOL`, `DOGE`, …). Stocks and crypto are auto-detected; crypto is normalized to the USDT pair.
- **Preset** switches the row to Demo tokens, Mega-cap stocks, Top crypto, or Mixed.
- Hover a chip (or long-press) and click **×** to remove it. Drag chips to reorder.
- On the pick sheet, **To ticker** adds that row to the watchlist.
- Live chips show a **LIVE** badge, last price, and 24h (or daily) percent from real data (Yahoo via the helper for stocks, Binance Vision for crypto). Demo tokens stay a **DEMO** preset only and are never mixed in as fake live prices.
- Click a live chip to load real candles into the chart. Paper-sim trades on a live symbol use that live last price and stay labeled paper. If a quote or chart fails, the chip shows an error — the desk will not invent a price.
- Any count is allowed, with horizontal scroll when it overflows. **Max ticker chips** in Settings caps how many you can add (default 12). The list is saved in the browser and included in settings export/import and in Desk AI's desk-context snapshot.

## Editing agents

Every node in the hub-and-spoke graphic is an agent with its own parameters (enabled, name, role, optional model/provider override, and type-specific thresholds). Click a node, or use **Settings → Agents**, to edit them. Changes apply live and are saved in the browser.

- **Save**, **Reset to defaults** (built-in agents only for factory values; custom agents reset type defaults), **Duplicate**, and **Delete** (with a confirm) are on the editor. Deleted built-ins can be brought back with **Restore built-ins** — that adds any missing originals and leaves your custom agents alone.
- **Add agent** creates a new custom agent from a template (scanner, whale watcher, risk, AI commentary, custom prompt, and a few others). The network layout reflows for zero, many, or mixed counts (capped at 60).
- Mechanical agents actually drive the desk: Momentum RSI/SMA periods and Volume multiples feed pick-sheet scoring; Sizer sets paper risk %, max position, and ATR stop/target multiples; Coin Picker's score cutoff dims rows below the cut; Whale Exit marks rows when sold % clears the threshold; Fresh Scout's refresh interval schedules the pick sheet; Executor can be turned off to pause paper fills. Desk AI uses a commentary agent's prompt/model/temperature when that agent is enabled. Live / Robinhood execution stays disabled.
- Agent lists are stored in settings (`localStorage`) and included in the main settings JSON export (title, date, time, `exportedAt`, America/Chicago). You can also **Export all agents** or **Export this agent** to `pdragon-agents-YYYY-MM-DD_HH-MM-SS.json` (or `pdragon-agent-…`). Each agent stores `createdAt` and `updatedAt`. Import validates the file, merges by id, and never writes API keys (agent exports never include them).

## Playlist

The vertical playlist beside the chart is fully editable and saved in the browser.

- On the **pick sheet**, every stock and crypto row has a **+ Playlist** button. It turns into **✓ In playlist** when that symbol is already on the chosen list; click again to remove it. Check several rows and use **Add selected**, or **Add all**. A dropdown picks which named playlist they go to (default is the active one). A toast confirms the add (“Added BTC to Core watch”).
- You can also type a symbol in the **Add symbol** box at the top of the playlist. **Add from pick sheet** (on the playlist panel) still adds the current top picks.
- Every playlist item has a always-visible **✕** remove button (not hover-only). Focus a row and press **Delete** to remove it; the toast offers **Undo**. **Clear playlist** empties the list after a confirm, also with Undo.
- Reorder with ▴ ▾ or drag; the ✎ button (or `E` when focused) edits timeframe, overlays, and notes.
- Use the playlist menu to rename, duplicate, delete, or switch among named playlists.
- **Export** writes `pdragon-playlist_YYYY-MM-DD_HH-MM-SS.json` with title, date, time, timezone (America/Chicago), and `exportedAt`. Import validates and merges. Playlists are also included in the main settings JSON and in a full desk backup.

## Robinhood Crypto API (optional, off by default)

This desk talks only to the [official Crypto Trading API](https://docs.robinhood.com/crypto/trading/) (`https://trading.robinhood.com`). It signs requests on the helper with Ed25519 (`x-api-key`, `x-timestamp`, `x-signature`) as documented: the message is `api_key + timestamp + path + METHOD + body` (body omitted if empty). The exact body bytes transmitted are signed (JSON). A unit test also checks the documented example vector, which uses Python's dict text.

**Stocks:** there is no official public Robinhood stock-trading API. Do not point this desk at unofficial endpoints. Stocks stay paper and ticket-export only.

### Setup

1. In Robinhood (web classic) open crypto account settings and create API credentials. Generate an Ed25519 key pair (see the docs; `pip install pynacl` or `cryptography`). Paste the **public** key into Robinhood and keep the **private seed** (base64) private.
2. Copy `robinhood.env.example` to `robinhood.env` (gitignored) or export environment variables. Set `RH_API_KEY` and `RH_PRIVATE_KEY_B64`. Leave `RH_LIVE_ENABLED=0` until you are sure you want live crypto orders.
3. Optional limits (enforced by the helper): `RH_MAX_NOTIONAL` (default 25), `RH_MAX_ORDERS_PER_DAY` (default 3), `RH_ALLOWED_SYMBOLS` (comma list; **empty means no live orders**), `RH_LIMIT_ONLY=1` (limit orders only).
4. Install a signer if needed: `pip install cryptography` (or PyNaCl). Node uses the built-in `crypto` module.
5. Restart `python3 server.py` or `node server.js`. The helper prints a **one-time session unlock code**. It is not stored on disk.

### Gates (all must pass before a live order is sent)

1. Helper started with `RH_LIVE_ENABLED=1` (default off).
2. Credentials present on the helper.
3. Ed25519 signer available.
4. You paste the process unlock code into Settings and it is accepted.
5. The UI **Arm live mode** switch is on (this is **not** saved across restarts).
6. You type the phrase `ENABLE LIVE`.
7. Symbol is in `RH_ALLOWED_SYMBOLS`, notional and daily caps allow it, and the default is a limit order when `RH_LIMIT_ONLY=1`.
8. A per-order dialog shows the full payload; you tick the box and confirm. The helper also requires `confirmOrder: true`.

Read-only actions (test connection, account, holdings, buying power, quotes, trading pairs) work when credentials are present, even if live is off. **Dry-run** builds and signs a request and returns it **without sending**. The **kill switch** (button or Shift+K) disables live immediately and does **not** cancel open orders unless you ask.

Settings JSON may include non-secret Robinhood *preferences* (symbol reminders, preferred caps). It never includes keys, and it never restores “live enabled”.

### Risks

Live crypto orders can lose real money. Keys in `robinhood.env` are as sensitive as a withdrawal key. The helper binds to localhost; do not expose it. This is not financial advice. Use of the API is subject to Robinhood's agreements.




## What’s new in 1.9.8

- The ticker **Preset** menu (and the + add-symbol popover) opens in a top-level layer above the candle chart, so it is no longer hidden behind the candlesticks. You can **Save** the current watchlist as a named preset, then apply, rename, or delete it, and export or import presets as a dated JSON file (same title / date / time pattern as other desk exports). Built-in presets (Demo tokens, Mega-cap stocks, Top crypto, Mixed) still work.

## What’s new in 1.9.7

- The desk uses a visible **whole-window scrollbar** whenever the layout is taller than the browser frame, so Exit signals, Spot trades, and the rest of the bottom row are always reachable. Extra padding keeps the last panel off the bottom edge. **Fit to window** still locks the desk to the viewport (panels scroll internally; the desk can still scroll inside the frame if something does not fit).

## What’s new in 1.9.6

- **+ Add symbol** is pinned at the top of the Playlist panel (not inside the scrolling list), with autocomplete from the pick sheet, movers, and watchlist. The chart header has **+ Add to playlist**. Pick, mover, and position rows keep **+ Playlist** (a + icon stays next to the symbol; the Playlist column cannot be hidden). Narrow rows also keep it in the ⋯ menu.
- The two windows under the candles — **Exit signals** (Whale Sell Control) and **Spot trades** — can sit at the right end of the candle chart. Header switch: Under chart, Right of candles (stacked), Right of candles (tabs), or **All panels in right sidebar (tabs)** (Exits, Trades, Movers, Positions). Each of those two panels has **⇥ Dock right** / **⇩ Dock below**. Movers and Positions keep their independent 1.9.5 dock mode. The chart takes the freed vertical (and, when they had been beside it, horizontal) space. Below about 900px the desk falls back to under the chart.
- Exit signals and Spot trades are resizable (labeled bars, S / M / L, Expand, Float), with scroll areas and sticky headers. The trade feed can show 50, 100, or 200 rows and has symbol, buy/sell, and size filters. Exit signals have a filter, an Exits-only toggle, and a count badge. Rows are marked **SIM** (demo fills), **PAPER** (manual ledger tags), or **LIVE** (off by default).
- The candle chart has a **time axis** (America/Chicago, with a CT label), a price axis with a live last-price tag, faint vertical time gridlines, and a hover/touch crosshair readout (date, time, OHLC, volume, change %). Timeframes: 1m / 5m / 15m / 1h / 4h / 1D / 1W (unsupported intervals are disabled with a tooltip). A last-candle / as-of label is shown. Wheel and drag pan and zoom the visible range; **Reset view** restores it. The demo series is labeled **SIMULATED**.
- The chart can be squeezed narrower (minimum 320px) so other windows can use the width: drag the chart/sidebar splitter, or the splitter between the chart and Exit/Trades when they sit beside it. **Compact chart** shrinks the chart to a slim column. **Panels first** gives side panels width priority. **Focus mode** gives the chart full width and collapses other windows. These choices are saved in settings and layout JSON with the date and time.

## What’s new in 1.9.5

- The pick sheet has its own labeled resize bar on its bottom edge. Movers and Positions each have a bar on their own bottom edge, plus a vertical splitter between them. The previous handle sat under the pick sheet but resized the Movers/Positions row; that ambiguous bar is removed. Hover or drag highlights the panel and shows the height in pixels. Double-click (or Enter) resets. S / M / L presets are on each panel. Sizes are saved in settings and in layout JSON.
- **Dock right:** Movers and Positions can move from under the pick sheet to a sidebar at the right end of the candle chart. Header switch: Bottom row, Right sidebar (stacked), or Right sidebar (tabs). The Movers panel also has **⇥ Dock right** / **⇩ Dock bottom**. A splitter resizes the sidebar; the chart reflows with ResizeObserver. Below about 900px the desk falls back to the bottom row. A live last-price tag can appear on the right edge of the chart.

## What’s new in 1.9.4

- Research (opened from the pick sheet, movers, or playlist) and every other overlay now use a solid opaque background (`#100e0c`, with `var(--overlay-bg, #100e0c)` fallbacks), a visible border and shadow, and a dimmed `rgba(0,0,0,.6)` backdrop. Styling does not depend on `backdrop-filter`, so Firefox and Low performance mode stay readable. Research is stacked above the Expand modal.
- Overlay windows are draggable by the title bar and resizable from edges and corners (pointer events, including touch/pen). Double-click the title to maximize or restore. A keyboard resize handle (arrow keys, Shift to shrink) is on each window. Positions and sizes are saved in settings (and therefore in backup JSON). **Reset window layout** in Settings restores defaults.
- **Float** pops Pick sheet, Movers, Positions, or Playlist into a floating window; **Dock** puts it back. Drag the splitter between Playlist and the chart (double-click to reset). **Export layout JSON** writes `pdragon-layout_YYYY-MM-DD_HH-MM-SS.json` with title, date, time, and `exportedAt`.

## What’s new in 1.9.3

- Movers and Positions now scroll in the **normal** layout, not only in Expand. The row keeps a minimum height (260px, default 320px) with its own always-visible scrollbar and sticky table headers. Position totals and Quick add stay visible above the table.
- Drag the handle above the Movers/Positions row to resize it. **Full height** gives the row more of the window. **Fit to window** (header) keeps the desk inside the viewport; turn it off and the main area can scroll vertically when the graphic, pick sheet, and tables cannot all fit.
- The same scroll-container pattern is applied to the whale table, trade feed, journal list, agents list, Research, Settings, Help, and Run check results.

## What’s new in 1.9.2

- Fixed a Firefox startup crash: `ReferenceError: on is not defined` in `wireV191`. That helper was only defined inside earlier wire functions, so v1.9.1 boot aborted and **Run check** never appeared. Wiring is now step-by-step with try/catch; a red banner appears if a single step fails.
- **▶ Run check** is in the header, in Help, and in Settings → Diagnostics. Press **D**. The report covers helper version, Yahoo, Binance, SEC, CoinGecko, localStorage, and the browser. Use **Copy report** if you want to send a snapshot.
- Playlist **Min / Expand** now retitles, keeps list scroll position, and candle charts resize with the panel (ResizeObserver) so they no longer spill off the page after you minimize or expand the playlist.
- The pick sheet, Movers, Positions, and Playlist are real scroll areas (overflow auto on both axes, visible scrollbars). The pick sheet keeps a sticky header and sticky symbol + Playlist columns. Comfortable/Compact density, a Columns chooser, and a ⋯ row-action menu for narrow widths are saved in settings. **Expand** opens a full-window view of Pick sheet, Movers, Positions, Playlist, or Research (Esc to close), so you do not have to resize the page to scroll a table.

## What’s new in 1.9.1

- **Settings load (Firefox):** saved settings with a watchlist could throw `ReferenceError: can't access lexical declaration 'CRYPTO_SET' before initialization` during startup. The desk then fell back to defaults, so Add position and Movers looked like they did nothing after a reload. `CRYPTO_SET` and related constants are now declared before settings load, and a failed section no longer aborts the rest. A banner appears if something still fails.
- **Positions:** Add position opens a clear form (date and time default to now in America/Chicago), inline errors on fields, a toast, and the new row is highlighted and scrolled into view. There is a Quick add row and an empty-state card: “No positions yet — click + Add position.” Header **Positions** jumps to the panel.
- **Movers:** the panel always shows a status (Loading…, Live · N rows · updated time, helper not running, helper out of date, Yahoo error, last session). Stock movers still need the current helper. Crypto movers can load directly from Binance without it. Header **Movers** jumps to the panel. **Run check** in the status bar tests helper, version, Yahoo, Binance, SEC, and CoinGecko.

## Research (Google Finance, SEC EDGAR, and more)

Every pick-sheet row, playlist item, and mover has a **Research** button. It opens a drawer with:

- **Quick links** (no API needed): Google Finance (with NASDAQ/NYSE when known, otherwise the Google Finance search URL; crypto uses `BTC-USD`), SEC EDGAR company search, Yahoo Finance, TradingView, and Finviz for stocks; CoinGecko, CoinMarketCap, DefiLlama, and Binance for crypto. Links open in a new tab with `rel="noopener"`. You can add, remove, and reorder URL templates in Settings (`{TICKER}` and `{EXCHANGE}`). These templates are saved in the settings JSON with the date and time.
- **SEC EDGAR data** (stocks, through the local helper only — `data.sec.gov` does not allow browser CORS): recent filings and key financials from the official APIs at `https://www.sec.gov/files/company_tickers.json`, `https://data.sec.gov/submissions/CIK##########.json`, and `https://data.sec.gov/api/xbrl/companyfacts/CIK##########.json`. Crypto and unknown tickers show a clear “no SEC filings” state. If the helper is not running, the drawer explains that.
- **CoinGecko basics** for crypto (market cap, rank, 24h volume, ATH) via `/api/crypto-info`. If CoinGecko rate-limits the helper, you still have the links.
- **Research notes** per symbol, saved with `updatedAt`, included in settings, full backups, and playlist exports. **Add to journal** copies a note into the trade journal.

Set a descriptive User-Agent before heavy use:

    export SEC_USER_AGENT="Your Name your.email@example.com"

The default is `PDragonLabsTradingDesk/1.9 (set SEC_USER_AGENT in env)`. The SEC requires this header and caps clients at 10 requests per second; the helper caches responses for 15 minutes and throttles. A small **SEC** / **8-K** badge appears on a pick after you have opened Research for that symbol (not pre-fetched, to respect rate limits).

## Movers

The **Movers** panel shows Top Gainers, Top Losers, and Most Active for stocks, crypto, or both. Stock lists come from Yahoo’s public predefined screeners (`day_gainers`, `day_losers`, `most_actives`) on a **1D** window. If that screener is blocked, the helper can fall back to ranking your pick-sheet universe and will say so — it will not invent prices. Crypto lists come from Binance Vision (`/api/v3/ticker/24hr`, plus rolling `windowSize` 1h / 7d), USDT pairs only, excluding leveraged tokens (UP/DOWN/BULL/BEAR). Each row has + Playlist, Research, Chart, Paper, **Score it** (runs the mechanical pick-sheet score), and Add position.

Filters (min price, min volume) and the refresh interval are saved in the settings JSON. Refresh pauses when the tab is hidden or the panel is minimized (default 120s, no tight polling). **Add top N to playlist** is on the toolbar. Optional **Movers signal weight** on the Volume Spike and Trend agents (default 0 / off) can add a few points to a pick-sheet score when that symbol is in the current movers list.

## My positions (manual)

**My positions** is a manual lot book: symbol, bought-in date and optional time, shares or units (fractions allowed), entry price, fees, optional stop/target, notes, tags, and open/closed with exit date and price. The table shows live last price when the helper can fetch it, market value, cost basis, unrealized or realized P&amp;L, days held, portfolio totals, allocation, and best/worst. Crossing a stop or target shows a visual flag only (no orders). Edit or delete with Undo. Add from a pick, playlist, mover, or the Research drawer (pre-filled with the current price and the pick’s entry/stop/target).

Import a broker-style CSV (you map columns) or export CSV / a timestamped `pdragon-positions_YYYY-MM-DD_HH-MM-SS.json` (title, date, time, `exportedAt`, timezone). Positions live in this browser, in the settings JSON, and in a full backup. This ledger is **not** the paper-simulation feed and **not** Robinhood. If a read-only Robinhood connection is configured, those holdings can appear under the table, clearly labeled “Robinhood (read-only).” Held symbols get a **Held** badge on the pick sheet and playlist.

## Backup, help, and shortcuts

- **Backup all state** writes `pdragon-desk-backup_YYYY-MM-DD_HH-MM-SS.json` (settings, agents, playlists, watchlist, paper ledger, picks snapshot, journal). Restore from Settings. Type `RESET DESK` to clear this browser's desk data.
- First-run onboarding appears once. Press `?` for help, `S` for Settings, `A` for Desk AI, `H` to minimize the graphic, `Esc` to close panels, `Shift+K` for the kill switch (ignored while typing in a field).
- A health strip under the banner shows paper/live, helper, and Robinhood status. The trades panel has a paper trade journal.

## Troubleshooting

- **Stocks say they need the helper:** open the desk through `http://127.0.0.1:8787/` after starting a server.
- **Jan Desk AI is blank:** see Jan troubleshooting above (CORS, started model, Bearer key, Raw response, stream fallback).
- **Robinhood test fails:** check that `robinhood.env` is in the desk folder, the helper was restarted, the signer package is installed, and the clock is accurate (signatures expire after 30 seconds). The status box never shows your private key.
- **Live order blocked:** read the gate list in Settings — usually `RH_LIVE_ENABLED` is still 0, the unlock code was not accepted, the phrase is wrong, or `RH_ALLOWED_SYMBOLS` is empty.
- **Firefox feels heavy:** Performance mode Low, minimize the top graphic, confirm hardware acceleration (see Firefox tips).
- **I don't see + Playlist on the pick sheet:** refresh the sheet so rows load (stocks need the local helper). The button is on each row, to the left of Chart. If it already says ✓ In playlist, that symbol is on the playlist chosen in “Add to”.
- **I can't find the remove control:** each playlist item has a rose **✕** on the right, always visible. Focus the item and press Delete; a toast offers Undo.
- **SEC filings fail or 403:** set `SEC_USER_AGENT` to your name and contact email, restart the helper, and wait a minute (15-minute cache, 10 req/s cap). Crypto symbols correctly show “no SEC filings.”
- **Movers empty or confusing:** click **Run check**. Stock movers need the *current* helper (`python3 server.py` from this folder, then open http://127.0.0.1:8787/). An older helper on port 8787 will 404 `/api/movers` — restart it. Crypto movers can load from Binance even without the helper; the panel will say so. If Yahoo is blocked, the banner says that instead of staying blank.
- **Add position did nothing:** in 1.9.0 Firefox could fail to load saved settings (see above). Update to 1.9.1, restart the helper, and hard-refresh. The form now shows field errors and a toast when a row is saved.
- **Opened as a file:** a banner asks you to use http://127.0.0.1:8787/ instead of `file://`.
- **To report an error:** click **▶ Run check** in the header (or press D) and use **Copy report**. Paste that snapshot along with any console text.
- **Run check is missing:** hard-refresh after updating to 1.9.2, and confirm you restarted the helper from this folder. In 1.9.1 a startup crash could hide the button.
- Run `./test.sh` for a local smoke test of both helpers, signature vectors, SEC/movers parsers, and Robinhood *mocks* (no calls to Robinhood).
