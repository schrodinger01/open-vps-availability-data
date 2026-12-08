#!/usr/bin/env python3
"""Export a CC BY 4.0 snapshot of the public ebbr.dev catalog.

Reads only public HTTP JSON. No database, no credentials, and no affiliate URLs.
Unit tests pass a fetcher or ``--from-fixtures`` so nothing on the network is called.
"""

from __future__ import annotations

import argparse
import csv
import json
import statistics
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Any, TypeGuard

USER_AGENT = "ebbr-open-data-export/1.0 (+https://ebbr.dev/llms.txt)"
PUBLIC_ORIGIN = "https://ebbr.dev"
DEFAULT_BASE_URL = PUBLIC_ORIGIN
DEFAULT_OUT_DIR = Path("aeo/open-data-repo/data")
DEFAULT_TIMEOUT = 30.0
DEFAULT_MAX_BYTES = 8 * 1024 * 1024
DEFAULT_RETRIES = 2
DEFAULT_PAGE_CAP = 50
PAGE_SIZE = 100
SUMMARY_START = "<!-- AUTO-SUMMARY:START -->"
SUMMARY_END = "<!-- AUTO-SUMMARY:END -->"
SUMMARY_PLACEHOLDER = "Run export script to populate live snapshot."
_MONEY = Decimal("0.0001")
_RETRY_STATUSES = frozenset({408, 429})

# Public tag-page slugs. Route labels that are not in this map are not given a URL.
TAG_SLUGS: dict[str, str] = {
    "residential_ip": "residential-ip",
    "residential-ip": "residential-ip",
    "native_ip": "native-ip",
    "native-ip": "native-ip",
    "cn2_gia": "cn2-gia",
    "cn2-gia": "cn2-gia",
    "CN2 GIA": "cn2-gia",
    "cu_9929": "cu-9929",
    "cu-9929": "cu-9929",
    "9929": "cu-9929",
    "cmin2": "cmin2",
    "CMIN2": "cmin2",
    "cmi": "cmi",
    "CMI": "cmi",
    "campaign_double11": "campaign-double11",
    "campaign-double11": "campaign-double11",
}

CAVEATS: tuple[str, ...] = (
    "ebbr (ebbr.dev) is a public directory of published server availability and monthly prices. "
    "It is not ARM Embedded Base Boot Requirements, not Brussels Airport, and not VPS Securities "
    "(HOSE:VPS).",
    "In stock means the published snapshot still lists the plan as offered. "
    "It is not a share price.",
    "Figures are catalog snapshots of provider pages. ebbr does not take payment. Checkout, "
    "provisioning, and refunds stay with each provider.",
    "If the catalog and the provider checkout page disagree, the checkout page wins.",
    "ebbr does not promise an SLA, a full-market crawl, or the lowest price on the market.",
    "Rows with price_status suspect are omitted. Non-positive monthly prices stay on the offer "
    "row and are left out of min and median.",
    "A monthly-equivalent price on a non-monthly bill is a comparison figure, not a promise that "
    "the provider sells that plan by the month.",
    "Links point at ebbr pages. Merchant checkout URLs and affiliate parameters are not included.",
    "offer_count on a provider comes from the public sitemap when that provider is listed. It can "
    "include offers that are not in the in-stock file.",
)

PROVIDER_FIELDS = (
    "slug",
    "name",
    "offer_count",
    "in_stock_count",
    "lowest_monthly_price_cny",
    "median_monthly_price_cny",
    "regions",
    "route_tags",
    "lastmod",
    "ebbr_url",
)
OFFER_FIELDS = (
    "offer_id",
    "provider_slug",
    "provider_name",
    "product_name",
    "product_type",
    "region",
    "country",
    "city",
    "route_tags",
    "cpu",
    "ram_mb",
    "disk_gb",
    "native_amount",
    "native_currency",
    "billing_cycle",
    "monthly_price_cny",
    "availability",
    "price_updated_at",
    "stock_checked_at",
    "ebbr_provider_url",
)
REGION_FIELDS = (
    "region",
    "in_stock_offers",
    "provider_count",
    "min_monthly_price_cny",
    "median_monthly_price_cny",
    "ebbr_url",
)
TAG_FIELDS = (
    "tag",
    "in_stock_offers",
    "provider_count",
    "min_monthly_price_cny",
    "median_monthly_price_cny",
    "ebbr_url",
)

Fetcher = Callable[[str], Any]
McpCaller = Callable[[str, dict[str, Any]], dict[str, Any]]
TextFetcher = Callable[[str], str]
UrlOpen = Callable[..., Any]
Sleeper = Callable[[float], None]


class ExportError(Exception):
    """The public snapshot could not be fetched or parsed."""


@dataclass(frozen=True, slots=True)
class OfferRow:
    offer_id: str
    provider_slug: str
    provider_name: str
    product_name: str
    product_type: str
    region: str | None
    country: str | None
    city: str | None
    route_tags: tuple[str, ...]
    cpu: int | None
    ram_mb: int | None
    disk_gb: int | None
    native_amount: str | None
    native_currency: str | None
    billing_cycle: str | None
    monthly_price_cny: Decimal | None
    monthly_price_usd: Decimal | None
    availability: str
    price_updated_at: str | None
    stock_checked_at: str | None

    def json_obj(self) -> dict[str, Any]:
        return {
            "offer_id": self.offer_id,
            "provider_slug": self.provider_slug,
            "provider_name": self.provider_name,
            "product_name": self.product_name,
            "product_type": self.product_type,
            "region": self.region,
            "country": self.country,
            "city": self.city,
            "route_tags": list(self.route_tags),
            "cpu": self.cpu,
            "ram_mb": self.ram_mb,
            "disk_gb": self.disk_gb,
            "native_amount": self.native_amount,
            "native_currency": self.native_currency,
            "billing_cycle": self.billing_cycle,
            "monthly_price_cny": money_json(self.monthly_price_cny),
            "availability": self.availability,
            "price_updated_at": self.price_updated_at,
            "stock_checked_at": self.stock_checked_at,
            "ebbr_provider_url": provider_url(self.provider_slug),
        }


