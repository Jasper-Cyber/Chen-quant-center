# equity_report

Company research reports from public financial data and news. Runs on its own or inside the ChenQuant terminal.
Every figure in a report comes from a named source; anything a source could not supply is listed as missing, never
filled in.

## Run on its own

```
python -m equity_report AAPL                         # AAPL_report_YYYYMMDD.html
python -m equity_report MSFT -o reports/MSFT.docx    # .md, .html or .docx
python -m equity_report NVDA --sections summary,financials,news
python -m equity_report TSLA --entry 380 --target 430 --stop 355 --action BUY
python -m equity_report AAPL --financials-csv aapl.csv --news-file aapl_news.json
python -m equity_report AAPL --sec-user-agent "Your Name you@example.com"
python -m equity_report NVDA --ai claude_code --excel NVDA.xlsx   # Claude through your plan, data as Excel
python -m equity_report AAPL --ai gemini        # or chatgpt; key in GEMINI_API_KEY / OPENAI_API_KEY
```

## The report frame

| Section | Key | ChenQuant calculates | The AI part (one request each) |
|---|---|---|---|
| Summary | `summary` | the main figures | executive summary |
| Company Overview | `overview` | company profile | – |
| Industry Analysis: Value Chain | `industry_chain` | gross margin, R&D, capex, inventory and receivable days | production process, supply chain, technical bottlenecks, market trend, seasonal and cyclical impact |
| Industry Analysis: Competition | `competition` | the largest listed companies of the industry: size, growth, margins, P/E, share of their combined revenue | market share, product content, cost of the content, selling prices, main competitors, competitive advantages |
| Factor Analysis | `factors` | margins, CAGR, inventory days, one-time items, quarterly and monthly seasonality, FX sensitivity | price and quantity, margin, sustainability, seasonality, growth, inventory, FX, one-time items |
| Financial Data | `financials` | 5 fiscal years of key figures; P/E and P/B at each fiscal year end | – |
| Scenario Analysis | `scenarios` | revenue, net income and value of each scenario, and the probability-weighted expected value | the scenarios, their impact, and their probabilities |
| Valuation Today, Share Price and Risk, Suggested Prices, Recent News, Data Sources | `valuation`, `price`, `price_suggestion`, `news`, `sources` | as named | – |

Without an AI service the frame is still complete: every figure is shown, each AI part says how to add it, and the
scenarios come from the company's own history (past growth with today's margin and P/E, at fixed 25/50/25 weights).

**Scenarios** grow from the last four quarters' revenue when they are newer than the latest fiscal year (otherwise
from that year). A scenario's value is its net income × P/E against today's market value, applied to the share price,
so ADRs and companies that report in another currency need no share count.

**Five years** of statements: Yahoo Finance publishes about four complete fiscal years; with an SEC identity, SEC
EDGAR fills in the earlier years of US companies (SEC figures win where both have a year).

**Excel** (`--excel FILE`, or a `.xlsx` output): an About sheet, the key figures, the full statements as published,
the valuation history, factors, competitors and scenarios, as numbers.

**Your own files**

- Financials (CSV): the first column names the line, the other columns are fiscal year ends (`2025-09-30`, or `2025`
  for 31 December). Line names: Revenue, Cost of revenue, Gross profit, Research and development, Selling, general
  and administrative, Operating income, Unusual items, Pretax income, Net income, Diluted EPS, Diluted average shares,
  EBITDA, Operating cash flow, Capital expenditure, Free cash flow, Total assets, Total liabilities, Total debt, Cash
  and equivalents, Inventory, Accounts receivable, Shareholders' equity (Yahoo's names such as "Total Revenue" also
  work).
- News (CSV or JSON): fields `title` (required), `published`, `publisher`, `link`, `summary`, and `symbol` to limit an
  item to one stock.

**SEC EDGAR** (official 10-K figures of US companies) is used only when you give a name and e-mail, which the SEC
requires from every caller (`--sec-user-agent` or the `SEC_USER_AGENT` environment variable).

## Use from ChenQuant

```python
from app.reporting.terminal_bridge import create_report_service
service = create_report_service(model_name="MACD buy")      # or None: the stock's Method 2 alert model
service.subscribe(console.append_log)                       # progress messages
report, path = service.build_and_save("TSLA", "export/TSLA_report.html")
```

or from a shell, with the terminal's database:
`python -m app.reporting.terminal_bridge TSLA --model "MACD buy" --backtest "MACD 3years 5 stop" --ai gemini`.

In ChenQuant, the Report page does the same: stock, AI analysis (none, Claude through your plan, ChatGPT or Gemini,
with the models and API keys in Settings), suggested prices with a signal model, and an optional strategy backtest
(a saved preset or the Backtest page settings). Reports are saved as web page, Word, PDF or Markdown, and the data as
an Excel workbook. **AI Analysis by Copy & Paste** puts every AI part into one request for a chat subscription
(ChatGPT, Claude or Gemini in the browser); paste the whole answer back and each part goes to its section.

The terminal adds its stored daily bars, its news feed and a suggested purchase / target selling price: the last
close, plus 2 × ATR(14) for the target and minus 1.5 × ATR(14) for the stop, with the latest BUY/SELL signal of a
logical indicator model. `include_suggestion=False` leaves the prices out.

## Design

| Part | Pattern | Where |
|---|---|---|
| One entry point for the command line and the terminal | Facade | `service.ReportService` |
| Data sources (Yahoo, SEC, files, the terminal) | Strategy + Adapter | `providers/` |
| Try sources in order, record what failed | Chain of Responsibility | `providers.base.ProviderChain` |
| Optional price suggestion from outside the package | Dependency inversion (port) | `SuggestionProvider` |
| Assemble the report from chosen sections | Builder | `builder.ReportBuilder` |
| Each section: collect, then write (or say what is missing) | Template Method + registry | `sections.py` |
| Summary written from the facts, or by a text model | Strategy | `narrators.py` |
| One AI request per section, answered in parallel | Command (`AITask`) | `ai_blocks.py`, `Section.ai_task` |
| Text model services | Adapter | `ai.py` |
| The data as Excel | Strategy | `workbook.py` |
| Markdown, HTML, Word output | Strategy | `renderers.py` |
| Progress messages | Observer | `ReportService.subscribe` |

**Add a data source**: write a class with a `name` and the method of its interface (`profile`, `price_history`,
`financials`, `news` or `suggest`), return `None` when it has nothing, raise `ProviderError` when it cannot ask, and
pass it to `ReportService` in the order it should be tried.

**Add a section**: subclass `sections.Section`, decorate it with `@register`, implement `collect` and `write`, and
add its key to `ReportOptions.sections`.

**AI-written parts**: `TextModelNarrator(complete, "model name")`, where `complete(prompt) -> text` calls any model.
Each analysis section builds its own request (`ai_task`) with only the facts it needs, so the requests stay short;
they are answered in parallel (three at a time) and each answer goes to its section, labelled as AI-written. The
model must base statements about the company on the facts, mark general knowledge "Industry knowledge:", label its
estimates, and say "not available" when the facts do not tell. A failed part says why; the others are kept. The
suggested prices and the backtest are never sent. `service.copy_paste_request(report)` and
`service.apply_pasted_answer(report, text, written_by)` do the same through a chat app.

**Add an AI part to a section**: return an `AITask(key, title, instructions, facts)` from `ai_task(ctx)`, and add
`self.ai_part(ctx)` to the blocks `write` returns.

## Tests

```
python -m unittest discover -s equity_report/tests -t .
```
