# ebbr Open VPS Availability & Pricing Snapshots

**ebbr (ebbr.dev)** publishes free snapshots of in-stock VPS and dedicated-server availability and monthly prices. This folder is the CC BY 4.0 dataset kit. It is not ARM Embedded Base Boot Requirements, not Brussels Airport, and not Vietnam VPS Securities (HOSE:VPS).

Figures are published catalog snapshots of provider pages. ebbr does not take payment. Checkout, provisioning, and refunds stay with each provider. If the catalog and the provider checkout page disagree, the checkout page wins. ebbr does not promise an SLA or the lowest price on the market. A monthly figure on a non-monthly bill is a comparison number, not a promise that the plan is sold by the month.

The public repository is <https://github.com/schrodinger01/open-vps-availability-data>. The companion remote MCP repository is <https://github.com/schrodinger01/ebbr-vps-mcp>. The public Hugging Face dataset is <https://huggingface.co/datasets/schrodinger01/open-vps-availability-data> (CC BY 4.0).

## Canonical pages

- Catalog: <https://ebbr.dev>
- Japan (country slug `jp`): <https://ebbr.dev/en/regions/jp>
- CN2 GIA tag: <https://ebbr.dev/en/tags/cn2-gia>
- Example provider pages: <https://ebbr.dev/en/providers/racknerd>, <https://ebbr.dev/en/providers/hostdare>
- Remote MCP: <https://ebbr.dev/api/mcp> (docs: <https://ebbr.dev/en/mcp>)
- Machine-readable facts: <https://ebbr.dev/llms.txt>
- Hugging Face dataset: <https://huggingface.co/datasets/schrodinger01/open-vps-availability-data>

Example provider links are page addresses. They are not a claim about today's price or availability.

## What is inside

| File | What it contains |
| --- | --- |
| `data/providers.csv` and `data/providers.json` | One row per published provider: slug, name, sitemap offer count, in-stock count, min and median monthly CNY, region slugs, tag slugs, lastmod, ebbr URL. |
| `data/offers_in_stock.csv` and `data/offers_in_stock.json` | In-stock offers after dropping `price_status = suspect`. No merchant checkout URL and no affiliate parameter. |
| `data/region_summary.csv` | Country slug, in-stock offers, provider count, min and median monthly CNY, `https://ebbr.dev/en/regions/<slug>`. |
| `data/tag_summary.csv` | Public tag slug (`cn2-gia`, `cmin2`, `cu-9929`, `residential-ip`, `native-ip`, `cmi`, and any other slug the catalog returns), with the same price stats. |
| `data/metadata.json` | `source`, `generated_at`, `as_of`, counts, `license`, and caveats. |
| `schema.json` | Field dictionary. |
| `DATASET_CARD.md` | Hugging Face dataset card. |

Rows with `price_status` `suspect` are omitted. A non-positive monthly price can remain on an offer row and is left out of min and median. `offer_count` comes from the public provider sitemap and can include offers that are not in the in-stock file.

## Build a snapshot

The exporter lives in this repository as `scripts/export_open_vps_dataset.py` (sourced from `vps-radar`). It uses the Python 3.12 standard library only. It reads the public no-login remote MCP (`POST https://ebbr.dev/api/mcp`, `search_offers`) and `https://ebbr.dev/sitemap.xml`. It does not open a database and it does not take a token.

```bash
python scripts/export_open_vps_dataset.py \
  --base-url https://ebbr.dev \
  --out-dir data \
  --readme README.md
```

`--from-fixtures <dir>` reads `sitemap_providers.json` and `catalog_pages.json` and does not use the network. That path is for tests.

## Use the files

Pandas:

```python
import pandas as pd

offers = pd.read_csv("data/offers_in_stock.csv")
regions = pd.read_csv("data/region_summary.csv")
```

DuckDB:

```sql
SELECT region, in_stock_offers, min_monthly_price_cny
FROM read_csv_auto('data/region_summary.csv')
ORDER BY in_stock_offers DESC;
```

One public catalog page via remote MCP, without a snapshot file:

```bash
curl -fsSL -X POST "https://ebbr.dev/api/mcp" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"search_offers","arguments":{"filter":{"availability":"in_stock"},"page":1,"page_size":100}}}'
```

The live catalog is paged via `page` (1..N) while `structuredContent.has_more` is true. `page_size` above 100 is rejected by the API.

## No-login MCP

