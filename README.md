# ebbr Open VPS Availability & Pricing Snapshots

**ebbr (ebbr.dev)** publishes free snapshots of in-stock VPS and dedicated-server availability and monthly prices. This folder is the CC BY 4.0 dataset kit. It is not ARM Embedded Base Boot Requirements, not Brussels Airport, and not Vietnam VPS Securities (HOSE:VPS).

Figures are published catalog snapshots of provider pages. ebbr does not take payment. Checkout, provisioning, and refunds stay with each provider. If the catalog and the provider checkout page disagree, the checkout page wins. ebbr does not promise an SLA or the lowest price on the market. A monthly figure on a non-monthly bill is a comparison number, not a promise that the plan is sold by the month.

The public repository is <https://github.com/schrodinger01/open-vps-availability-data>. The companion remote MCP repository is <https://github.com/schrodinger01/ebbr-vps-mcp>.

## Canonical pages

- Catalog: <https://ebbr.dev>
- Japan (country slug `jp`): <https://ebbr.dev/en/regions/jp>
- CN2 GIA tag: <https://ebbr.dev/en/tags/cn2-gia>
- Example provider pages: <https://ebbr.dev/en/providers/racknerd>, <https://ebbr.dev/en/providers/hostdare>
- Remote MCP: <https://ebbr.dev/api/mcp> (docs: <https://ebbr.dev/en/mcp>)
- Machine-readable facts: <https://ebbr.dev/llms.txt>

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

## License

Dataset files (`data/`, `schema.json`, `DATASET_CARD.md`, and this README's snapshot tables) are [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Attribute ebbr (ebbr.dev) and link the license. Say if you changed the files.

The export script and the GitHub Actions workflow are MIT. See [LICENSE](./LICENSE).

## Snapshot

<!-- AUTO-SUMMARY:START -->
Snapshot of published in-stock server availability from [ebbr.dev](https://ebbr.dev).

| | |
| --- | --- |
| as_of | 2026-12-14T18:16:30+00:00 |
| generated_at | 2026-12-14T18:47:02Z |
| providers | 43 |
| in-stock offers | 2229 |
| excluded suspect rows | 31 |

Min monthly CNY uses positive prices in this snapshot only. A blank cell was not collected. This is not a market-wide low.

### Regions

| Region | In-stock offers | Providers | Min monthly CNY |
| --- | --- | --- | --- |
| [us](https://ebbr.dev/en/regions/us) | 595 | 29 | 9.3528 |
| [hk](https://ebbr.dev/en/regions/hk) | 471 | 21 | 8.25 |
| [jp](https://ebbr.dev/en/regions/jp) | 219 | 19 | 8 |
| [gb](https://ebbr.dev/en/regions/gb) | 88 | 11 | 12.2422 |
| [sg](https://ebbr.dev/en/regions/sg) | 80 | 11 | 9.3976 |
| [de](https://ebbr.dev/en/regions/de) | 78 | 9 | 25 |
| [cn](https://ebbr.dev/en/regions/cn) | 65 | 2 | 5 |
| [kr](https://ebbr.dev/en/regions/kr) | 43 | 7 | 50 |

### Route tags

| Tag | In-stock offers | Providers | Min monthly CNY |
| --- | --- | --- | --- |
| [cn2-gia](https://ebbr.dev/en/tags/cn2-gia) | 207 | 9 | 19.975 |
| [residential-ip](https://ebbr.dev/en/tags/residential-ip) | 177 | 9 | 24.9167 |
| [cu-9929](https://ebbr.dev/en/tags/cu-9929) | 165 | 14 | 16.6961 |
| [native-ip](https://ebbr.dev/en/tags/native-ip) | 164 | 9 | 24.9167 |
| [cmin2](https://ebbr.dev/en/tags/cmin2) | 86 | 8 | 16.6961 |
| [cmi](https://ebbr.dev/en/tags/cmi) | 10 | 1 | 74.1667 |

### Providers

| Provider | In-stock offers | Min monthly CNY |
| --- | --- | --- |
| [zorocloud](https://ebbr.dev/en/providers/zorocloud) | 327 | 25.33 |
| [ygvps](https://ebbr.dev/en/providers/ygvps) | 229 | 2.9167 |
| [bandwagonhost](https://ebbr.dev/en/providers/bandwagonhost) | 200 | 55.666 |
| [greencloudvps](https://ebbr.dev/en/providers/greencloudvps) | 160 | 25.0522 |
| [lisahost](https://ebbr.dev/en/providers/lisahost) | 141 | 24.9167 |
| [cubecloud](https://ebbr.dev/en/providers/cubecloud) | 114 | 38.9499 |
| [yecaoyun](https://ebbr.dev/en/providers/yecaoyun) | 83 | 8.25 |
| [hncloud](https://ebbr.dev/en/providers/hncloud) | 81 | 54 |
<!-- AUTO-SUMMARY:END -->