@dataclass(frozen=True, slots=True)
class ProviderRow:
    slug: str
    name: str
    offer_count: int | None
    in_stock_count: int
    lowest_monthly_price_cny: Decimal | None
    median_monthly_price_cny: Decimal | None
    regions: tuple[str, ...]
    route_tags: tuple[str, ...]
    lastmod: str | None

    def json_obj(self) -> dict[str, Any]:
        return {
            "slug": self.slug,
            "name": self.name,
            "offer_count": self.offer_count,
            "in_stock_count": self.in_stock_count,
            "lowest_monthly_price_cny": money_json(self.lowest_monthly_price_cny),
            "median_monthly_price_cny": money_json(self.median_monthly_price_cny),
            "regions": list(self.regions),
            "route_tags": list(self.route_tags),
            "lastmod": self.lastmod,
            "ebbr_url": provider_url(self.slug),
        }


@dataclass(frozen=True, slots=True)
class SummaryRow:
    key: str
    in_stock_offers: int
    provider_count: int
    min_monthly_price_cny: Decimal | None
    median_monthly_price_cny: Decimal | None
    ebbr_url: str

    def json_fields(self, key_name: str) -> dict[str, Any]:
        return {
            key_name: self.key,
            "in_stock_offers": self.in_stock_offers,
            "provider_count": self.provider_count,
            "min_monthly_price_cny": money_json(self.min_monthly_price_cny),
            "median_monthly_price_cny": money_json(self.median_monthly_price_cny),
            "ebbr_url": self.ebbr_url,
        }


@dataclass(frozen=True, slots=True)
class Snapshot:
    providers: tuple[ProviderRow, ...]
    offers: tuple[OfferRow, ...]
    regions: tuple[SummaryRow, ...]
    tags: tuple[SummaryRow, ...]
    generated_at: str
    as_of: str | None
    excluded_suspect_count: int

    def metadata(self) -> dict[str, Any]:
        cny = [row.monthly_price_cny for row in self.offers if _positive(row.monthly_price_cny)]
        usd = [row.monthly_price_usd for row in self.offers if _positive(row.monthly_price_usd)]
        return {
            "source": PUBLIC_ORIGIN,
            "generated_at": self.generated_at,
            "as_of": self.as_of,
            "provider_count": len(self.providers),
            "in_stock_offer_count": len(self.offers),
            "excluded_suspect_count": self.excluded_suspect_count,
            "license": "CC-BY-4.0",
            "min_monthly_price_cny": money_json(min_price(cny)),
            "median_monthly_price_cny": money_json(median_price(cny)),
            "min_monthly_price_usd": money_json(min_price(usd)),
            "median_monthly_price_usd": money_json(median_price(usd)),
            "caveats": list(CAVEATS),
        }


def provider_url(slug: str) -> str:
    return f"{PUBLIC_ORIGIN}/en/providers/{slug}"


def region_url(slug: str) -> str:
    return f"{PUBLIC_ORIGIN}/en/regions/{slug}"


def tag_url(slug: str) -> str:
    return f"{PUBLIC_ORIGIN}/en/tags/{slug}"


def money_json(value: Decimal | None) -> int | float | None:
    if value is None:
        return None
    quantized = value.quantize(_MONEY, rounding=ROUND_HALF_UP)
    if quantized == quantized.to_integral_value():
        return int(quantized)
    return float(quantized)


def money_text(value: Decimal | int | float | None) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, Decimal):
        rendered = money_json(value)
    else:
        rendered = value
    if rendered is None:
        return ""
    if isinstance(rendered, float):
        text = format(Decimal(str(rendered)).quantize(_MONEY, rounding=ROUND_HALF_UP), "f")
        return text.rstrip("0").rstrip(".")
    return str(rendered)


def min_price(values: Sequence[Decimal | None]) -> Decimal | None:
    usable = [value for value in values if _positive(value)]
    if not usable:
        return None
    return min(usable)


def median_price(values: Sequence[Decimal | None]) -> Decimal | None:
    usable = [value for value in values if _positive(value)]
    if not usable:
        return None
    middle = statistics.median(usable)
    if isinstance(middle, Decimal):
        return middle
    return Decimal(str(middle))


def _positive(value: Decimal | None) -> TypeGuard[Decimal]:
    return value is not None and value > 0


def parse_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str) and not value.strip():
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if not number.is_finite():
        return None
    return number


def _text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def _slug(value: Any) -> str | None:
    text = _text(value)
    if text is None:
        return None
    if len(text) > 63 or not text.replace("-", "a").isalnum() or not text[0].isalnum():
        return None
    if text != text.lower() or "--" in text:
        return None
    allowed = set("abcdefghijklmnopqrstuvwxyz0123456789-")
    if any(char not in allowed for char in text):
        return None
    return text