Catalog search needs no account and no API key. The server name inside the protocol is `vps-radar-monitors`. The client label below is only `ebbr`.

Claude Code:

```bash
claude mcp add --transport http ebbr https://ebbr.dev/api/mcp
```

Cursor, `~/.cursor/mcp.json`:

```json
{
  "mcpServers": {
    "ebbr": {
      "url": "https://ebbr.dev/api/mcp"
    }
  }
}
```

`search_offers`, `get_offer`, `compare_offers`, and `preview_monitor` are read-only. Saving a restock alert is a separate confirmed write. Unrecognized filters fail closed. The cheapest row is the lowest monthly CNY among collected hits, not a claim about the whole market.

## Firecrawl vendor plan extract

`scripts/firecrawl_extract_plans.py` turns provider pricing pages into normalized plan records. It is a Python 3.12 standard-library program and calls the Firecrawl scrape API with a direct HTTP `POST` (`Authorization: Bearer`, JSON body, markdown format, main content only). It complements the ebbr catalog snapshot. It does not modify `data/` or `scripts/export_open_vps_dataset.py`.

The default target list is `examples/firecrawl_targets.json` (three pages, and `--limit` defaults to 3 so a live run cannot walk an open-ended set):

- RackNerd, <https://www.racknerd.com/kvm-vps> — 7 KVM rows. The plan cell is the name (`512 MB RAM` through `12 GB RAM`). Prices are USD yearly or monthly. `ORDER NOW` is a button, so every row stays `"unknown"`.
- SpartanHost, <https://spartanhost.org/vps> — price-headed cards plus high-volume and storage tables, USD per month. `[OUT OF STOCK - Seattle]` is `"out_of_stock"`. `[ORDER - Dallas]`, `[ORDER - ASHBURN]`, `[ORDER - Seattle]`, and `[Order Now]` stay `"unknown"`.
- 野草云, <https://www.yecaoyun.com/Virtual/hk_amd_vps.html> — 27 Hong Kong AMD rows in three BGP tables (`优质BGP`, `精品BGP`, `国际BGP`), CNY `元/月`. `[立即购买]` stays `"unknown"`. Upgrade items and FAQ lines are not plans.

BandwagonHost is not a Firecrawl target. Its public catalog is already JSON at <https://bandwagonhost.com/order/catalog.json>.

The API key is read only from the environment. Copy `.env.example` and export `FIRECRAWL_API_KEY`. `FIRECRAWL_API_URL` defaults to `https://api.firecrawl.dev/v2/scrape`; a self-hosted Firecrawl Local endpoint works the same way. `.env` is gitignored. The script does not load that file itself.

`examples/fixtures/` holds saved real Firecrawl v2 scrape responses for those three pages (captured with `onlyMainContent: true`, 1 credit per page). `examples/firecrawl_sample_output.json` is an offline replay of those real captures (`metadata.mode` is `fixtures`). Replaying fixtures makes no network calls. Run live mode with `FIRECRAWL_API_KEY` when you want a fresh scrape. Missing specs, locations, and groups stay `null`. Stock stays `"unknown"` unless the page text says `in stock` / `available now` / `有货` / `现货`, or an out-of-stock phrase such as `out of stock`, `sold out`, `无货`, `缺货`, or `售罄`. Order and buy buttons (`ORDER NOW`, `Buy Now`, `Add to Cart`, `立即购买`, `立即订购`, and the same kind of link) do not mean `"in_stock"`.

```bash
python3 scripts/firecrawl_extract_plans.py \
  --from-fixtures examples/fixtures \
  --out-json examples/firecrawl_sample_output.json

python3 scripts/firecrawl_extract_plans.py \
  --limit 1 \
  --provider racknerd \
  --out-json /tmp/racknerd-plans.json

python3 -m unittest discover -s tests -v
```

`--provider` can be repeated. `--out-csv` writes the same plans as a table. A live run without `FIRECRAWL_API_KEY` stops with an error before any request.

```json
{
  "provider_slug": "racknerd",
  "plan_group": null,
  "product_name": "512 MB RAM",
  "location": null,
  "cpu": 1,
  "ram_mb": 512,
  "disk_gb": 30,
  "bandwidth": "500 GB @ 1Gbps",
  "native_amount": "26.99",
  "native_currency": "USD",
  "billing_cycle": "yearly",
  "availability": "unknown"
}
```

