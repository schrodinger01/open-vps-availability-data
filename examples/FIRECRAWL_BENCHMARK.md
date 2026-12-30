# Firecrawl v2 15-Vendor Pricing & Availability Benchmark (Round 1)

Real-world benchmark of [Firecrawl v2](https://www.firecrawl.dev/) scraping 15 live VPS provider pricing pages (English, Simplified Chinese, and Traditional Chinese) on **2026-12-30 (Asia/Shanghai)**, comparing deterministic Markdown extraction (`scripts/firecrawl_extract_plans.py`) against Firecrawl v2 structured JSON extraction on 3 tricky pages.

Every figure in this report comes directly from the Round 1 Firecrawl API responses and offline fixture replay. No numbers are estimated or interpolated.

## Run Configuration & Credit Accounting

- **Capture window**: `2026-12-30T01:12:03Z` – `2026-12-30T01:12:44Z` (2026-12-30 Asia/Shanghai)
- **Markdown scrape options**: `formats: ["markdown"]`, `onlyMainContent: true`, `maxAge: 0`
- **HTTP status**: **15 / 15 HTTP 200** (0 failed requests)
- **JSON structured extraction** (3 providers: `greencloudvps`, `cloudcone`, `dogyun`):
  - Attempt 1 on `greencloudvps` passed `formats: ["json"]` as a string; Firecrawl ignored the schema and reported `billedCredits: 1`.
  - Subsequent 3 calls used `scrapeOptions.formats = [{"type": "json", "schema": ..., "prompt": ...}]` with `onlyMainContent: false`; all 3 returned schema-conforming JSON and reported `billedCredits: 1` each.

| Metric | Value | Notes |
| --- | ---: | --- |
| Markdown pages scraped | 15 | `metadata.creditsUsed = 1` per page (sum = 15) |
| JSON extraction calls | 4 | 1 string-format attempt (schema ignored) + 3 schema-applied calls; each reported `billedCredits = 1` |
| Reported billed total | 19 | Sum of per-call receipts |
| Conservative total (if JSON = 5 credits/page) | 31 | `15 + 1 + (3 × 5) = 31`, under the 60-credit Round 1 budget cap |
| Account balance reported before / after | 4,006 / 4,006 | Credit balance endpoint was unchanged immediately after the run, so exact ledger debit was unconfirmed |

## 15-Vendor Round 1 Results (Baseline vs. Upgraded Extractor)

- **Baseline** (`scripts/firecrawl_extract_plans.py` on `main`, cloned 2026-12-30, default `--limit 3`): replayed across all 15 Round 1 fixtures produced **255 records** (`70 out_of_stock`, `0 in_stock`, `185 unknown`).
- **Upgraded** (this branch, default `--limit 15`, numeric stock rules + repeated-price card handling + trailing `PID`/`售罄` attachment): replayed across the 15 checked-in fixtures produces **258 records** (`79 out_of_stock`, `13 in_stock`, `166 unknown`).

| Provider | HTTP | Credits | Latency (ms) | Markdown chars | Baseline plans (avail) | Upgraded plans (avail) | Key Round 1 observation |
| --- | ---: | ---: | ---: | ---: | --- | --- | --- |
| `racknerd` | 200 | 1 | 2,878 | 4,227 | 7 (`7 unk`) | 7 (`7 unk`) | 7× `ORDER NOW`; button-only stays `unknown` |
| `spartanhost` | 200 | 1 | 4,640 | 18,006 | 43 (`4 oos, 39 unk`) | 43 (`4 oos, 39 unk`) | 4× `OUT OF STOCK - Seattle`, 5× `Order Now` + location links |
| `yecaoyun` | 200 | 1 | 7,012 | 8,606 | 27 (`27 unk`) | 27 (`27 unk`) | 18× `立即购买`; button-only stays `unknown` |
| `evoxt` | 200 | 1 | 6,722 | 6,682 | 38 (`38 unk`) | 38 (`38 unk`) | 66× `Deploy`; button-only stays `unknown` |
| `greencloudvps` | 200 | 1 | 7,790 | 13,382 | 0 | 0 | `onlyMainContent: true` dropped names, prices, `Order Now`, and `0 Available` |
| `orangevps` | 200 | 1 | 14,388 | 1,036 | 0 | 0 | `onlyMainContent: true` dropped prices, `Order Now`, and qty spans |
| `dedione` | 200 | 1 | 19,623 | 4,582 | 6 (`6 unk`) | 9 (`5 oos, 2 in, 2 unk`) | 5× `0 Available`, `185 Available`, `82 Available` follow `[Order Now]` |
| `bagevm` | 200 | 1 | 24,476 | 1,704 | 5 (`5 unk`) | 5 (`5 unk`) | 5× `Order Now` without stock phrase; stays `unknown` |
| `cloudcone` | 200 | 1 | 4,834 | 6,669 | 12 (`12 unk`) | 12 (`12 unk`) | 6 cards × 2 prices (monthly-equiv + annual billed); `Deploy VPS` stays `unknown` |
| `zgovps` | 200 | 1 | 5,771 | 1,682 | 0 | 0 | Markdown returned category index (`Browse Products and Services`), no plan rows |
| `dogyun` | 200 | 1 | 6,607 | 7,869 | 92 (`62 oos, 30 unk`) | 92 (`62 oos, 30 unk`) | 47 table rows (32 `售罄`, 15 `[购买]`); dual monthly/annual cells emit ~2× records |
| `liuliuyun` | 200 | 1 | 8,263 | 2,558 | 9 (`4 oos, 5 unk`) | 9 (`4 oos, 3 in, 2 unk`) | Mixes product-level `库存 N` / `库存不限` with tier-level `缺货` |
| `digitalvirt` | 200 | 1 | 17,905 | 2,804 | 4 (`4 unk`) | 4 (`4 oos`) | 4 standalone `售罄` lines appear after price and `PID: N` |
| `ygvps` | 200 | 1 | 25,219 | 3,162 | 8 (`8 unk`) | 8 (`8 in`) | 8 cards with numeric `库存100`–`库存1000` plus `立即购买` |
| `yinnet` | 200 | 1 | 30,386 | 619 | 4 (`4 unk`) | 4 (`4 unk`) | 4 Traditional Chinese cards (`起$.. USD` / `月繳`), no stock statement |
| **Total** | **15/15** | **15** | — | **83,588** | **255 (`70 oos, 0 in, 185 unk`)** | **258 (`79 oos, 13 in, 166 unk`)** | **+9 `out_of_stock`, +13 `in_stock`, −19 `unknown`** |

*Abbreviations: `oos` = `out_of_stock`, `in` = `in_stock`, `unk` = `unknown`. Fixtures committed under `examples/fixtures/` omit image links and GreenCloud's language-switcher links for size; plan text is unchanged.*

## Key Empirical Findings (False Negatives, False Positives & Layout Traps)

1. **`onlyMainContent: true` stripped WHMCS pricing & qty chrome on GreenCloudVPS and OrangeVPS (0 plans extracted):**
   - Both pages returned HTTP 200 Markdown (`13,382` chars and `1,036` chars), but dropped product titles, prices, `Order Now` links, and stock counts, causing the baseline extractor to emit **0 plans** on both.
   - Same-day saved HTML (`09:07 CST`) confirmed **42 product blocks** on GreenCloudVPS (**41** with `span.qty` `"0 Available"`, and `BudgetKVMCUK-3` with no qty span) and **2× `"0 Available"`** plus positive counts (**3 / 4 / 5 / 12 Available**) on OrangeVPS.
2. **HostBill category redirect/index on ZgoCloud (`zgovps`) returned 0 plans in Markdown:**
   - Firecrawl Markdown captured only the category index (`Browse Products and Services`), with no plan rows, prices, or `"Out of stock!"`.
   - Same-day saved HTML for the exact same URL listed plans including **1 disabled `"Out of stock!"`** button and **3 `Continue`** actions.
3. **`Order Now` paired with trailing `0 Available` / `N Available` on DediOne:**
   - DediOne Markdown kept **5× `"0 Available"`**, plus **`"185 Available"`** and **`"82 Available"`**, each placed immediately after an `[Order Now]` link and before the next plan heading.
   - The baseline extractor missed the repeated-price cards and emitted **6 plans, all `unknown`** (collapsing identical prices and ignoring the post-button availability lines).
   - After upgrading card parsing and numeric stock rules, all **9 DediOne plans** are extracted with exact per-plan attribution (**5 `out_of_stock`**, **2 `in_stock`**, **2 `unknown`**) and zero cross-plan bleed.
4. **Standalone `售罄` after `PID: N` on DigitalVirt:**
   - DigitalVirt Markdown places `¥ 39.00月付`, `PID: 9`, and `售罄` on separate lines under plain-text plan blocks (`L1-1C1G`–`L4-2C4G`), causing the baseline loose-line parser to emit **4 plans, all `unknown`**.
   - With bounded trailing-context lookahead (`PID` + stock line), all **4 plans** are now classified **`out_of_stock`**.
5. **Dual-price rows and cards (Dogyun & CloudCone):**
   - **Dogyun**: The Markdown table has **47 rows** (**32** `售罄`, **15** `[购买]`). Because most price cells contain both monthly and annual amounts (`￥30.00/月年付 - ￥300.00`), the extractor emits **92 records** (~2× rows: **62 `out_of_stock`**, **30 `unknown`**).
   - **CloudCone**: The page has **6 cards**, each showing a monthly-equivalent price and an annual billed price (`$2.33 /MO` + `Billed $28 per year`), so the extractor emits **12 records**, all **`unknown`**.

## 3-Page Comparison: Markdown + Deterministic Rules vs. Firecrawl JSON Extraction

To measure when deterministic Markdown rules beat LLM-backed JSON extraction (and vice versa), we ran Firecrawl v2 structured JSON extraction (`onlyMainContent: false`) on 3 representative failure/edge-case pages:

| Provider | Method | Credits reported (conservative) | Latency (ms) | Plans emitted | Availability breakdown | Accuracy / failure mode |
| --- | --- | ---: | ---: | ---: | --- | --- |
| `greencloudvps` | Markdown + rules (`onlyMainContent: true`) | 1 (1) | 7,790 | 0 | — | Main-content pruning stripped product headers, prices, and `0 Available` spans |
| `greencloudvps` | Firecrawl JSON (`onlyMainContent: false`) | 1 (5) | 25,493 | **42** | `41 oos, 1 unk` | **Exact match to HTML**: 41× `"0 Available"`, plus `BudgetKVMCUK-3` as `unknown` with empty evidence (no qty span in HTML) |
| `cloudcone` | Markdown + rules (`onlyMainContent: true`) | 1 (1) | 4,834 | 12 (6 cards × 2) | `12 unk` | Correct `unknown` status; emits 2 records per card (monthly-equiv + annual) |
| `cloudcone` | Firecrawl JSON (`onlyMainContent: false`) | 1 (5) | 6,697 | **6** | `6 unk` | Correct 1-per-card count and `unknown` status, but `stock_evidence` leaked marketing badges (**`"Fast Seller"`**, **`"Value Plan"`**) on 2 plans |
| `dogyun` | Markdown + rules (`onlyMainContent: true`) | 1 (1) | 6,607 | 92 (47 rows) | `62 oos, 30 unk` | Zero stock hallucinations (`32` sold-out rows and `15` `[购买]` rows preserved cleanly), though dual-price cells double-emit |
| `dogyun` | Firecrawl JSON (`onlyMainContent: false`) | 1 (5) | 31,113 | 47 | `39 oos, 8 unk` | **7 false-positive `out_of_stock` hallucinations**: all 7 `美国-LAla2.*` plans show `[购买]` in Markdown, yet JSON marked them `out_of_stock` with fabricated evidence `"售罄"` |

### Practical Takeaways

- **Default to Markdown + deterministic rules (`1 credit/page`, ~5–7s on clean tables)** whenever Firecrawl Markdown retains the pricing rows: it is faster, cheaper, auditable, and does not hallucinate `"售罄"` onto buyable rows (as JSON did on all 7 `美国-LAla2.*` rows of Dogyun) or confuse `"Fast Seller"` / `"Value Plan"` badges for stock evidence (CloudCone).
- **Use `onlyMainContent: false` or fallback JSON extraction selectively** on WHMCS/HostBill pages where `onlyMainContent: true` strips product headers and `span.qty` elements (GreenCloudVPS, OrangeVPS), and validate JSON `stock_evidence` against strict allowlists so marketing badges or hallucinated strings cannot pass unchecked.
- **Never infer `in_stock` from CTA buttons**: across the 15 pages, `ORDER NOW`, `Order Now`, `Deploy`, `Deploy VPS`, `Purchase Plan`, `立即购买`, and `[购买]` routinely appear on pages with no stock statement—or directly next to `0 Available` (DediOne, GreenCloudVPS, OrangeVPS).

## Reproduce Offline (0 Credits, No Network)

```bash
python3 scripts/firecrawl_extract_plans.py \
  --from-fixtures examples/fixtures \
  --out-json examples/firecrawl_sample_output.json

python3 -m unittest discover -s tests -v
```