def _spec_int(specs: Any, key: str) -> int | None:
    if not isinstance(specs, dict):
        return None
    raw = specs.get(key)
    if isinstance(raw, dict):
        state = raw.get("state")
        if state not in (None, "known"):
            return None
        raw = raw.get("value")
    if raw is None or isinstance(raw, bool):
        return None
    try:
        number = int(raw)
    except (TypeError, ValueError):
        return None
    if number < 0:
        return None
    return number


def _tag_slugs(item: Mapping[str, Any]) -> tuple[str, ...]:
    found: list[str] = []

    def add(slug: str | None) -> None:
        if slug and slug not in found:
            found.append(slug)

    details = item.get("tag_details")
    if isinstance(details, list):
        for detail in details:
            if isinstance(detail, dict):
                add(_slug(detail.get("slug")))
    tags = item.get("tags")
    if isinstance(tags, list):
        for tag in tags:
            if isinstance(tag, str):
                add(TAG_SLUGS.get(tag))
    routes = item.get("route_tags")
    if isinstance(routes, list):
        for label in routes:
            if isinstance(label, str):
                add(TAG_SLUGS.get(label))
    return tuple(sorted(found))


def _location(item: Mapping[str, Any]) -> tuple[str | None, str | None, str | None]:
    location = item.get("location")
    if not isinstance(location, dict):
        return None, None, None
    country = _slug(location.get("country_slug"))
    city = _slug(location.get("city_slug"))
    return country, country, city


def _usd_price(item: Mapping[str, Any]) -> Decimal | None:
    price = item.get("price")
    if not isinstance(price, dict):
        return None
    fx_state = price.get("fx_state")
    if isinstance(fx_state, str) and fx_state not in {"", "fresh"}:
        return None
    value = parse_decimal(price.get("comparison_monthly_usd"))
    if _positive(value):
        return value
    return None


def _availability(item: Mapping[str, Any]) -> str:
    raw = item.get("availability")
    if isinstance(raw, dict):
        state = raw.get("state")
        return state if isinstance(state, str) else ""
    if isinstance(raw, str):
        return raw
    return ""