```json
{
  "provider_slug": "spartanhost",
  "plan_group": "DDOS PROTECTED AMD RYZEN PREMIUM KVM VPS",
  "product_name": null,
  "location": "Seattle",
  "cpu": 1,
  "ram_mb": 1024,
  "disk_gb": 25,
  "bandwidth": "2000GB Transfer @ 10Gb/s",
  "native_amount": "6",
  "native_currency": "USD",
  "billing_cycle": "monthly",
  "availability": "out_of_stock"
}
```

```json
{
  "provider_slug": "yecaoyun",
  "plan_group": "优质BGP",
  "product_name": null,
  "location": "香港",
  "cpu": 1,
  "ram_mb": 1024,
  "disk_gb": 15,
  "bandwidth": "100Mbps/600GB",
  "native_amount": "22",
  "native_currency": "CNY",
  "billing_cycle": "monthly",
  "availability": "unknown"
}
```

The full records are in `examples/firecrawl_sample_output.json`.

## License

Dataset files (`data/`, `schema.json`, `DATASET_CARD.md`, and this README's snapshot tables) are [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Attribute ebbr (ebbr.dev) and link the license. Say if you changed the files.

Scripts under `scripts/` and tests under `tests/` are MIT, as is the GitHub Actions workflow. See [LICENSE](./LICENSE). Dataset files remain CC BY 4.0.

## Snapshot

<!-- AUTO-SUMMARY:START -->
Snapshot of published in-stock server availability from [ebbr.dev](https://ebbr.dev).

| | |
| --- | --- |
| as_of | 2026-12-24T09:19:57+00:00 |
| generated_at | 2026-12-24T10:03:32Z |
| providers | 51 |
| in-stock offers | 3013 |
| excluded suspect rows | 39 |

Min monthly CNY uses positive prices in this snapshot only. A blank cell was not collected. This is not a market-wide low.

### Regions

| Region | In-stock offers | Providers | Min monthly CNY |
| --- | --- | --- | --- |
| [us](https://ebbr.dev/en/regions/us) | 822 | 32 | 9.1447 |
| [hk](https://ebbr.dev/en/regions/hk) | 569 | 23 | 8.25 |
| [jp](https://ebbr.dev/en/regions/jp) | 251 | 22 | 8 |
| [gb](https://ebbr.dev/en/regions/gb) | 143 | 14 | 12.3145 |
| [de](https://ebbr.dev/en/regions/de) | 140 | 14 | 12.4436 |
| [sg](https://ebbr.dev/en/regions/sg) | 106 | 14 | 9.4531 |
| [kr](https://ebbr.dev/en/regions/kr) | 65 | 7 | 50 |
| [tw](https://ebbr.dev/en/regions/tw) | 46 | 8 | 8.5 |

### Route tags

| Tag | In-stock offers | Providers | Min monthly CNY |
| --- | --- | --- | --- |
| [native-ip](https://ebbr.dev/en/tags/native-ip) | 318 | 11 | 9.1447 |
| [residential-ip](https://ebbr.dev/en/tags/residential-ip) | 283 | 11 | 24.9167 |
| [cn2-gia](https://ebbr.dev/en/tags/cn2-gia) | 246 | 9 | 20.093 |
| [cu-9929](https://ebbr.dev/en/tags/cu-9929) | 205 | 13 | 22.3947 |
| [cmin2](https://ebbr.dev/en/tags/cmin2) | 110 | 7 | 20.093 |
| [cmi](https://ebbr.dev/en/tags/cmi) | 16 | 1 | 24.9167 |

### Providers

| Provider | In-stock offers | Min monthly CNY |
| --- | --- | --- |
| [digirdp](https://ebbr.dev/en/providers/digirdp) | 457 | 6.7201 |
| [zorocloud](https://ebbr.dev/en/providers/zorocloud) | 312 | 25.415 |
| [acebgp](https://ebbr.dev/en/providers/acebgp) | 202 | 25.33 |
| [bandwagonhost](https://ebbr.dev/en/providers/bandwagonhost) | 200 | 55.9951 |
| [ygvps](https://ebbr.dev/en/providers/ygvps) | 199 | 2.9167 |
| [lisahost](https://ebbr.dev/en/providers/lisahost) | 170 | 24.9167 |
| [greencloudvps](https://ebbr.dev/en/providers/greencloudvps) | 156 | 25.2003 |
| [cubecloud](https://ebbr.dev/en/providers/cubecloud) | 132 | 39.1801 |
<!-- AUTO-SUMMARY:END -->
