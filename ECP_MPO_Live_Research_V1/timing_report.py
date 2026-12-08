"""Self-contained report for the timing study. All tables render without JavaScript."""

from html import escape

from timing_analysis import METHODS


def money(value):
    return f"{'−' if value < 0 else ''}${abs(value):,.2f}"


def gap(value):
    return f"+{money(value)}" if value > 0 else money(value)


def table(headers, rows, label):
    if not rows:
        return '<p class="empty">No eligible matched trades for this period.</p>'
    columns = "".join(f'<th scope="col">{escape(text)}</th>' for text in headers)
    entries = "".join(
        "<tr>" + "".join(f"<td>{escape(str(value))}</td>" for value in row) + "</tr>"
        for row in rows
    )
    return (
        f'<div class="table-wrap"><table aria-label="{escape(label)}"><thead><tr>'
        f"{columns}</tr></thead><tbody>{entries}</tbody></table></div>"
    )


def status(row):
    interval = row["interval"]
    if interval is None:
        return "Too few dates for interval"
    low, high = interval
    if low > 0 and row["mc_p"] <= 0.05:
        return "Favors MPO in this sample"
    if high < 0:
        return "Favors random in this sample"
    return "Uncertain"


def interval_text(interval):
    if interval is None:
        return "—"
    return " to ".join(gap(bound) for bound in interval)


def overview(scope, label):
    rows = scope["overview"]
    if not rows:
        return table([], [], label)
    leader = rows[0]
    advantage = leader["advantage"]
    if advantage > 0:
        headline = f"MPO made {gap(advantage)} more than median random trades."
    elif advantage < 0:
        headline = f"Median random trades made {gap(-advantage)} more than MPO."
    else:
        headline = "No available test earned more than its median random P&L."
    paragraph = (
        f'<p class="headline">{escape(headline)}</p><p class="muted">'
        f'{leader["trades"]:,} matched trades from {scope["first"]} to {scope["last"]}, '
        f'out of {scope["journal_trades"]:,} closed journal trades across {scope["journal_tickers"]} tickers.</p>' 
    )
    entries = [
            (
                f'{leader["trades"]:,}',
                money(leader["mpo_pnl"]), money(leader["random_median_pnl"]), gap(leader["advantage"]),
                f'{leader["mc_rank"]:.2f}%', f'{leader["mc_tail_count"]:,} / {leader["simulations"]:,}',
                interval_text(leader["interval"]), status(leader),
            )
        ]
    results = table(
        ("Matched trades", "MPO net", "Random median",
         "Dollar gap", "MC rank", "Random ≥ MPO", "95% gap interval", "Evidence"),
        entries,
        label,
    )
    return paragraph + results


def detail_tables(scope):
    ticker_rows = sorted(
        scope["tickers"], key=lambda row: (row["ticker"], list(METHODS).index(row["test"]))
    )
    tickers = table(
        ("Ticker", "Trades", "MPO net", "Random median",
         "Dollar gap", "MC rank", "Random ≥ MPO", "MPO max drop", "Median random max drop"),
        [
            (
                row["ticker"], f'{row["trades"]:,}',
                money(row["mpo_pnl"]), money(row["random_median_pnl"]), gap(row["advantage"]),
                f'{row["mc_rank"]:.2f}%', f'{row["mc_tail_count"]:,} / {row["simulations"]:,}',
                money(row["mpo_drawdown"]), money(row["random_median_drawdown"]),
            )
            for row in ticker_rows
        ],
        "Ticker results",
    )
    vix = table(
        ("Prior-close regime", "Trades", "MPO net", "Random median", "Dollar gap", "MC rank"),
        [
            (
                row["regime"], f'{row["trades"]:,}',
                money(row["mpo_pnl"]), money(row["random_median_pnl"]), gap(row["advantage"]),
                f'{row["mc_rank"]:.2f}%',
            )
            for row in sorted(scope["vix"], key=lambda row: (row["regime"], list(METHODS).index(row["test"])))
        ],
        "Results by VIX regime",
    )
    return tickers, vix