def _offer_id(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    if not value or len(value) > 128:
        return None
    allowed = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-")
    if any(char not in allowed for char in value):
        return None
    return value


def normalize_offer(item: Mapping[str, Any]) -> OfferRow | None:
    offer_id = _offer_id(item.get("offer_id"))
    provider_slug = _slug(item.get("provider_slug"))
    if offer_id is None or provider_slug is None:
        return None
    if _availability(item) != "in_stock":
        return None
    price = item.get("price") if isinstance(item.get("price"), dict) else {}
    region, country, city = _location(item)
    name = _text(item.get("provider_name")) or provider_slug
    return OfferRow(
        offer_id=offer_id,
        provider_slug=provider_slug,
        provider_name=name,
        product_name=_text(item.get("product_name")) or "",
        product_type=_text(item.get("product_type")) or "",
        region=region,
        country=country,
        city=city,
        route_tags=_tag_slugs(item),
        cpu=_spec_int(item.get("specifications"), "cpu"),
        ram_mb=_spec_int(item.get("specifications"), "ram_mb"),
        disk_gb=_spec_int(item.get("specifications"), "disk_gb"),
        native_amount=_text(price.get("native_amount")) if isinstance(price, dict) else None,
        native_currency=_text(price.get("native_currency")) if isinstance(price, dict) else None,
        billing_cycle=_text(price.get("billing_cycle")) if isinstance(price, dict) else None,
        monthly_price_cny=parse_decimal(item.get("monthly_price_cny")),
        monthly_price_usd=_usd_price(item),
        availability="in_stock",
        price_updated_at=_text(item.get("price_updated_at")),
        stock_checked_at=_text(item.get("stock_checked_at")),
    )


def catalog_url(base_url: str, cursor: str | None) -> str:
    params = {"availability": "in_stock", "page_size": str(PAGE_SIZE)}
    if cursor:
        params["cursor"] = cursor
    return f"{base_url}/api/v1/catalog?{urllib.parse.urlencode(params)}"


def providers_url(base_url: str) -> str:
    return f"{base_url}/api/v1/sitemap/providers"


def mcp_url(base_url: str) -> str:
    return f"{base_url}/api/mcp"


def sitemap_xml_url(base_url: str) -> str:
    return f"{base_url}/sitemap.xml"


def parse_sitemap_xml_providers(xml_text: str) -> list[dict[str, Any]]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    found: dict[str, str | None] = {}
    for elem in root.iter():
        if not elem.tag.endswith("url"):
            continue
        loc: str | None = None
        lastmod: str | None = None
        for child in elem:
            if child.tag.endswith("loc"):
                loc = _text(child.text)
            elif child.tag.endswith("lastmod"):
                lastmod = _text(child.text)
        if not loc:
            continue
        parsed = urllib.parse.urlparse(loc)
        parts = [part for part in parsed.path.split("/") if part]
        slug: str | None = None
        if len(parts) == 2 and parts[0] == "providers":
            slug = _slug(parts[1])
        elif len(parts) == 3 and parts[0] == "en" and parts[1] == "providers":
            slug = _slug(parts[2])
        if slug is None:
            continue
        prev = found.get(slug)
        found[slug] = _latest(prev, lastmod)
    return [{"provider_slug": slug, "lastmod": lastmod} for slug, lastmod in sorted(found.items())]


def parse_mcp_search_payload(
    payload: Any,
) -> tuple[list[dict[str, Any]], bool]:
    if not isinstance(payload, dict):
        raise ExportError("invalid MCP payload")
    if "error" in payload and payload["error"] is not None:
        raise ExportError("MCP RPC error")
    result = payload.get("result")
    if not isinstance(result, dict):
        raise ExportError("MCP result missing")
    if result.get("isError") is True:
        raise ExportError("MCP tool returned an error")
    structured = result.get("structuredContent")
    if not isinstance(structured, dict):
        content = result.get("content")
        if isinstance(content, list) and content and isinstance(content[0], dict):
            raw_text = content[0].get("text")
            if isinstance(raw_text, str):
                try:
                    parsed = json.loads(raw_text)
                except json.JSONDecodeError as exc:
                    raise ExportError("invalid MCP content JSON") from exc
                if isinstance(parsed, dict):
                    structured = parsed
    if not isinstance(structured, dict) or not isinstance(structured.get("items"), list):
        raise ExportError("MCP search items missing")
    items = [item for item in structured["items"] if isinstance(item, dict)]
    has_more = bool(structured.get("has_more", False))
    return items, has_more


def fetch_catalog_mcp(
    mcp_call: McpCaller, base_url: str, *, page_cap: int
) -> tuple[list[dict[str, Any]], str | None]:
    if page_cap < 1:
        raise ExportError("page cap must be at least 1")
    url = mcp_url(base_url)
    items: list[dict[str, Any]] = []
    page = 1
    while True:
        rpc_body = {
            "jsonrpc": "2.0",
            "id": page,
            "method": "tools/call",
            "params": {
                "name": "search_offers",
                "arguments": {
                    "filter": {"availability": "in_stock"},
                    "sort": "price_cny",
                    "direction": "asc",
                    "page": page,
                    "page_size": PAGE_SIZE,
                },
            },
        }
        page_items, has_more = parse_mcp_search_payload(mcp_call(url, rpc_body))
        items.extend(page_items)
        if not has_more or not page_items:
            break
        if page >= page_cap:
            raise ExportError(f"page cap {page_cap} reached")
        page += 1
    as_of = _latest(
        *(
            _latest(
                _text(item.get("stock_checked_at")),
                _text(item.get("price_updated_at")),
                _text(item.get("last_success_at")),
            )
            for item in items
        )
    )
    return items, as_of


def parse_provider_items(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        raise ExportError("invalid providers payload")
    if payload.get("success") is False:
        raise ExportError("providers request failed")
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    if not isinstance(data, dict):
        raise ExportError("provider items missing")
    items = data.get("items")
    if not isinstance(items, list):
        raise ExportError("provider items missing")
    return [item for item in items if isinstance(item, dict)]


def parse_catalog_payload(
    payload: Any,
) -> tuple[list[dict[str, Any]], str | None, bool, str | None]:
    if not isinstance(payload, dict):
        raise ExportError("invalid catalog payload")
    if payload.get("success") is False:
        raise ExportError("catalog request failed")
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise ExportError("catalog items missing")
    items = [item for item in data["items"] if isinstance(item, dict)]
    raw_meta = payload.get("meta")
    meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
    next_cursor = _text(meta.get("next_cursor"))
    has_more = meta.get("has_more")
    if has_more is None:
        has_more = next_cursor is not None
    raw_catalog = meta.get("catalog")
    catalog: dict[str, Any] = raw_catalog if isinstance(raw_catalog, dict) else {}
    as_of = _text(catalog.get("as_of")) or _text(meta.get("as_of"))
    as_of = as_of or _text(payload.get("latest_observed_at"))
    return items, next_cursor, bool(has_more), as_of


def fetch_providers(fetcher: Fetcher, base_url: str) -> list[dict[str, Any]]:
    return parse_provider_items(fetcher(providers_url(base_url)))


def fetch_catalog(
    fetcher: Fetcher, base_url: str, *, page_cap: int
) -> tuple[list[dict[str, Any]], str | None]:
    if page_cap < 1:
        raise ExportError("page cap must be at least 1")
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    cursor: str | None = None
    as_of: str | None = None
    pages = 0
    while True:
        page_items, next_cursor, has_more, page_as_of = parse_catalog_payload(
            fetcher(catalog_url(base_url, cursor))
        )
        if as_of is None and page_as_of is not None:
            as_of = page_as_of
        items.extend(page_items)
        pages += 1
        if not has_more or next_cursor is None:
            return items, as_of
        if next_cursor in seen or next_cursor == cursor:
            raise ExportError("repeated catalog cursor")
        if pages >= page_cap:
            raise ExportError(f"page cap {page_cap} reached")
        seen.add(next_cursor)
        cursor = next_cursor


def collect_offers(
    raw_items: Sequence[Mapping[str, Any]],
) -> tuple[tuple[OfferRow, ...], int]:
    chosen: dict[str, OfferRow] = {}
    suspect = 0
    seen_suspect: set[str] = set()
    for item in raw_items:
        if _availability(item) != "in_stock":
            continue
        offer_id = _offer_id(item.get("offer_id"))
        if offer_id is None:
            continue
        if offer_id in chosen or offer_id in seen_suspect:
            continue
        if item.get("price_status") == "suspect":
            suspect += 1
            seen_suspect.add(offer_id)
            continue
        row = normalize_offer(item)
        if row is not None:
            chosen[row.offer_id] = row
    ordered = tuple(sorted(chosen.values(), key=lambda row: (row.provider_slug, row.offer_id)))
    return ordered, suspect


def _latest(*stamps: str | None) -> str | None:
    known = [stamp for stamp in stamps if stamp]
    if not known:
        return None
    return max(known)


def build_snapshot(
    provider_items: Sequence[Mapping[str, Any]],
    raw_offers: Sequence[Mapping[str, Any]],
    *,
    generated_at: str,
    as_of: str | None,
) -> Snapshot:
    offers, suspect_count = collect_offers(raw_offers)
    by_provider: dict[str, list[OfferRow]] = {}
    for offer in offers:
        by_provider.setdefault(offer.provider_slug, []).append(offer)

    sitemap: dict[str, Mapping[str, Any]] = {}
    for item in provider_items:
        slug = _slug(item.get("provider_slug"))
        if slug is not None:
            sitemap[slug] = item

    slugs = sorted(set(sitemap) | set(by_provider))
    providers: list[ProviderRow] = []
    for slug in slugs:
        rows = by_provider.get(slug, [])
        source = sitemap.get(slug, {})
        prices = [row.monthly_price_cny for row in rows]
        regions = tuple(sorted({row.region for row in rows if row.region}))
        tags = tuple(sorted({tag for row in rows for tag in row.route_tags}))
        offer_count = source.get("offer_count") if source else None
        count: int | None
        if isinstance(offer_count, bool) or not isinstance(offer_count, int):
            count = None
        else:
            count = offer_count
        observed = _latest(
            *(row.price_updated_at for row in rows),
            *(row.stock_checked_at for row in rows),
        )
        name = _text(source.get("name")) if source else None
        if name is None and rows:
            name = rows[0].provider_name
        providers.append(
            ProviderRow(
                slug=slug,
                name=name or slug,
                offer_count=count,
                in_stock_count=len(rows),
                lowest_monthly_price_cny=min_price(prices),
                median_monthly_price_cny=median_price(prices),
                regions=regions,
                route_tags=tags,
                lastmod=(_text(source.get("lastmod")) if source else None) or observed,
            )
        )
    return Snapshot(
        providers=tuple(providers),
        offers=offers,
        regions=_summarize(offers, lambda row: row.region, region_url),
        tags=_summarize_tags(offers),
        generated_at=generated_at,
        as_of=as_of,
        excluded_suspect_count=suspect_count,
    )


def _summarize(
    offers: Sequence[OfferRow],
    key_of: Callable[[OfferRow], str | None],
    url_of: Callable[[str], str],
) -> tuple[SummaryRow, ...]:
    grouped: dict[str, list[OfferRow]] = {}
    for offer in offers:
        key = key_of(offer)
        if key:
            grouped.setdefault(key, []).append(offer)
    rows: list[SummaryRow] = []
    for key in sorted(grouped):
        bucket = grouped[key]
        prices = [offer.monthly_price_cny for offer in bucket]
        providers = {offer.provider_slug for offer in bucket}
        rows.append(
            SummaryRow(
                key=key,
                in_stock_offers=len(bucket),
                provider_count=len(providers),
                min_monthly_price_cny=min_price(prices),
                median_monthly_price_cny=median_price(prices),
                ebbr_url=url_of(key),
            )
        )
    return tuple(rows)


def _summarize_tags(offers: Sequence[OfferRow]) -> tuple[SummaryRow, ...]:
    grouped: dict[str, list[OfferRow]] = {}
    for offer in offers:
        for tag in offer.route_tags:
            grouped.setdefault(tag, []).append(offer)
    rows: list[SummaryRow] = []
    for tag in sorted(grouped):
        bucket = grouped[tag]
        prices = [offer.monthly_price_cny for offer in bucket]
        rows.append(
            SummaryRow(
                key=tag,
                in_stock_offers=len(bucket),
                provider_count=len({offer.provider_slug for offer in bucket}),
                min_monthly_price_cny=min_price(prices),
                median_monthly_price_cny=median_price(prices),
                ebbr_url=tag_url(tag),
            )
        )
    return tuple(rows)


def _csv_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return money_text(value)
    if isinstance(value, list | tuple):
        return "|".join(str(item) for item in value)
    return str(value)


def write_csv(path: Path, fieldnames: Sequence[str], rows: Sequence[Mapping[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fieldnames), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({name: _csv_cell(row.get(name)) for name in fieldnames})


def write_json(path: Path, payload: Any) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    path.write_text(text, encoding="utf-8")


def write_snapshot(snapshot: Snapshot, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    write_json(out_dir / "providers.json", [row.json_obj() for row in snapshot.providers])
    write_json(out_dir / "offers_in_stock.json", [row.json_obj() for row in snapshot.offers])
    write_json(out_dir / "metadata.json", snapshot.metadata())
    write_csv(
        out_dir / "providers.csv",
        PROVIDER_FIELDS,
        [
            {
                **row.json_obj(),
                "regions": "|".join(row.regions),
                "route_tags": "|".join(row.route_tags),
                "lowest_monthly_price_cny": money_text(row.lowest_monthly_price_cny),
                "median_monthly_price_cny": money_text(row.median_monthly_price_cny),
            }
            for row in snapshot.providers
        ],
    )
    write_csv(
        out_dir / "offers_in_stock.csv",
        OFFER_FIELDS,
        [
            {
                **row.json_obj(),
                "route_tags": "|".join(row.route_tags),
                "monthly_price_cny": money_text(row.monthly_price_cny),
            }
            for row in snapshot.offers
        ],
    )
    write_csv(
        out_dir / "region_summary.csv",
        REGION_FIELDS,
        [
            {
                **row.json_fields("region"),
                "min_monthly_price_cny": money_text(row.min_monthly_price_cny),
                "median_monthly_price_cny": money_text(row.median_monthly_price_cny),
            }
            for row in snapshot.regions
        ],
    )
    write_csv(
        out_dir / "tag_summary.csv",
        TAG_FIELDS,
        [
            {
                **row.json_fields("tag"),
                "min_monthly_price_cny": money_text(row.min_monthly_price_cny),
                "median_monthly_price_cny": money_text(row.median_monthly_price_cny),
            }
            for row in snapshot.tags
        ],
    )


def render_auto_summary(snapshot: Snapshot) -> str:
    meta = snapshot.metadata()
    if meta["in_stock_offer_count"] == 0:
        body = SUMMARY_PLACEHOLDER
    else:
        body = "\n".join(
            [
                "Snapshot of published in-stock server availability from "
                f"[ebbr.dev]({PUBLIC_ORIGIN}).",
                "",
                "| | |",
                "| --- | --- |",
                f"| as_of | {_md(meta['as_of'])} |",
                f"| generated_at | {_md(meta['generated_at'])} |",
                f"| providers | {meta['provider_count']} |",
                f"| in-stock offers | {meta['in_stock_offer_count']} |",
                f"| excluded suspect rows | {meta['excluded_suspect_count']} |",
                "",
                "Min monthly CNY uses positive prices in this snapshot only. "
                "A blank cell was not collected. This is not a market-wide low.",
                "",
                *_table(
                    "Regions",
                    ("Region", "In-stock offers", "Providers", "Min monthly CNY"),
                    _top(snapshot.regions),
                    lambda row: f"[{row.key}]({row.ebbr_url})",
                ),
                "",
                *_table(
                    "Route tags",
                    ("Tag", "In-stock offers", "Providers", "Min monthly CNY"),
                    _top(snapshot.tags),
                    lambda row: f"[{row.key}]({row.ebbr_url})",
                ),
                "",
                *_provider_table(snapshot),
            ]
        )
    return f"{SUMMARY_START}\n{body}\n{SUMMARY_END}"


def _md(value: Any) -> str:
    if value is None or value == "":
        return ""
    return str(value)


def _top(rows: Sequence[SummaryRow], limit: int = 8) -> tuple[SummaryRow, ...]:
    ordered = sorted(rows, key=lambda row: (-row.in_stock_offers, row.key))
    return tuple(ordered[:limit])


def _table(
    title: str,
    headers: tuple[str, str, str, str],
    rows: Sequence[SummaryRow],
    label,
) -> list[str]:
    lines = [
        f"### {title}",
        "",
        f"| {headers[0]} | {headers[1]} | {headers[2]} | {headers[3]} |",
        "| --- | --- | --- | --- |",
    ]
    if not rows:
        lines.append("| | | | |")
        return lines
    for row in rows:
        lines.append(
            f"| {label(row)} | {row.in_stock_offers} | {row.provider_count} | "
            f"{money_text(row.min_monthly_price_cny)} |"
        )
    return lines


def _provider_table(snapshot: Snapshot) -> list[str]:
    ordered = sorted(
        snapshot.providers,
        key=lambda row: (-row.in_stock_count, row.slug),
    )[:8]
    lines = [
        "### Providers",
        "",
        "| Provider | In-stock offers | Min monthly CNY |",
        "| --- | --- | --- |",
    ]
    if not ordered:
        lines.append("| | | |")
        return lines
    for row in ordered:
        lines.append(
            f"| [{row.slug}]({provider_url(row.slug)}) | {row.in_stock_count} | "
            f"{money_text(row.lowest_monthly_price_cny)} |"
        )
    return lines


def replace_auto_summary(text: str, block: str) -> str:
    block = block.strip("\n")
    start = text.find(SUMMARY_START)
    end = text.find(SUMMARY_END)
    if start < 0 or end < start:
        prefix = text
        if prefix and not prefix.endswith("\n"):
            prefix += "\n"
        if prefix and not prefix.endswith("\n\n"):
            prefix += "\n"
        return prefix + block + "\n"
    close = end + len(SUMMARY_END)
    tail = text[close:]
    updated = text[:start] + block + tail
    if not updated.endswith("\n"):
        updated += "\n"
    return updated


def update_readme(path: Path, snapshot: Snapshot) -> None:
    if not path.is_file():
        raise ExportError(f"readme not found: {path}")
    original = path.read_text(encoding="utf-8")
    path.write_text(replace_auto_summary(original, render_auto_summary(snapshot)), encoding="utf-8")


def export_dataset(
    *,
    out_dir: Path,
    fetcher: Fetcher,
    generated_at: str,
    page_cap: int = DEFAULT_PAGE_CAP,
    readme: Path | None = None,
    base_url: str = DEFAULT_BASE_URL,
) -> Snapshot:
    base = _normalize_base_url(base_url)
    providers = fetch_providers(fetcher, base)
    raw_offers, as_of = fetch_catalog(fetcher, base, page_cap=page_cap)
    snapshot = build_snapshot(providers, raw_offers, generated_at=generated_at, as_of=as_of)
    write_snapshot(snapshot, out_dir)
    if readme is not None:
        update_readme(readme, snapshot)
    return snapshot


def export_dataset_mcp(
    *,
    out_dir: Path,
    mcp_call: McpCaller,
    generated_at: str,
    page_cap: int = DEFAULT_PAGE_CAP,
    readme: Path | None = None,
    base_url: str = DEFAULT_BASE_URL,
    fetch_text: TextFetcher | None = None,
) -> Snapshot:
    base = _normalize_base_url(base_url)
    raw_offers, as_of = fetch_catalog_mcp(mcp_call, base, page_cap=page_cap)
    provider_items: list[dict[str, Any]] = []
    if fetch_text is not None:
        try:
            provider_items = parse_sitemap_xml_providers(fetch_text(sitemap_xml_url(base)))
        except ExportError:
            provider_items = []
    snapshot = build_snapshot(provider_items, raw_offers, generated_at=generated_at, as_of=as_of)
    write_snapshot(snapshot, out_dir)
    if readme is not None:
        update_readme(readme, snapshot)
    return snapshot


def _normalize_base_url(base_url: str) -> str:
    parsed = urllib.parse.urlparse(base_url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ExportError("base URL must be http or https")
    return base_url.strip().rstrip("/")


def utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def http_get_json(
    url: str,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    max_bytes: int = DEFAULT_MAX_BYTES,
    retries: int = DEFAULT_RETRIES,
    urlopen: UrlOpen = urllib.request.urlopen,
    sleep: Sleeper = time.sleep,
) -> dict[str, Any]:
    if retries < 0:
        raise ExportError("retries must be >= 0")
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        method="GET",
    )
    attempt = 0
    while True:
        attempt += 1
        try:
            status, body = _read_response(urlopen, request, timeout, max_bytes)
        except ExportError:
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if attempt > retries:
                raise ExportError(f"network error for {url}") from exc
            sleep(min(8.0, 0.4 * attempt))
            continue
        if status == 200:
            return _decode_json(body)
        if _transient_status(status) and attempt <= retries:
            sleep(min(8.0, 0.4 * attempt))
            continue
        raise ExportError(f"HTTP {status} for {url}")


def _transient_status(status: int) -> bool:
    return status in _RETRY_STATUSES or 500 <= status <= 599


def _read_response(
    urlopen: UrlOpen, request: urllib.request.Request, timeout: float, max_bytes: int
) -> tuple[int, bytes]:
    try:
        with urlopen(request, timeout=timeout) as response:
            status = int(getattr(response, "status", None) or getattr(response, "code", 200))
            body = response.read(max_bytes + 1)
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        payload = getattr(exc, "fp", None)
        body = payload.read(max_bytes + 1) if payload is not None else b""
    if len(body) > max_bytes:
        raise ExportError("response too large")
    return status, body


def _decode_json(body: bytes) -> dict[str, Any]:
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ExportError("invalid JSON") from exc
    if not isinstance(payload, dict):
        raise ExportError("invalid JSON")
    return payload


def http_post_json(
    url: str,
    payload: Mapping[str, Any],
    *,
    timeout: float = DEFAULT_TIMEOUT,
    max_bytes: int = DEFAULT_MAX_BYTES,
    retries: int = DEFAULT_RETRIES,
    urlopen: UrlOpen = urllib.request.urlopen,
    sleep: Sleeper = time.sleep,
) -> dict[str, Any]:
    if retries < 0:
        raise ExportError("retries must be >= 0")
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        headers={
            "User-Agent": USER_AGENT,
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        },
        method="POST",
    )
    attempt = 0
    while True:
        attempt += 1
        try:
            status, body = _read_response(urlopen, request, timeout, max_bytes)
        except ExportError:
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if attempt > retries:
                raise ExportError(f"network error for {url}") from exc
            sleep(min(8.0, 0.4 * attempt))
            continue
        if status == 200:
            return _decode_json(body)
        if _transient_status(status) and attempt <= retries:
            sleep(min(8.0, 0.4 * attempt))
            continue
        raise ExportError(f"HTTP {status} for {url}")


def http_get_text(
    url: str,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    max_bytes: int = DEFAULT_MAX_BYTES,
    retries: int = DEFAULT_RETRIES,
    urlopen: UrlOpen = urllib.request.urlopen,
    sleep: Sleeper = time.sleep,
) -> str:
    if retries < 0:
        raise ExportError("retries must be >= 0")
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/xml, text/xml, text/plain"},
        method="GET",
    )
    attempt = 0
    while True:
        attempt += 1
        try:
            status, body = _read_response(urlopen, request, timeout, max_bytes)
        except ExportError:
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if attempt > retries:
                raise ExportError(f"network error for {url}") from exc
            sleep(min(8.0, 0.4 * attempt))
            continue
        if status == 200:
            try:
                return body.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ExportError("invalid UTF-8 response") from exc
        if _transient_status(status) and attempt <= retries:
            sleep(min(8.0, 0.4 * attempt))
            continue
        raise ExportError(f"HTTP {status} for {url}")


def make_http_mcp_caller(
    *,
    timeout: float,
    max_bytes: int,
    retries: int,
    urlopen: UrlOpen = urllib.request.urlopen,
    sleep: Sleeper = time.sleep,
) -> McpCaller:
    def call(url: str, payload: dict[str, Any]) -> dict[str, Any]:
        return http_post_json(
            url,
            payload,
            timeout=timeout,
            max_bytes=max_bytes,
            retries=retries,
            urlopen=urlopen,
            sleep=sleep,
        )

    return call


def make_http_text_fetcher(
    *,
    timeout: float,
    max_bytes: int,
    retries: int,
    urlopen: UrlOpen = urllib.request.urlopen,
    sleep: Sleeper = time.sleep,
) -> TextFetcher:
    def fetch(url: str) -> str:
        return http_get_text(
            url,
            timeout=timeout,
            max_bytes=max_bytes,
            retries=retries,
            urlopen=urlopen,
            sleep=sleep,
        )

    return fetch


def make_http_fetcher(
    *,
    timeout: float,
    max_bytes: int,
    retries: int,
    urlopen: UrlOpen = urllib.request.urlopen,
    sleep: Sleeper = time.sleep,
) -> Fetcher:
    def fetch(url: str) -> dict[str, Any]:
        return http_get_json(
            url,
            timeout=timeout,
            max_bytes=max_bytes,
            retries=retries,
            urlopen=urlopen,
            sleep=sleep,
        )

    return fetch


def make_fixture_fetcher(directory: Path) -> Fetcher:
    sitemap_path = directory / "sitemap_providers.json"
    pages_path = directory / "catalog_pages.json"
    if not sitemap_path.is_file() or not pages_path.is_file():
        raise ExportError("fixtures need sitemap_providers.json and catalog_pages.json")
    sitemap = json.loads(sitemap_path.read_text(encoding="utf-8"))
    pages_payload = json.loads(pages_path.read_text(encoding="utf-8"))
    if isinstance(pages_payload, dict) and isinstance(pages_payload.get("pages"), list):
        pages = pages_payload["pages"]
    elif isinstance(pages_payload, list):
        pages = pages_payload
    else:
        raise ExportError("catalog_pages.json must be a list")
    by_cursor: dict[str | None, dict[str, Any]] = {}
    for page in pages:
        if not isinstance(page, dict):
            raise ExportError("catalog fixture page must be an object")
        cursor = page.get("cursor")
        key = cursor if isinstance(cursor, str) and cursor else None
        if key in by_cursor:
            raise ExportError("duplicate fixture cursor")
        by_cursor[key] = page

    def fetch(url: str) -> dict[str, Any]:
        parsed = urllib.parse.urlparse(url)
        path = parsed.path.rstrip("/")
        if path.endswith("/api/v1/sitemap/providers"):
            if isinstance(sitemap, dict) and ("data" in sitemap or "items" in sitemap):
                return sitemap
            raise ExportError("invalid sitemap fixture")
        if path.endswith("/api/v1/catalog"):
            raw_cursor = urllib.parse.parse_qs(parsed.query).get("cursor", [None])[0]
            cursor = raw_cursor or None
            if cursor not in by_cursor:
                raise ExportError("unknown catalog cursor")
            page = by_cursor[cursor]
            next_cursor = page.get("next_cursor")
            if not isinstance(next_cursor, str) or not next_cursor:
                next_cursor = None
            has_more = page.get("has_more")
            if has_more is None:
                has_more = next_cursor is not None
            meta: dict[str, Any] = {"next_cursor": next_cursor, "has_more": bool(has_more)}
            as_of = page.get("as_of")
            if isinstance(as_of, str) and as_of:
                meta["catalog"] = {"as_of": as_of}
            items = page.get("items")
            if not isinstance(items, list):
                raise ExportError("fixture page items missing")
            return {"success": True, "data": {"items": items}, "meta": meta}
        raise ExportError(f"unexpected fixture URL {path}")

    return fetch


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export the public ebbr availability snapshot.")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--source", choices=("mcp", "api"), default="mcp")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--readme", type=Path, default=None)
    parser.add_argument("--from-fixtures", type=Path, default=None)
    parser.add_argument("--page-cap", type=int, default=DEFAULT_PAGE_CAP)
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
    parser.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES)
    parser.add_argument("--retries", type=int, default=DEFAULT_RETRIES)
    parser.add_argument("--generated-at", default=None)
    args = parser.parse_args(list(argv) if argv is not None else None)
    generated_at = args.generated_at or utc_now()
    try:
        if args.from_fixtures is not None:
            fetcher: Fetcher = make_fixture_fetcher(args.from_fixtures)
            snapshot = export_dataset(
                out_dir=args.out_dir,
                fetcher=fetcher,
                generated_at=generated_at,
                page_cap=args.page_cap,
                readme=args.readme,
                base_url=args.base_url,
            )
        elif args.source == "api":
            fetcher = make_http_fetcher(
                timeout=args.timeout,
                max_bytes=args.max_bytes,
                retries=args.retries,
            )
            snapshot = export_dataset(
                out_dir=args.out_dir,
                fetcher=fetcher,
                generated_at=generated_at,
                page_cap=args.page_cap,
                readme=args.readme,
                base_url=args.base_url,
            )
        else:
            snapshot = export_dataset_mcp(
                out_dir=args.out_dir,
                mcp_call=make_http_mcp_caller(
                    timeout=args.timeout,
                    max_bytes=args.max_bytes,
                    retries=args.retries,
                ),
                fetch_text=make_http_text_fetcher(
                    timeout=args.timeout,
                    max_bytes=args.max_bytes,
                    retries=args.retries,
                ),
                generated_at=generated_at,
                page_cap=args.page_cap,
                readme=args.readme,
                base_url=args.base_url,
            )
    except ExportError as exc:
        print(f"export failed: {exc}", flush=True)
        return 1
    meta = snapshot.metadata()
    print(
        f"wrote {args.out_dir} providers={meta['provider_count']} "
        f"in_stock={meta['in_stock_offer_count']} "
        f"excluded_suspect={meta['excluded_suspect_count']}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
