#!/usr/bin/env python3
"""Extract normalized VPS plans from Firecrawl markdown.

Python 3.12 standard library only. Live mode POSTs to the Firecrawl scrape API.
Credentials come from the environment (FIRECRAWL_API_KEY, optional FIRECRAWL_API_URL).
``--from-fixtures`` replays local JSON and does not open a socket.

Stock is never inferred from order or buy buttons. A plan stays ``unknown``
unless the page text explicitly says it is in stock or out of stock.
Missing specs, locations, and groups stay null.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

USER_AGENT = (
    "open-vps-firecrawl-extract/1.0 "
    "(+https://github.com/schrodinger01/open-vps-availability-data)"
)
DEFAULT_API_URL = "https://api.firecrawl.dev/v2/scrape"
DEFAULT_TIMEOUT = 30.0
DEFAULT_RETRIES = 2
DEFAULT_LIMIT = 15
DEFAULT_MAX_BYTES = 8 * 1024 * 1024
ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TARGETS = ROOT / "examples" / "firecrawl_targets.json"
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
LINK_RE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
ANCHOR_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
LIST_MARKER_RE = re.compile(r"^\s*[-*+]\s+")
FENCE_RE = re.compile(r"```.*?```", re.DOTALL)
COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
SEPARATOR_CELL_RE = re.compile(r":?-{2,}:?")
PRICE_RE = re.compile(
    r"(?<![A-Za-z0-9])"
    r"(?:"
    r"(?P<sym>US\$|USD|CNY|RMB|\$|¥|￥)\s*(?P<amt>\d{1,7}(?:\.\d{1,2})?)(?!\d)"
    r"(?:\s*(?P<cword>元|美元))?"
    r"|"
    r"(?P<amt2>\d{1,7}(?:\.\d{1,2})?)(?!\d)\s*(?P<word>元|美元|USD|CNY|RMB)"
    r")"
    r"(?:"
    r"(?:\s*起)?\s*(?:(?:/|／|每)\s*|\bper\s+)"
    r"(?P<cycle>yearly|annually|annual|year|yr|monthly|month|mo|月|年)"
    r"(?![A-Za-z])"
    r"|"
    r"\s*(?P<cycle_zh>月付|年付|月繳|年繳|月缴|年缴)"
    r")?",
    re.IGNORECASE,
)
ZERO_STOCK_PATTERN = (
    r"(?<![\d.$¥￥/:-])\b0\s*(?:available|in\s+stock)\b|"
    r"(?:剩余|剩餘|库存|庫存)\s*[:：]?\s*0(?![.\d])"
)
POSITIVE_STOCK_PATTERN = (
    r"(?<![\d.$¥￥/:-])\b[1-9]\d{0,5}\s*(?:available|in\s+stock)\b|"
    r"(?:剩余|剩餘|库存|庫存)\s*[:：]?\s*[1-9]\d{0,5}(?![.\d])|"
    r"(?:库存|庫存)\s*不限"
)
OUT_OF_STOCK_RE = re.compile(
    rf"(?i)\bout of stock\b|\bsold out\b|无货|缺货|售罄|已售罄|已售完|{ZERO_STOCK_PATTERN}"
)
# Order / buy buttons are calls to action, not stock statements.
IN_STOCK_RE = re.compile(
    rf"(?i)\bin stock\b|\bavailable now\b|有货|现货|{POSITIVE_STOCK_PATTERN}"
)
STOCK_LABEL_RE = re.compile(
    rf"(?i)\bout of stock\b|\bsold out\b|\bin stock\b|\bavailable now\b|"
    rf"\border now\b|\bbuy now\b|\badd to cart\b|"
    rf"{ZERO_STOCK_PATTERN}|{POSITIVE_STOCK_PATTERN}|"
    r"无货|缺货|售罄|已售罄|已售完|立即购买|立即订购|马上购买|立即下单|有货|现货"
)
LOCATION_ACTION_RE = re.compile(
    r"(?i)^(?:out of stock|sold out|in stock|available now|order|buy now|add to cart|"
    r"立即购买|立即订购|马上购买|立即下单|无货|缺货|售罄|已售罄|已售完|有货|现货)\b"
)
CPU_WORD = r"vcores|vcore|vcpus|vcpu|cpus|cpu|cores|core|processor|处理器|线程核"
CPU_RE = re.compile(
    rf"(?i)(?<!\d)(\d{{1,3}})\s*(?:{CPU_WORD}|核(?!心))(?![A-Za-z])"
)
CPU_PREFIX_RE = re.compile(
    rf"(?i)(?<![A-Za-z])(?:{CPU_WORD})(?![A-Za-z])\s*[:：]?\s*(\d{{1,3}})(?!\d)"
)
EM_UNDERSCORE_RE = re.compile(r"(?<![A-Za-z0-9_])_(?!_)([^_\n]+?)_(?![A-Za-z0-9_])")
EM_STAR_RE = re.compile(r"(?<!\*)\*(?!\*)([^*\n]+?)\*(?!\*)")
CYCLE_LINE_RE = re.compile(
    r"(?i)^(?:(?:per\s+)?(?P<cycle>monthly|month|mo|yearly|annually|annual|year|yr)|"
    r"(?P<cycle_zh>每月|每年|月付|年付|月繳|年繳|月缴|年缴))$"
)
TRAILING_META_LINE_RE = re.compile(
    r"(?i)^(?:(?:pid|sku|id)\s*[:：#]?\s*[a-z0-9._-]+|"
    r"(?:order\s+now|order|buy\s+now|buy|add\s+to\s+cart|deploy(?:\s+vps)?|purchase\s+plan|continue|"
    r"立即购买|立即订购|马上购买|立即下单|购买|选购.*|選擇方案))$",
)
TIER_LABEL_RE = re.compile(
    r"(?i)^raid[-\s]*\d*\s*(?:nvme|ssd|hdd|sata)(?:\s+(?:nvme|ssd|hdd|sata))*$"
)
NOISE_HEADING_RE = re.compile(
    r"(?i)(常见问题|faq|升级项|optional upgrades?|add-?ons?|测速|功能特点)"
)
STARTING_PRICE_RE = re.compile(
    r"(?i)\b(?:vps|hosting|plans?|servers?)\s+from\b|\bfrom\s+(?:us\$|usd|\$|¥|￥)\s*\d"
)
NON_PLAN_RE = re.compile(r"一次性服务费|保证金|额外每|升级项|处罚\s*\d")
ROUTE_GROUPS = ("国际BGP", "精品BGP", "优质BGP")
RAM_AFTER_RE = re.compile(
    r"(?i)(?<!\d)(\d+(?:\.\d+)?)\s*(tb|gb|mb|g|m)\s*(?:ram|memory|内存|內存|記憶體)(?!\s*[:：])"
)
RAM_BEFORE_RE = re.compile(
    r"(?i)(?:ram|memory|内存|內存|記憶體)\s*[:：]?\s*(\d+(?:\.\d+)?)\s*(tb|gb|mb|g|m)\b"
)
RAM_MB_RE = re.compile(r"(?i)(?<!\d)(\d+(?:\.\d+)?)\s*mb\b")
SIZE_RE = re.compile(r"(?i)(?<!\d)(\d+(?:\.\d+)?)\s*(tb|gb|mb|g|m)\b")
DISK_AFTER_RE = re.compile(
    r"(?i)(?<!\d)(\d+(?:\.\d+)?)\s*(tb|gb|g)\s*(?:ssd|nvme|hdd|disk|storage|硬盘|硬盤|硬碟)(?!\s*[:：])"
)
DISK_BEFORE_RE = re.compile(
    r"(?i)(?:ssd|nvme|hdd|disk|storage|硬盘|硬盤|硬碟)\s*[:：]?\s*(\d+(?:\.\d+)?)\s*(tb|gb|g)\b"
)
BANDWIDTH_RE = re.compile(
    r"(?i)("
    r"\d+(?:\.\d+)?\s*(?:tb|gb)\s*(?:transfer|bandwidth|流量|带宽|帶寬)"
    r"(?:\s*@\s*\d+(?:\.\d+)?\s*(?:gb/s|mbps|gbps))?"
    r"|(?:transfer|bandwidth|流量|带宽|帶寬)\s*[:：]?\s*\d+(?:\.\d+)?\s*(?:tb|gb|mbps|gbps)"
    r"|\d+(?:\.\d+)?\s*(?:mbps|gbps)(?:\s*/\s*\d+(?:\.\d+)?\s*(?:tb|gb))?"
    r"|不限流量|unmetered|unlimited(?:\s+(?:monthly\s+)?transfer)?"
    r")"
)
EMPTY_CELL = frozenset(
    {"", "-", "—", "–", "n/a", "na", "none", "null", "暂无", "待定", "/"}
)
GENERIC_GROUPS = frozenset(
    {
        "vps",
        "kvm",
        "kvm vps",
        "plans",
        "pricing",
        "price",
        "vps hosting",
        "overview",
        "products",
        "high volume servers",
    }
)
IGNORED_ROLE = "ignored"
HEADER_ROLES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("ram", ("内存", "記憶體", "memory", "ram")),
    ("cpu", ("processor", "处理器", "vcores", "vcore", "vcpu", "cores", "core", "cpu", "核数")),
    ("disk", ("硬盘", "硬碟", "存储", "磁盘", "磁盤", "nvme", "ssd", "hdd", "storage", "disk")),
    ("bandwidth", ("流量", "带宽", "宽带", "bandwidth", "transfer", "traffic", "端口")),
    ("price", ("价格", "费用", "費用", "月付", "年付", "term", "monthly", "yearly", "price", "pricing", "cost")),
    ("location", ("机房", "地区", "地區", "位置", "datacenter", "data center", "location", "region")),
    ("availability", ("库存", "状态", "狀態", "购买", "订购", "訂購", "availability", "stock", "order")),
    (IGNORED_ROLE, ("ipv4", "ipv6", "ip地址", "ddos", "防御", "ip")),
    ("product_name", ("套餐", "产品", "產品", "方案", "型号", "名称", "名稱", "package", "product", "plan", "name")),
)
LOCATIONS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), label)
    for pattern, label in (
        (r"los angeles", "Los Angeles"),
        (r"new york", "New York"),
        (r"san jose", "San Jose"),
        (r"hong kong", "Hong Kong"),
        (r"dallas", "Dallas"),
        (r"seattle", "Seattle"),
        (r"chicago", "Chicago"),
        (r"miami", "Miami"),
        (r"ashburn", "Ashburn"),
        (r"fremont", "Fremont"),
        (r"frankfurt", "Frankfurt"),
        (r"amsterdam", "Amsterdam"),
        (r"singapore", "Singapore"),
        (r"london", "London"),
        (r"tokyo", "Tokyo"),
        (r"香港", "香港"),
        (r"洛杉矶", "洛杉矶"),
        (r"达拉斯|達拉斯", "达拉斯"),
        (r"纽约|紐約", "纽约"),
        (r"东京|東京", "东京"),
        (r"新加坡", "新加坡"),
        (r"日本", "日本"),
        (r"台湾|台灣", "台湾"),
        (r"\bsea\b", "Seattle"),
        (r"\bdal\b", "Dallas"),
        (r"\bash\b", "Ashburn"),
    )
)
PLAN_FIELDS = (
    "provider_slug",
    "provider_name",
    "source_url",
    "plan_group",
    "product_name",
    "location",
    "cpu",
    "ram_mb",
    "disk_gb",
    "bandwidth",
    "native_amount",
    "native_currency",
    "billing_cycle",
    "availability",
    "observed_at",
    "extraction_method",
)
BASE_CAVEATS = (
    "Amounts, specs, and stock phrases are copied from the page text. "
    "Unstated stock is unknown. Order and buy buttons are not stock. "
    "Unstated specs, locations, and groups are null.",
    "Prices stay in the currency written on the page. They are not converted.",
    "BandwagonHost is not a Firecrawl target. Its catalog is already public JSON "
    "at https://bandwagonhost.com/order/catalog.json.",
    "This extract does not modify data/ or scripts/export_open_vps_dataset.py.",
)
MISSING_KEY_ERROR = (
    "FIRECRAWL_API_KEY is not set. Export it in the environment (see .env.example) "
    "or rerun with --from-fixtures for an offline replay that makes no network calls."
)

UrlOpen = Callable[..., Any]
Sleeper = Callable[[float], None]


class ExtractError(Exception):
    """A vendor page could not be fetched or parsed."""


@dataclass(frozen=True, slots=True)
class Target:
    provider_slug: str
    provider_name: str
    source_url: str


@dataclass(frozen=True, slots=True)
class Price:
    amount: str
    currency: str
    billing_cycle: str | None


@dataclass(frozen=True, slots=True)
class ScrapeResult:
    markdown: str
    status_code: int | None
    credits_used: int | None


@dataclass(frozen=True, slots=True)
class Section:
    heading: str | None
    level: int
    lines: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Plan:
    provider_slug: str
    provider_name: str
    source_url: str
    plan_group: str | None
    product_name: str | None
    location: str | None
    cpu: int | None
    ram_mb: int | None
    disk_gb: int | None
    bandwidth: str | None
    native_amount: str
    native_currency: str
    billing_cycle: str | None
    availability: str
    observed_at: str
    extraction_method: str

    def json_obj(self) -> dict[str, Any]:
        return {
            "provider_slug": self.provider_slug,
            "provider_name": self.provider_name,
            "source_url": self.source_url,
            "plan_group": self.plan_group,
            "product_name": self.product_name,
            "location": self.location,
            "cpu": self.cpu,
            "ram_mb": self.ram_mb,
            "disk_gb": self.disk_gb,
            "bandwidth": self.bandwidth,
            "native_amount": self.native_amount,
            "native_currency": self.native_currency,
            "billing_cycle": self.billing_cycle,
            "availability": self.availability,
            "observed_at": self.observed_at,
            "extraction_method": self.extraction_method,
        }


def utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def strip_md(text: str) -> str:
    text = LINK_RE.sub(r"\1", text)
    text = ANCHOR_RE.sub(r"\1", text)
    text = re.sub(r"(?<=[A-Za-z0-9])\*\*(?=[A-Za-z0-9])", " ", text)
    text = text.replace("**", "").replace("__", "").replace("~~", "").replace("`", "")
    previous = None
    while previous != text:
        previous = text
        text = EM_UNDERSCORE_RE.sub(r"\1", text)
        text = EM_STAR_RE.sub(r"\1", text)
    return text


def squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def clean_text(value: str, *, limit: int = 160) -> str | None:
    text = squash(strip_md(value))
    if text.casefold() in EMPTY_CELL:
        return None
    if len(text) > limit:
        text = text[:limit].rstrip()
    return text or None


def normalize_markdown(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = COMMENT_RE.sub(" ", text)
    text = FENCE_RE.sub(" ", text)
    text = BR_RE.sub(" ", text)
    text = (
        text.replace("&nbsp;", " ")
        .replace("&amp;", "&")
        .replace("&#36;", "$")
        .replace("&yen;", "¥")
    )
    return text


def _header_has(label: str, key: str) -> bool:
    if re.search(r"[A-Za-z]", key):
        return re.search(rf"(?<![a-z]){re.escape(key.casefold())}(?![a-z])", label) is not None
    return key in label


def classify_header(cell: str) -> str | None:
    label = squash(strip_md(cell)).casefold()
    if not label:
        return None
    for role, keys in HEADER_ROLES:
        for key in keys:
            if _header_has(label, key):
                return role
    return None


def is_separator(cells: Sequence[str]) -> bool:
    seen = False
    for cell in cells:
        compact = cell.replace(" ", "")
        if not compact:
            continue
        if SEPARATOR_CELL_RE.fullmatch(compact):
            seen = True
            continue
        return False
    return seen


def split_row(line: str) -> list[str]:
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|"):
        text = text[:-1]
    return [part.replace("\\|", "|").strip() for part in re.split(r"(?<!\\)\|", text)]


def format_amount(token: str) -> str | None:
    if not re.fullmatch(r"\d{1,7}(?:\.\d{1,2})?", token):
        return None
    try:
        value = Decimal(token)
    except InvalidOperation:
        return None
    if not value.is_finite() or value < 0:
        return None
    if "." in token:
        places = len(token.split(".", 1)[1])
        return format(value, f".{places}f")
    return format(value, "f")


def currency_of(sym: str | None, word: str | None) -> str | None:
    token = (sym or word or "").casefold().replace("us$", "usd")
    if token in {"$", "usd", "美元"}:
        return "USD"
    if token in {"¥", "￥", "cny", "rmb", "元"}:
        return "CNY"
    return None


def cycle_of(token: str | None) -> str | None:
    if not token:
        return None
    value = token.casefold()
    if value in {"year", "yr", "yearly", "annually", "annual", "年", "每年", "年付", "年繳", "年缴"}:
        return "yearly"
    if value in {"month", "mo", "monthly", "月", "每月", "月付", "月繳", "月缴"}:
        return "monthly"
    return None


def cycle_from_line(line: str) -> str | None:
    plain = squash(strip_md(line))
    match = CYCLE_LINE_RE.fullmatch(plain)
    if not match:
        return None
    return cycle_of(match.group("cycle") or match.group("cycle_zh"))


def parse_prices(text: str) -> list[Price]:
    prices: list[Price] = []
    seen: set[tuple[str, str, str | None]] = set()
    for match in PRICE_RE.finditer(strip_md(text)):
        token = match.group("amt") or match.group("amt2")
        if token is None:
            continue
        amount = format_amount(token)
        currency = currency_of(match.group("sym"), match.group("word") or match.group("cword"))
        if amount is None or currency is None:
            continue
        cycle = cycle_of(match.group("cycle") or match.group("cycle_zh"))
        key = (amount, currency, cycle)
        if key in seen:
            continue
        seen.add(key)
        prices.append(Price(amount=amount, currency=currency, billing_cycle=cycle))
    return prices


def _scaled_int(number: str, scale: Decimal, *, upper: int) -> int | None:
    try:
        size = Decimal(number)
    except InvalidOperation:
        return None
    if not size.is_finite() or size <= 0:
        return None
    whole = int((size * scale).to_integral_value())
    if whole <= 0 or whole > upper:
        return None
    return whole


def to_mb(number: str, unit: str) -> int | None:
    key = unit.casefold()
    scale = {"mb": Decimal(1), "m": Decimal(1), "gb": Decimal(1024), "g": Decimal(1024)}.get(key)
    if key == "tb":
        scale = Decimal(1024 * 1024)
    if scale is None:
        return None
    return _scaled_int(number, scale, upper=16 * 1024 * 1024)


def to_gb(number: str, unit: str) -> int | None:
    key = unit.casefold()
    if key in {"gb", "g"}:
        scale = Decimal(1)
    elif key == "tb":
        scale = Decimal(1024)
    else:
        return None
    return _scaled_int(number, scale, upper=1024 * 1024)


def parse_cpu(text: str, *, from_column: bool) -> int | None:
    cleaned = strip_md(text)
    match = CPU_RE.search(cleaned) or CPU_PREFIX_RE.search(cleaned)
    if match:
        value = int(match.group(1))
        if 1 <= value <= 256:
            return value
        return None
    if from_column:
        bare = re.fullmatch(r"\s*(\d{1,3})\s*", cleaned)
        if bare:
            value = int(bare.group(1))
            if 1 <= value <= 256:
                return value
    return None


def parse_ram_mb(text: str, *, from_column: bool) -> int | None:
    cleaned = strip_md(text)
    if from_column:
        match = SIZE_RE.search(cleaned)
        if match:
            return to_mb(match.group(1), match.group(2))
        return None
    match = RAM_AFTER_RE.search(cleaned) or RAM_BEFORE_RE.search(cleaned) or RAM_MB_RE.search(cleaned)
    if not match:
        return None
    unit = match.group(2) if match.re is not RAM_MB_RE else "mb"
    return to_mb(match.group(1), unit)


def parse_disk_gb(text: str, *, from_column: bool) -> int | None:
    cleaned = strip_md(text)
    if from_column:
        match = re.search(r"(?i)(?<!\d)(\d+(?:\.\d+)?)\s*(tb|gb|g)\b", cleaned)
        if match:
            return to_gb(match.group(1), match.group(2))
        return None
    match = DISK_AFTER_RE.search(cleaned) or DISK_BEFORE_RE.search(cleaned)
    if not match:
        return None
    return to_gb(match.group(1), match.group(2))


def parse_bandwidth(text: str, *, from_column: bool) -> str | None:
    if from_column:
        return clean_text(text, limit=120)
    match = BANDWIDTH_RE.search(strip_md(text))
    if not match:
        return None
    return squash(match.group(1))[:120]


def locations_in(text: str) -> list[str]:
    visible = strip_md(text)
    found: list[str] = []
    for pattern, label in LOCATIONS:
        if pattern.search(visible) and label not in found:
            found.append(label)
    return found


def location_from_text(text: str) -> str | None:
    found = locations_in(text)
    if len(found) == 1:
        return found[0]
    return None


def format_locations(labels: Sequence[str]) -> str | None:
    if not labels:
        return None
    return " / ".join(labels)


def interpret_location_cell(value: str) -> str | None:
    text = clean_text(value, limit=80)
    if text is None:
        return None
    labels = locations_in(text)
    if labels:
        return format_locations(labels)
    if OUT_OF_STOCK_RE.search(text) or IN_STOCK_RE.search(text) or LOCATION_ACTION_RE.search(text):
        return None
    return text


def availability_of_label(label: str) -> str:
    if OUT_OF_STOCK_RE.search(label):
        return "out_of_stock"
    if IN_STOCK_RE.search(label):
        return "in_stock"
    return "unknown"


def location_actions(text: str) -> list[tuple[str, str]]:
    """One (location, availability) pair per order/stock link that names a place."""

    actions: list[tuple[str, str]] = []
    for match in ANCHOR_RE.finditer(text):
        label = squash(match.group(1))
        if not label or LOCATION_ACTION_RE.search(label) is None:
            continue
        parts = re.split(r"\s*[-–—]\s*", label, maxsplit=1)
        loc_text = parts[1] if len(parts) == 2 else label
        labels = locations_in(loc_text)
        if len(labels) != 1:
            continue
        actions.append((labels[0], availability_of_label(label)))
    return actions


def resolve_availability(row_text: str, heading: str | None) -> str:
    """Use only explicit stock phrases.

    Order, buy, and add-to-cart buttons are not stock. Out-of-stock wording on
    the row wins. A heading can mark the whole group out of stock. In-stock
    requires the row itself to say so.
    """

    visible = squash(strip_md(row_text)).replace("-", " ").replace("—", " ").replace("–", " ")
    head = squash(strip_md(heading or "")).replace("-", " ").replace("—", " ").replace("–", " ")
    if OUT_OF_STOCK_RE.search(visible):
        return "out_of_stock"
    if IN_STOCK_RE.search(visible):
        return "in_stock"
    if OUT_OF_STOCK_RE.search(head):
        return "out_of_stock"
    return "unknown"


def clean_group_name(heading: str | None, level: int) -> str | None:
    if heading is None or level < 1:
        return None
    text = strip_md(heading).replace("—", " ").replace("–", " ").replace("-", " ")
    text = STOCK_LABEL_RE.sub(" ", text)
    text = squash(text).strip(" |:：/()（）")
    if not text or text.casefold() in GENERIC_GROUPS:
        return None
    return text


def split_sections(markdown: str) -> list[Section]:
    sections: list[Section] = []
    heading: str | None = None
    level = 0
    lines: list[str] = []

    def flush() -> None:
        nonlocal heading, level, lines
        if heading is None and not any(line.strip() for line in lines):
            lines = []
            return
        sections.append(Section(heading=heading, level=level, lines=tuple(lines)))
        lines = []

    for raw in normalize_markdown(markdown).splitlines():
        match = HEADING_RE.match(raw.strip())
        if match:
            flush()
            heading = match.group(2).strip()
            level = len(match.group(1))
            continue
        lines.append(raw)
    flush()
    return sections


def _indexes(roles: Sequence[str | None], role: str) -> list[int]:
    return [index for index, item in enumerate(roles) if item == role]


def _cells(row: Sequence[str], indexes: Sequence[int]) -> list[str]:
    return [row[index] for index in indexes if index < len(row)]


def _first_parsed(cells: Sequence[str], parser: Callable[[str], int | None]) -> int | None:
    for cell in cells:
        parsed = parser(cell)
        if parsed is not None:
            return parsed
    return None


def _join_bandwidth(cells: Sequence[str]) -> str | None:
    parts: list[str] = []
    for cell in cells:
        text = parse_bandwidth(cell, from_column=True)
        if text and text not in parts:
            parts.append(text)
    if not parts:
        return None
    return " / ".join(parts)


def _product_name(row: Sequence[str], roles: Sequence[str | None]) -> str | None:
    """Use only a real plan-name column. CPU, IP, and order cells are not names."""

    for cell in _cells(row, _indexes(roles, "product_name")):
        text = clean_text(cell)
        if text is None:
            continue
        stripped = PRICE_RE.sub(" ", strip_md(text))
        stripped = STOCK_LABEL_RE.sub(" ", stripped)
        stripped = squash(stripped).strip(" -—|,/")
        if stripped:
            return stripped[:160]
    return None


def _row_location(row: Sequence[str], roles: Sequence[str | None], heading: str | None, level: int) -> str | None:
    for cell in _cells(row, _indexes(roles, "location")):
        location = interpret_location_cell(cell)
        if location:
            return location
    for index, cell in enumerate(row):
        role = roles[index] if index < len(roles) else None
        if role is not None:
            continue
        labels = locations_in(cell)
        if labels:
            return format_locations(labels)
    if level >= 1 and heading:
        return location_from_text(heading)
    return None


def route_group_from_headers(cells: Sequence[str]) -> str | None:
    for cell in cells:
        text = squash(strip_md(cell))
        for label in ROUTE_GROUPS:
            if label in text:
                return label
    return None


def is_price_heading(heading: str | None) -> bool:
    if not heading:
        return False
    text = squash(strip_md(heading))
    if not parse_prices(text):
        return False
    leftover = squash(PRICE_RE.sub(" ", text)).strip(" -—|,/")
    return leftover == ""


def tier_label_name(line: str) -> str | None:
    text = squash(strip_md(line))
    if text and TIER_LABEL_RE.fullmatch(text):
        return text
    return None


def is_noise_heading(heading: str | None) -> bool:
    if not heading:
        return False
    return NOISE_HEADING_RE.search(squash(strip_md(heading))) is not None


def is_sticky_group_heading(section: Section) -> bool:
    if section.heading is None or section.level < 1 or section.level >= 3:
        return False
    if is_price_heading(section.heading) or is_noise_heading(section.heading):
        return False
    if tier_label_name(section.heading):
        return False
    return clean_group_name(section.heading, section.level) is not None


def body_is_hdd_tier(lines: Sequence[str]) -> bool:
    text = "\n".join(strip_md(line) for line in lines if tier_label_name(line) is None)
    if re.search(r"(?i)\bnvme\b", text):
        return False
    if re.search(r"(?i)\bhdd\b", text):
        return True
    return bool(re.search(r"(?i)\bdisk space\b", text) and re.search(r"(?i)@\s*1\s*gb/s\b", text))


def hdd_group_name(labels: Sequence[str]) -> str:
    for label in labels:
        if re.search(r"(?i)\bhdd\b", label):
            return label
    return "RAID 10 HDD"


def section_promotes_hdd(section: Section, sticky: str | None, tier_labels: Sequence[str]) -> bool:
    if sticky and re.search(r"(?i)\b(hdd|sata|storage)\b", sticky):
        return False
    spec_lines = [line for line in section.lines if tier_label_name(line) is None]
    blob = "\n".join(spec_lines)
    has_price = bool(parse_prices(strip_md(section.heading or ""))) or bool(parse_prices(strip_md(blob)))
    has_table = any(line.strip().startswith("|") for line in section.lines)
    if not has_price and not has_table:
        return False
    return body_is_hdd_tier(spec_lines)


def _plans_from_prices(
    *,
    target: Target,
    observed_at: str,
    plan_group: str | None,
    product_name: str | None,
    location: str | None,
    cpu: int | None,
    ram_mb: int | None,
    disk_gb: int | None,
    bandwidth: str | None,
    prices: Sequence[Price],
    availability: str,
    method: str,
) -> list[Plan]:
    plans: list[Plan] = []
    for price in prices:
        plans.append(
            Plan(
                provider_slug=target.provider_slug,
                provider_name=target.provider_name,
                source_url=target.source_url,
                plan_group=plan_group,
                product_name=product_name,
                location=location,
                cpu=cpu,
                ram_mb=ram_mb,
                disk_gb=disk_gb,
                bandwidth=bandwidth,
                native_amount=price.amount,
                native_currency=price.currency,
                billing_cycle=price.billing_cycle,
                availability=availability,
                observed_at=observed_at,
                extraction_method=method,
            )
        )
    return plans


def parse_table(
    block: Sequence[str],
    *,
    target: Target,
    observed_at: str,
    plan_group: str | None,
    heading: str | None,
    level: int,
) -> list[Plan]:
    rows = [split_row(line) for line in block if line.strip()]
    if len(rows) < 3 or not is_separator(rows[1]):
        return []
    roles = [classify_header(cell) for cell in rows[0]]
    plan_group = route_group_from_headers(rows[0]) or plan_group
    plans: list[Plan] = []
    for row in rows[2:]:
        if not any(cell.strip() for cell in row):
            continue
        if is_separator(row):
            continue
        joined = " ".join(row)
        price_cells = _cells(row, _indexes(roles, "price"))
        prices = parse_prices(" ".join(price_cells)) if price_cells else []
        if not prices:
            prices = parse_prices(joined)
        if not prices:
            continue
        cpu = _first_parsed(_cells(row, _indexes(roles, "cpu")), lambda cell: parse_cpu(cell, from_column=True))
        ram = _first_parsed(_cells(row, _indexes(roles, "ram")), lambda cell: parse_ram_mb(cell, from_column=True))
        disk = _first_parsed(_cells(row, _indexes(roles, "disk")), lambda cell: parse_disk_gb(cell, from_column=True))
        bandwidth = _join_bandwidth(_cells(row, _indexes(roles, "bandwidth")))
        if cpu is None:
            cpu = parse_cpu(joined, from_column=False)
        if ram is None:
            ram = parse_ram_mb(joined, from_column=False)
        if disk is None:
            disk = parse_disk_gb(joined, from_column=False)
        if bandwidth is None:
            bandwidth = parse_bandwidth(joined, from_column=False)
        plans.extend(
            _plans_from_prices(
                target=target,
                observed_at=observed_at,
                plan_group=plan_group,
                product_name=_product_name(row, roles),
                location=_row_location(row, roles, heading, level),
                cpu=cpu,
                ram_mb=ram,
                disk_gb=disk,
                bandwidth=bandwidth,
                prices=prices,
                availability=resolve_availability(joined, heading),
                method="firecrawl_markdown_table",
            )
        )
    return plans


def parse_loose_line(
    line: str,
    *,
    target: Target,
    observed_at: str,
    plan_group: str | None,
    heading: str | None,
    level: int,
) -> list[Plan]:
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return []
    if stripped.startswith("|"):
        cells = split_row(stripped)
        if is_separator(cells):
            return []
        text = " ".join(cells)
    else:
        text = stripped
    prices = parse_prices(text)
    if not prices:
        return []
    visible_for_filter = strip_md(text)
    if STARTING_PRICE_RE.search(visible_for_filter) or NON_PLAN_RE.search(visible_for_filter):
        return []
    method = "firecrawl_markdown_list" if LIST_MARKER_RE.match(line) else "firecrawl_markdown_line"
    visible = strip_md(text)
    name = LIST_MARKER_RE.sub("", visible)
    name = PRICE_RE.sub(" ", name)
    name = STOCK_LABEL_RE.sub(" ", name)
    name = squash(name).strip(" -—|,:/")
    location = location_from_text(heading or "") if level >= 2 and heading else None
    return _plans_from_prices(
        target=target,
        observed_at=observed_at,
        plan_group=plan_group,
        product_name=name[:160] if name else None,
        location=location,
        cpu=parse_cpu(visible, from_column=False),
        ram_mb=parse_ram_mb(visible, from_column=False),
        disk_gb=parse_disk_gb(visible, from_column=False),
        bandwidth=parse_bandwidth(visible, from_column=False),
        prices=prices,
        availability=resolve_availability(visible, heading),
        method=method,
    )


def parse_price_heading_card(
    section: Section,
    *,
    target: Target,
    observed_at: str,
    plan_group: str | None,
) -> list[Plan]:
    """Parse `# $6` / `per month` cards, including one row per location link.

    A price heading is not a plan name and must not replace the active group.
    Order links set the location only. They do not set in_stock.
    """

    if not is_price_heading(section.heading):
        return []
    price_bits = [section.heading or ""]
    spec_lines: list[str] = []
    link_lines: list[str] = []
    for raw in section.lines:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        plain = squash(strip_md(stripped))
        if CYCLE_LINE_RE.fullmatch(plain):
            price_bits.append(stripped)
            continue
        if location_actions(stripped) and not parse_prices(stripped):
            link_lines.append(stripped)
            continue
        spec_lines.append(stripped)
    prices = parse_prices(" ".join(price_bits))
    if not prices:
        return []
    combined = " ".join(strip_md(line) for line in spec_lines)
    cpu = parse_cpu(combined, from_column=False)
    ram = parse_ram_mb(combined, from_column=False)
    disk = parse_disk_gb(combined, from_column=False)
    bandwidth = parse_bandwidth(combined, from_column=False)
    if cpu is None and ram is None and disk is None and bandwidth is None:
        return []
    actions = location_actions("\n".join(link_lines))
    if not actions:
        actions = [
            (
                location_from_text(section.heading or "") or location_from_text(combined),
                resolve_availability(combined, section.heading),
            )
        ]
    plans: list[Plan] = []
    for location, availability in actions:
        plans.extend(
            _plans_from_prices(
                target=target,
                observed_at=observed_at,
                plan_group=plan_group,
                product_name=None,
                location=location,
                cpu=cpu,
                ram_mb=ram,
                disk_gb=disk,
                bandwidth=bandwidth,
                prices=prices,
                availability=availability,
                method="firecrawl_markdown_card",
            )
        )
    return plans


def _apply_fallback_cycle(prices: Sequence[Price], cycle: str | None) -> list[Price]:
    if not cycle:
        return list(prices)
    return [
        Price(
            amount=price.amount,
            currency=price.currency,
            billing_cycle=price.billing_cycle or cycle,
        )
        for price in prices
    ]


def _clean_card_product_name(heading: str) -> str | None:
    text = strip_md(heading).replace("\\|", "|")
    text = STOCK_LABEL_RE.sub(" ", text)
    text = squash(text).strip(" -—–|:：/")
    if not text or text.casefold() in GENERIC_GROUPS:
        return None
    return text[:160]


def _is_standalone_stock_line(line: str) -> bool:
    plain = squash(strip_md(line))
    if not plain or len(plain) > 60:
        return False
    if parse_prices(plain):
        return False
    if (
        parse_cpu(plain, from_column=False) is not None
        or parse_ram_mb(plain, from_column=False) is not None
        or parse_disk_gb(plain, from_column=False) is not None
    ):
        return False
    normalized = plain.replace("-", " ").replace("—", " ").replace("–", " ")
    return bool(OUT_OF_STOCK_RE.search(normalized) or IN_STOCK_RE.search(normalized))


def _is_trailing_meta_or_action_line(line: str) -> bool:
    plain = squash(strip_md(line))
    if not plain or len(plain) > 60:
        return False
    if parse_prices(plain):
        return False
    return TRAILING_META_LINE_RE.fullmatch(plain) is not None


def _is_standalone_price_line(line: str) -> bool:
    plain = squash(strip_md(line))
    if not plain or not parse_prices(plain):
        return False
    if (
        parse_cpu(plain, from_column=False) is not None
        or parse_ram_mb(plain, from_column=False) is not None
        or parse_disk_gb(plain, from_column=False) is not None
        or parse_bandwidth(plain, from_column=False) is not None
    ):
        return False
    leftover = PRICE_RE.sub(" ", plain)
    leftover = squash(leftover).strip(" -—–|,:：/()（）起")
    return leftover == "" or cycle_from_line(leftover) is not None


def _scan_trailing_plan_context(
    lines: Sequence[str],
    start_index: int,
    *,
    skip: set[int],
) -> tuple[str | None, list[str], set[int]]:
    """Collect short cycle, PID/action, and stock lines immediately after a plan's price.

    Stops before any new price, table row, list item, heading, or unrelated text so
    trailing stock markers attach only to the current plan and never bleed forward.
    """

    cycle: str | None = None
    stock_lines: list[str] = []
    consumed: set[int] = set()
    non_empty_seen = 0
    for idx in range(start_index + 1, len(lines)):
        if idx in skip:
            break
        raw = lines[idx]
        stripped = raw.strip()
        if not stripped:
            continue
        if stripped.startswith("#") or stripped.startswith("|") or LIST_MARKER_RE.match(raw):
            break
        if parse_prices(stripped):
            break
        non_empty_seen += 1
        if non_empty_seen > 4:
            break
        found_cycle = cycle_from_line(stripped)
        if found_cycle is not None:
            if cycle is None:
                cycle = found_cycle
            consumed.add(idx)
            continue
        if _is_standalone_stock_line(stripped):
            stock_lines.append(stripped)
            consumed.add(idx)
            continue
        if _is_trailing_meta_or_action_line(stripped):
            consumed.add(idx)
            continue
        break
    return cycle, stock_lines, consumed


def _scan_preceding_bullet_card(
    lines: Sequence[str],
    price_index: int,
    *,
    boundary: int,
    skip: set[int],
) -> tuple[str | None, list[str]]:
    """Collect a contiguous bullet spec block (and optional short title) right above a bare price line."""

    bullet_lines: list[str] = []
    idx = price_index - 1
    while idx > boundary:
        if idx in skip:
            break
        raw = lines[idx]
        stripped = raw.strip()
        if not stripped:
            idx -= 1
            continue
        if LIST_MARKER_RE.match(raw) and not parse_prices(stripped):
            bullet_lines.append(stripped)
            idx -= 1
            continue
        break
    if not bullet_lines:
        return None, []
    bullet_lines.reverse()
    title: str | None = None
    while idx > boundary:
        if idx in skip:
            break
        raw = lines[idx]
        stripped = raw.strip()
        if not stripped:
            idx -= 1
            continue
        plain = squash(strip_md(stripped))
        if (
            not stripped.startswith("#")
            and not stripped.startswith("|")
            and not LIST_MARKER_RE.match(raw)
            and not parse_prices(plain)
            and not _is_standalone_stock_line(stripped)
            and not _is_trailing_meta_or_action_line(stripped)
            and len(plain) <= 60
            and not plain.endswith(("。", ".", "!", "！", "?", "？"))
        ):
            title = plain
        break
    return title, bullet_lines


def parse_card_section(
    section: Section,
    *,
    target: Target,
    observed_at: str,
    plan_group: str | None,
) -> list[Plan]:
    if section.heading is None or section.level < 2 or is_price_heading(section.heading):
        return []
    body_lines = [line.strip() for line in section.lines if line.strip() and not line.strip().startswith("#")]
    if len(body_lines) < 2:
        return []
    price_indexes = [idx for idx, line in enumerate(body_lines) if parse_prices(line)]
    if not price_indexes:
        return []
    price_sets = [tuple(parse_prices(body_lines[idx])) for idx in price_indexes]
    unique_price_sets = list(dict.fromkeys(price_sets))
    if len(unique_price_sets) != 1:
        return []
    prices = list(unique_price_sets[0])
    if not prices:
        return []
    inferred_cycle: str | None = None
    for idx in price_indexes:
        if idx + 1 < len(body_lines):
            inferred_cycle = cycle_from_line(body_lines[idx + 1])
            if inferred_cycle is not None:
                break
    prices = _apply_fallback_cycle(prices, inferred_cycle)
    combined = " ".join(strip_md(line) for line in body_lines)
    cpu = parse_cpu(combined, from_column=False)
    ram = parse_ram_mb(combined, from_column=False)
    disk = parse_disk_gb(combined, from_column=False)
    bandwidth = parse_bandwidth(combined, from_column=False)
    if cpu is None and ram is None and disk is None and bandwidth is None:
        return []
    product_name = _clean_card_product_name(section.heading) or clean_text(section.heading)
    location = location_from_text(section.heading) or location_from_text(combined)
    return _plans_from_prices(
        target=target,
        observed_at=observed_at,
        plan_group=plan_group,
        product_name=product_name,
        location=location,
        cpu=cpu,
        ram_mb=ram,
        disk_gb=disk,
        bandwidth=bandwidth,
        prices=prices,
        availability=resolve_availability(combined, section.heading),
        method="firecrawl_markdown_card",
    )


def parse_section(
    section: Section,
    *,
    target: Target,
    observed_at: str,
    plan_group: str | None = None,
) -> list[Plan]:
    if is_noise_heading(section.heading):
        return []
    plans: list[Plan] = []
    skip: set[int] = set()
    index = 0
    lines = section.lines
    while index < len(lines):
        if lines[index].strip().startswith("|"):
            end = index
            while end < len(lines) and lines[end].strip().startswith("|"):
                end += 1
            parsed = parse_table(
                lines[index:end],
                target=target,
                observed_at=observed_at,
                plan_group=plan_group,
                heading=section.heading,
                level=section.level,
            )
            if parsed:
                plans.extend(parsed)
                skip.update(range(index, end))
            index = end
            continue
        index += 1
    price_plans = parse_price_heading_card(
        section,
        target=target,
        observed_at=observed_at,
        plan_group=plan_group,
    )
    if price_plans:
        return plans + price_plans
    if not plans:
        card_plans = parse_card_section(
            section,
            target=target,
            observed_at=observed_at,
            plan_group=plan_group,
        )
        if card_plans:
            return card_plans
    last_boundary = -1
    for index, line in enumerate(lines):
        if index in skip:
            continue
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if _is_standalone_price_line(stripped):
            prices = parse_prices(stripped)
            trailing_cycle, trailing_stock, consumed = _scan_trailing_plan_context(
                lines,
                index,
                skip=skip,
            )
            prices = _apply_fallback_cycle(prices, trailing_cycle)
            title, bullet_lines = _scan_preceding_bullet_card(
                lines,
                index,
                boundary=last_boundary,
                skip=skip,
            )
            if bullet_lines:
                combined = " ".join(strip_md(item) for item in (*bullet_lines, stripped, *trailing_stock))
                cpu = parse_cpu(combined, from_column=False)
                ram = parse_ram_mb(combined, from_column=False)
                disk = parse_disk_gb(combined, from_column=False)
                bandwidth = parse_bandwidth(combined, from_column=False)
                if cpu is not None or ram is not None or disk is not None or bandwidth is not None:
                    location = (
                        location_from_text(section.heading or "") if section.level >= 2 and section.heading else None
                    ) or location_from_text(combined)
                    plans.extend(
                        _plans_from_prices(
                            target=target,
                            observed_at=observed_at,
                            plan_group=plan_group,
                            product_name=title[:160] if title else None,
                            location=location,
                            cpu=cpu,
                            ram_mb=ram,
                            disk_gb=disk,
                            bandwidth=bandwidth,
                            prices=prices,
                            availability=resolve_availability(combined, section.heading),
                            method="firecrawl_markdown_card",
                        )
                    )
                    skip.update(consumed)
                    last_boundary = max(consumed) if consumed else index
                    continue
            if trailing_cycle or trailing_stock:
                augmented = " ".join(part for part in (stripped, *trailing_stock) if part)
                loose_plans = parse_loose_line(
                    augmented,
                    target=target,
                    observed_at=observed_at,
                    plan_group=plan_group,
                    heading=section.heading,
                    level=section.level,
                )
                if loose_plans:
                    if trailing_cycle:
                        loose_plans = [
                            Plan(
                                provider_slug=plan.provider_slug,
                                provider_name=plan.provider_name,
                                source_url=plan.source_url,
                                plan_group=plan.plan_group,
                                product_name=plan.product_name,
                                location=plan.location,
                                cpu=plan.cpu,
                                ram_mb=plan.ram_mb,
                                disk_gb=plan.disk_gb,
                                bandwidth=plan.bandwidth,
                                native_amount=plan.native_amount,
                                native_currency=plan.native_currency,
                                billing_cycle=plan.billing_cycle or trailing_cycle,
                                availability=plan.availability,
                                observed_at=plan.observed_at,
                                extraction_method=plan.extraction_method,
                            )
                            for plan in loose_plans
                        ]
                    plans.extend(loose_plans)
                    skip.update(consumed)
                    last_boundary = max(consumed) if consumed else index
                    continue
        loose_plans = parse_loose_line(
            line,
            target=target,
            observed_at=observed_at,
            plan_group=plan_group,
            heading=section.heading,
            level=section.level,
        )
        if loose_plans:
            trailing_cycle, trailing_stock, consumed = _scan_trailing_plan_context(
                lines,
                index,
                skip=skip,
            )
            if trailing_stock or trailing_cycle:
                stock_blob = " ".join(trailing_stock)
                updated: list[Plan] = []
                for plan in loose_plans:
                    availability = plan.availability
                    if stock_blob:
                        trailing_avail = resolve_availability(stock_blob, None)
                        if trailing_avail == "out_of_stock" or (
                            availability == "unknown" and trailing_avail == "in_stock"
                        ):
                            availability = trailing_avail
                    updated.append(
                        Plan(
                            provider_slug=plan.provider_slug,
                            provider_name=plan.provider_name,
                            source_url=plan.source_url,
                            plan_group=plan.plan_group,
                            product_name=plan.product_name,
                            location=plan.location,
                            cpu=plan.cpu,
                            ram_mb=plan.ram_mb,
                            disk_gb=plan.disk_gb,
                            bandwidth=plan.bandwidth,
                            native_amount=plan.native_amount,
                            native_currency=plan.native_currency,
                            billing_cycle=plan.billing_cycle or trailing_cycle,
                            availability=availability,
                            observed_at=plan.observed_at,
                            extraction_method=plan.extraction_method,
                        )
                    )
                loose_plans = updated
                skip.update(consumed)
                last_boundary = max(consumed) if consumed else index
            else:
                last_boundary = index
            plans.extend(loose_plans)
    return plans


def dedupe_plans(plans: Sequence[Plan]) -> list[Plan]:
    seen: set[tuple[Any, ...]] = set()
    unique: list[Plan] = []
    for plan in plans:
        key = (
            plan.provider_slug,
            plan.plan_group,
            plan.product_name,
            plan.location,
            plan.cpu,
            plan.ram_mb,
            plan.disk_gb,
            plan.bandwidth,
            plan.native_amount,
            plan.native_currency,
            plan.billing_cycle,
            plan.availability,
        )
        if key in seen:
            continue
        seen.add(key)
        unique.append(plan)
    return unique


def extract_plans(markdown: str, target: Target, *, observed_at: str) -> list[Plan]:
    plans: list[Plan] = []
    sticky: str | None = None
    tier_labels: list[str] = []
    for section in split_sections(markdown):
        if is_noise_heading(section.heading):
            continue
        if is_sticky_group_heading(section):
            sticky = clean_group_name(section.heading, section.level)
        for line in section.lines:
            label = tier_label_name(line)
            if label and label not in tier_labels:
                tier_labels.append(label)
        group = sticky
        # Plain "Disk Space @ 1Gb/s" cards sit under the earlier HDD tier label.
        # Keep them off the NVMe group so the two $6 tiers do not collapse together.
        if section_promotes_hdd(section, sticky, tier_labels):
            group = hdd_group_name(tier_labels)
            sticky = group
        plans.extend(
            parse_section(
                section,
                target=target,
                observed_at=observed_at,
                plan_group=group,
            )
        )
    return dedupe_plans(plans)


def _text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def load_targets(path: Path) -> list[Target]:
    if not path.is_file():
        raise ExtractError(f"targets file not found: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ExtractError(f"targets file is not valid JSON: {path}") from exc
    raw_items: Any
    if isinstance(payload, list):
        raw_items = payload
    elif isinstance(payload, dict) and isinstance(payload.get("targets"), list):
        raw_items = payload["targets"]
    else:
        raise ExtractError("targets file must be a list or an object with a targets list")
    targets: list[Target] = []
    seen: set[str] = set()
    for item in raw_items:
        if not isinstance(item, dict):
            raise ExtractError("each target must be an object")
        slug = _text(item.get("provider_slug") or item.get("slug"))
        name = _text(item.get("provider_name") or item.get("name"))
        url = _text(item.get("url") or item.get("source_url"))
        if slug is None or SLUG_RE.fullmatch(slug) is None:
            raise ExtractError("target provider_slug must be a lowercase slug")
        if name is None:
            raise ExtractError(f"{slug}: provider_name is required")
        parsed = urllib.parse.urlparse(url or "")
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ExtractError(f"{slug}: url must be http or https")
        if slug in seen:
            raise ExtractError(f"duplicate target slug: {slug}")
        seen.add(slug)
        targets.append(Target(provider_slug=slug, provider_name=name, source_url=url or ""))
    if not targets:
        raise ExtractError("targets file is empty")
    return targets


def select_targets(targets: Sequence[Target], providers: Sequence[str] | None, limit: int) -> tuple[list[Target], int]:
    if limit < 1:
        raise ExtractError("limit must be >= 1")
    selected = list(targets)
    if providers:
        wanted = {slug.casefold() for slug in providers if slug.strip()}
        known = {target.provider_slug.casefold() for target in targets}
        unknown = sorted(wanted - known)
        if unknown:
            raise ExtractError("unknown provider slug: " + ", ".join(unknown))
        selected = [target for target in targets if target.provider_slug.casefold() in wanted]
    requested = len(selected)
    return selected[:limit], requested


def _optional_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float) and value.is_integer() and value >= 0:
        return int(value)
    return None


def parse_scrape_payload(payload: Mapping[str, Any], *, secret: str = "") -> ScrapeResult:
    if payload.get("success") is False:
        detail = payload.get("error") or payload.get("message")
        text = detail if isinstance(detail, str) else "Firecrawl reported failure"
        if secret:
            text = text.replace(secret, "[redacted]")
        raise ExtractError(squash(text)[:180] or "Firecrawl reported failure")
    data = payload.get("data")
    if not isinstance(data, dict):
        raise ExtractError("Firecrawl response did not include data.markdown")
    markdown = data.get("markdown")
    if not isinstance(markdown, str) or not markdown.strip():
        raise ExtractError("Firecrawl response did not include data.markdown")
    meta = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    status_code = _optional_int(meta.get("statusCode"))
    if status_code is not None and not 100 <= status_code <= 599:
        status_code = None
    return ScrapeResult(
        markdown=markdown,
        status_code=status_code,
        credits_used=_optional_int(meta.get("creditsUsed")),
    )


def load_fixture(directory: Path, target: Target) -> ScrapeResult:
    path = directory / f"{target.provider_slug}.json"
    if not path.is_file():
        raise ExtractError(f"missing fixture for {target.provider_slug}: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ExtractError(f"fixture is not valid JSON: {path}") from exc
    if not isinstance(payload, dict):
        raise ExtractError(f"fixture must be a JSON object: {path}")
    return parse_scrape_payload(payload)


def public_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    if not (parsed.username or parsed.password):
        return url
    host = parsed.hostname or ""
    if parsed.port:
        host = f"{host}:{parsed.port}"
    return urllib.parse.urlunparse(parsed._replace(netloc=host))


def scrape_body(url: str) -> dict[str, Any]:
    return {"url": url, "formats": ["markdown"], "onlyMainContent": True}


def _transient_status(status: int) -> bool:
    return status in {408, 429} or 500 <= status <= 599


def _error_detail(body: bytes, secret: str) -> str | None:
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    raw = payload.get("error") or payload.get("message")
    if not isinstance(raw, str):
        return None
    text = squash(raw)
    if secret:
        text = text.replace(secret, "[redacted]")
    return text[:180] or None


def _read_response(urlopen: UrlOpen, request: urllib.request.Request, timeout: float, max_bytes: int) -> tuple[int, bytes]:
    try:
        with urlopen(request, timeout=timeout) as response:
            status = int(getattr(response, "status", None) or getattr(response, "code", 200))
            body = response.read(max_bytes + 1)
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        payload = getattr(exc, "fp", None)
        body = payload.read(max_bytes + 1) if payload is not None else b""
    if len(body) > max_bytes:
        raise ExtractError("response too large")
    return status, body


def scrape_markdown(
    url: str,
    *,
    api_key: str,
    api_url: str,
    timeout: float,
    retries: int = DEFAULT_RETRIES,
    max_bytes: int = DEFAULT_MAX_BYTES,
    urlopen: UrlOpen | None = None,
    sleep: Sleeper | None = None,
) -> ScrapeResult:
    if not api_key.strip():
        raise ExtractError(MISSING_KEY_ERROR)
    if retries < 0:
        raise ExtractError("retries must be >= 0")
    opener = urllib.request.urlopen if urlopen is None else urlopen
    sleeper = time.sleep if sleep is None else sleep
    request = urllib.request.Request(
        api_url,
        data=json.dumps(scrape_body(url), ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    attempt = 0
    while True:
        attempt += 1
        try:
            status, body = _read_response(opener, request, timeout, max_bytes)
        except ExtractError:
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if attempt > retries:
                raise ExtractError(f"network error for {public_url(api_url)}") from exc
            sleeper(min(8.0, 0.4 * attempt))
            continue
        if status == 200:
            try:
                payload = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ExtractError("invalid JSON from Firecrawl") from exc
            if not isinstance(payload, dict):
                raise ExtractError("invalid JSON from Firecrawl")
            return parse_scrape_payload(payload, secret=api_key)
        detail = _error_detail(body, api_key)
        if _transient_status(status) and attempt <= retries:
            sleeper(min(8.0, 0.4 * attempt))
            continue
        message = f"HTTP {status} for {public_url(api_url)}"
        if detail:
            message = f"{message}: {detail}"
        raise ExtractError(message)


def resolve_api_key() -> str:
    key = os.environ.get("FIRECRAWL_API_KEY", "").strip()
    if not key:
        raise ExtractError(MISSING_KEY_ERROR)
    return key


def resolve_api_url() -> str:
    raw = os.environ.get("FIRECRAWL_API_URL", "").strip() or DEFAULT_API_URL
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ExtractError("FIRECRAWL_API_URL must be an http or https URL")
    return raw


@dataclass(frozen=True, slots=True)
class TargetResult:
    target: Target
    plans: tuple[Plan, ...]
    credits_used: int | None
    page_status_code: int | None


def extract_target(target: Target, scraped: ScrapeResult, *, observed_at: str) -> TargetResult:
    plans = extract_plans(scraped.markdown, target, observed_at=observed_at)
    return TargetResult(
        target=target,
        plans=tuple(plans),
        credits_used=scraped.credits_used,
        page_status_code=scraped.status_code,
    )


def build_report(
    results: Sequence[TargetResult],
    *,
    mode: str,
    generated_at: str,
    targets_requested: int,
    limit: int,
) -> dict[str, Any]:
    plans = [plan.json_obj() for result in results for plan in result.plans]
    reported = [result.credits_used for result in results if result.credits_used is not None]
    caveats = list(BASE_CAVEATS)
    if mode == "fixtures":
        caveats.insert(
            0,
            "mode is fixtures: this file replays saved real Firecrawl v2 scrape responses "
            "(onlyMainContent true, 1 credit per page) from examples/fixtures and did not call the network.",
        )
    else:
        caveats.insert(
            0,
            "mode is live: each processed target was POSTed to the Firecrawl scrape API.",
        )
    processed = len(results)
    if processed < targets_requested:
        skipped = targets_requested - processed
        caveats.append(
            f"Stopped after {processed} target(s) because --limit is {limit}. "
            f"{skipped} matched target(s) were not fetched."
        )
    return {
        "metadata": {
            "mode": mode,
            "generated_at": generated_at,
            "targets_requested": targets_requested,
            "targets_processed": processed,
            "plans_extracted": len(plans),
            "credits_used_reported": sum(reported) if reported else None,
            "caveats": caveats,
        },
        "targets": [
            {
                "provider_slug": result.target.provider_slug,
                "provider_name": result.target.provider_name,
                "source_url": result.target.source_url,
                "plans_extracted": len(result.plans),
                "credits_used": result.credits_used,
                "page_status_code": result.page_status_code,
            }
            for result in results
        ],
        "plans": plans,
    }


def run_extract(
    *,
    targets_path: Path,
    fixtures_dir: Path | None,
    providers: Sequence[str] | None,
    limit: int,
    timeout: float,
    generated_at: str | None = None,
    api_key: str | None = None,
    api_url: str | None = None,
    retries: int = DEFAULT_RETRIES,
    urlopen: UrlOpen | None = None,
    sleep: Sleeper | None = None,
) -> dict[str, Any]:
    if not math.isfinite(timeout) or timeout <= 0:
        raise ExtractError("timeout must be > 0")
    observed_at = generated_at or utc_now()
    chosen, requested = select_targets(load_targets(targets_path), providers, limit)
    mode = "fixtures" if fixtures_dir is not None else "live"
    if fixtures_dir is not None:
        if not fixtures_dir.is_dir():
            raise ExtractError(f"fixtures directory not found: {fixtures_dir}")

        def fetch(target: Target) -> ScrapeResult:
            return load_fixture(fixtures_dir, target)

    else:
        key = resolve_api_key() if api_key is None else api_key.strip()
        if not key:
            raise ExtractError(MISSING_KEY_ERROR)
        endpoint = api_url or resolve_api_url()

        def fetch(target: Target) -> ScrapeResult:
            return scrape_markdown(
                target.source_url,
                api_key=key,
                api_url=endpoint,
                timeout=timeout,
                retries=retries,
                urlopen=urlopen,
                sleep=sleep,
            )

    results: list[TargetResult] = []
    for target in chosen:
        try:
            scraped = fetch(target)
        except ExtractError as exc:
            raise ExtractError(f"{target.provider_slug}: {exc}") from exc
        results.append(extract_target(target, scraped, observed_at=observed_at))
    return build_report(
        results,
        mode=mode,
        generated_at=observed_at,
        targets_requested=requested,
        limit=limit,
    )


def render_json(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_json(payload), encoding="utf-8")


def write_csv(path: Path, plans: Sequence[Mapping[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=PLAN_FIELDS, lineterminator="\n")
        writer.writeheader()
        for plan in plans:
            writer.writerow(
                {field: "" if plan.get(field) is None else str(plan.get(field)) for field in PLAN_FIELDS}
            )


def _positive_int(raw: str) -> int:
    try:
        value = int(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected an integer >= 1") from exc
    if value < 1:
        raise argparse.ArgumentTypeError("must be >= 1")
    return value


def _positive_float(raw: str) -> float:
    try:
        value = float(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected a number > 0") from exc
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError("must be > 0")
    return value


def _parse_provider_args(values: Sequence[str] | None) -> list[str] | None:
    if not values:
        return None
    slugs: list[str] = []
    for value in values:
        for part in value.split(","):
            slug = part.strip().casefold()
            if slug and slug not in slugs:
                slugs.append(slug)
    return slugs or None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Extract VPS plans from Firecrawl markdown. "
            "Defaults to the 15 sample targets (capped by --limit, default 15) "
            "and refuses a missing API key in live mode."
        )
    )
    parser.add_argument("--targets", type=Path, default=DEFAULT_TARGETS)
    parser.add_argument("--limit", type=_positive_int, default=DEFAULT_LIMIT)
    parser.add_argument("--provider", action="append", default=None, help="Slug filter. Repeatable.")
    parser.add_argument("--from-fixtures", type=Path, default=None)
    parser.add_argument("--out-json", type=Path, default=None)
    parser.add_argument("--out-csv", type=Path, default=None)
    parser.add_argument("--timeout", type=_positive_float, default=DEFAULT_TIMEOUT)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        payload = run_extract(
            targets_path=args.targets,
            fixtures_dir=args.from_fixtures,
            providers=_parse_provider_args(args.provider),
            limit=args.limit,
            timeout=args.timeout,
        )
    except ExtractError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    rendered = render_json(payload)
    if args.out_json is None:
        sys.stdout.write(rendered)
    else:
        write_json(args.out_json, payload)
    if args.out_csv is not None:
        write_csv(args.out_csv, payload["plans"])
    metadata = payload["metadata"]
    print(
        f"extracted {metadata['plans_extracted']} plans from "
        f"{metadata['targets_processed']} target(s) [{metadata['mode']}]",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