def render(scopes, settings, excluded, market_errors):
    all_scope, post = scopes["all"], scopes["post"]
    post_label = f'Entries from {settings["post_start"]}'
    combined_post = next((row["trades"] for row in post["overview"] if row["test"] == "combined"), 0)
    all_tickers, all_vix = detail_tables(all_scope)
    post_tickers, post_vix = detail_tables(post)
    sources = f'{settings["covered_tickers"]} price files loaded. {excluded:,} journal trades failed the base match.'
    if market_errors:
        messages = ", ".join(f"{ticker} ({error})" for ticker, error in sorted(market_errors.items()))
        sources += f" Unusable price files {messages}."
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>MPO vs matched random timing</title>
<style>
:root {{color-scheme: light; font: 15px/1.55 system-ui, sans-serif; color: #172c38; background: #edf3f3;}}
body {{margin: 0;}}
header {{background:#13353c; color:#f5ffff; padding:2.5rem max(5vw, calc((100vw - 1120px)/2));}}
h1 {{margin: 0 0 .35rem; font-size: clamp(1.8rem, 4vw, 2.7rem); letter-spacing: -.045em;}}
header p {{margin: 0; color: #bbd8d6;}}
main {{max-width:1120px; margin:auto; padding:1.4rem 5vw 3rem;}}
nav {{display:flex; flex-wrap:wrap; gap:1rem; margin-bottom:1.3rem;}}
a {{color:#1a605d;}}
section {{background:#fff; border:1px solid #d8e4e4; border-radius:12px; margin:0 0 1rem; padding:1.5rem;}}
h2 {{margin:0 0 .55rem; font-size:1.28rem;}}
h3 {{font-size:1rem; margin:.5rem 0;}}
p {{margin:.5rem 0 1rem;}}
.headline {{font-size:1.13rem; font-weight:650;}}
.muted, .empty {{color:#4d6470; font-size:.92rem;}}
.table-wrap {{overflow-x:auto;}}
table {{width:100%; border-collapse:collapse; white-space:nowrap; font-size:.85rem; font-variant-numeric:tabular-nums;}}
th, td {{text-align:right; padding:.65rem .7rem; border-bottom:1px solid #e1eaea;}}
th:first-child, td:first-child {{text-align:left;}}
th {{background:#e8f3f0; color:#234747;}}
tr:nth-child(even) td {{background:#f7faf9;}}
details {{margin-top:1rem;}}
summary {{cursor:pointer; color:#1a605d; font-weight:600;}}
</style>
</head>
<body>
<header>
<h1>MPO vs matched random timing</h1>
<p>Live long trades · {settings["simulations"]:,} random portfolios · Dollar P&amp;L after modeled costs</p>
</header>
<main>
<nav aria-label="Report sections">
<a href="#overall">All trades</a><a href="#post">Recent trades</a>
<a href="#tickers">By ticker</a><a href="#vix">VIX</a><a href="#methods">Methods</a>
</nav>
<section id="overall">
<h2>All eligible tickers</h2>
{overview(all_scope, "Full period")}
</section>
<section id="post">
<h2>{escape(post_label)}</h2>
{overview(post, "Recent period")}
<p class="muted">Jerry’s original minimum was 300 matched trades. This period has {combined_post:,} for combined timing.
Confirm when the ticker list and rules were frozen before interpreting this split as out of sample.</p>
</section>
<section id="tickers">
<h2>Ticker results and biggest drops</h2>
<p class="muted">Maximum drawdown is the largest peak-to-trough dollar loss on the daily P&amp;L curve.</p>
{all_tickers}
<details><summary>{escape(post_label)}</summary>{post_tickers}</details>
</section>
<section id="vix">
<h2>Results by prior-close VIX</h2>
<p class="muted">VIX level and five-session direction use the last close before the journal entry.
Random outcomes are grouped with their matched journal trade. Small samples can swing widely.</p>
{all_vix}
<details><summary>{escape(post_label)}</summary>{post_vix}</details>
</section>
<section id="methods">
<h2>Methods and confidence</h2>
<p><b>Question:</b> Did MPO’s recorded trades earn more than random trades in the same stocks, with similar entry dates and the same holding periods? For each matched journal trade, the simulation picks a random five-minute entry bar within ±{settings["window_days"]} trading sessions of the recorded entry date, then a random exit bar after the same number of trading sessions. Same-day exits follow the entry bar. Each simulation contains a randomized version of every matched trade.</p>
<p>Each portfolio uses the original share counts and charges {settings["slippage_bps"]:g} bps plus
{money(settings["commission_per_order"])} per side on both observed and random prices.
Daily marks include the first close for positions held overnight. P&amp;L uses journal and candle prices
on the supplied currency and adjustment basis.</p>
<p>The journal’s entry and exit dates define the reference trade. Random alternatives come from historical five-minute bars, so MPO does not need to be rerun. Random entry and exit dates stay within the displayed study period. Regular-session bars use New York time.</p>
<p><b>MC rank</b> is the share of simulated portfolios whose P&amp;L was strictly lower than MPO’s. It ranks MPO against this particular random-trade rule, not the probability that MPO has skill.
<b>95% gap interval</b> resamples {settings["block_days"]}-session blocks of paired daily paths
({settings["bootstrap_runs"]:,} resamples), preserving the same dates across tickers.
It measures sampling sensitivity under this model. Execution assumptions and ticker selection can still affect the result.
A zero-crossing interval is marked uncertain. Ticker and VIX ranks are exploratory.</p>
<p class="muted">{escape(sources)}</p>
</section>
</main>
</body></html>
"""
