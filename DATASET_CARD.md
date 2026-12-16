---
license: cc-by-4.0
tags: [vps, cloud-pricing, server-availability, infrastructure]
pretty_name: ebbr Open VPS Availability & Pricing Snapshots
language:
  - en
  - zh
---

# ebbr Open VPS Availability & Pricing Snapshots

ebbr (ebbr.dev) is a free public directory of published in-stock VPS and dedicated-server availability and monthly prices. This dataset is a CC BY 4.0 snapshot of that directory.

It is not ARM Embedded Base Boot Requirements, not Brussels Airport, and not Vietnam VPS Securities (HOSE:VPS). "In stock" here means a server plan is still listed as offered. It is not a share price.

## Files

Upload the `data/` directory produced by `scripts/export_open_vps_dataset.py` next to this card. Do not upload a hand-written substitute.

- `providers.csv`, `providers.json`
- `offers_in_stock.csv`, `offers_in_stock.json`
- `region_summary.csv`
- `tag_summary.csv`
- `metadata.json`

`metadata.json` records `source` (`https://ebbr.dev`), `generated_at`, `as_of`, `provider_count`, `in_stock_offer_count`, `excluded_suspect_count`, and `license` (`CC-BY-4.0`). Column meanings are in `schema.json`.

## Caveats

- Numbers are published catalog snapshots of provider pages. They are not a crawl of the whole market and not a promise of the lowest price.
- Checkout, provisioning, and refunds stay with each VPS provider. If the catalog and the checkout page disagree, the checkout page wins.
- Rows with `price_status` `suspect` are omitted. Non-positive monthly prices are left out of min and median.
- A monthly-equivalent price on a non-monthly bill is a comparison figure.
- Offer links point at `https://ebbr.dev/en/providers/<slug>`. Merchant checkout URLs and affiliate parameters are not in the files.
- The dataset is publicly hosted on Hugging Face at https://huggingface.co/datasets/schrodinger01/open-vps-availability-data under CC BY 4.0.

## Links

- Hugging Face: https://huggingface.co/datasets/schrodinger01/open-vps-availability-data
- Catalog: https://ebbr.dev
- Japan: https://ebbr.dev/en/regions/jp
- CN2 GIA: https://ebbr.dev/en/tags/cn2-gia
- MCP docs: https://ebbr.dev/en/mcp
- Facts file: https://ebbr.dev/llms.txt
