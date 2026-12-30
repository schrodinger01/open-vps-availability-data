"""Offline tests for the Firecrawl vendor plan extractor.

No test opens a socket. Live-client cases pass a fake urllib opener.
"""

from __future__ import annotations

import csv
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from email.message import EmailMessage
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "firecrawl_extract_plans.py"
FIXTURES = REPO / "examples" / "fixtures"
TARGETS = REPO / "examples" / "firecrawl_targets.json"
SAMPLE = REPO / "examples" / "firecrawl_sample_output.json"

PLAN_FIELDS = [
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
]
METADATA_FIELDS = [
    "mode",
    "generated_at",
    "targets_requested",
    "targets_processed",
    "plans_extracted",
    "credits_used_reported",
    "caveats",
]
STAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def load_module():
    spec = importlib.util.spec_from_file_location("firecrawl_extract_plans", SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load firecrawl_extract_plans")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


MOD = load_module()


class Response:
    def __init__(self, status: int, body: bytes):
        self.status = status
        self.code = status
        self._body = body

    def read(self, amt: int = -1) -> bytes:
        if amt is None or amt < 0:
            data, self._body = self._body, b""
            return data
        data, self._body = self._body[:amt], self._body[amt:]
        return data

    def __enter__(self) -> Response:
        return self

    def __exit__(self, *exc: object) -> bool:
        return False


def http_error(url: str, status: int, body: bytes) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(url, status, "error", EmailMessage(), io.BytesIO(body))


def scrape_body(markdown: str, *, credits: int = 1, status_code: int = 200) -> bytes:
    return json.dumps(
        {
            "success": True,
            "data": {
                "markdown": markdown,
                "metadata": {
                    "sourceURL": "https://example.com/vps",
                    "statusCode": status_code,
                    "creditsUsed": credits,
                },
            },
        }
    ).encode()


def run_cli(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )


def blank_times(payload: dict) -> dict:
    body = json.loads(json.dumps(payload))
    body["metadata"]["generated_at"] = "TIME"
    for plan in body["plans"]:
        plan["observed_at"] = "TIME"
    return body


class ExtractCliTests(unittest.TestCase):
    def test_from_fixtures_writes_json_and_csv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_json = Path(tmp) / "out.json"
            out_csv = Path(tmp) / "out.csv"
            proc = run_cli(
                [
                    "--from-fixtures",
                    str(FIXTURES),
                    "--out-json",
                    str(out_json),
                    "--out-csv",
                    str(out_csv),
                ]
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(list(payload), ["metadata", "targets", "plans"])
            self.assertEqual(list(payload["metadata"]), METADATA_FIELDS)
            self.assertEqual(payload["metadata"]["mode"], "fixtures")
            self.assertRegex(payload["metadata"]["generated_at"], STAMP_RE)
            self.assertEqual(payload["metadata"]["targets_requested"], 15)
            self.assertEqual(payload["metadata"]["targets_processed"], 15)
            self.assertEqual(payload["metadata"]["plans_extracted"], len(payload["plans"]))
            self.assertEqual(payload["metadata"]["credits_used_reported"], 15)
            self.assertIsInstance(payload["metadata"]["caveats"], list)
            self.assertTrue(payload["metadata"]["caveats"])
            self.assertTrue(any("fixtures" in item for item in payload["metadata"]["caveats"]))
            self.assertTrue(all(isinstance(item, str) and item for item in payload["metadata"]["caveats"]))
            self.assertEqual(
                [item["provider_slug"] for item in payload["targets"]],
                [
                    "racknerd",
                    "spartanhost",
                    "yecaoyun",
                    "evoxt",
                    "greencloudvps",
                    "orangevps",
                    "dedione",
                    "bagevm",
                    "cloudcone",
                    "zgovps",
                    "dogyun",
                    "liuliuyun",
                    "digitalvirt",
                    "ygvps",
                    "yinnet",
                ],
            )
            self.assertEqual(sum(item["plans_extracted"] for item in payload["targets"]), len(payload["plans"]))
            for item in payload["targets"]:
                self.assertEqual(item["credits_used"], 1)
                self.assertEqual(item["page_status_code"], 200)
            for plan in payload["plans"]:
                self.assertEqual(list(plan), PLAN_FIELDS)
                self.assertEqual(plan["observed_at"], payload["metadata"]["generated_at"])
                self.assertIn(plan["availability"], {"in_stock", "out_of_stock", "unknown"})
                self.assertIn(
                    plan["extraction_method"],
                    {
                        "firecrawl_markdown_table",
                        "firecrawl_markdown_card",
                        "firecrawl_markdown_list",
                        "firecrawl_markdown_line",
                    },
                )
            with out_csv.open(encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(list(rows[0]), PLAN_FIELDS)
            self.assertEqual(len(rows), len(payload["plans"]))
            self.assertEqual(rows[0]["provider_slug"], "racknerd")
            self.assertEqual(rows[0]["native_amount"], payload["plans"][0]["native_amount"])

    def test_racknerd_cycles_and_unknown_stock(self) -> None:
        payload = self._extract()
        plans = [plan for plan in payload["plans"] if plan["provider_slug"] == "racknerd"]
        self.assertEqual(
            [
                (
                    plan["product_name"],
                    plan["cpu"],
                    plan["ram_mb"],
                    plan["disk_gb"],
                    plan["bandwidth"],
                    plan["native_amount"],
                    plan["billing_cycle"],
                    plan["availability"],
                    plan["location"],
                    plan["plan_group"],
                )
                for plan in plans
            ],
            [
                ("512 MB RAM", 1, 512, 30, "500 GB @ 1Gbps", "26.99", "yearly", "unknown", None, None),
                ("1 GB RAM", 2, 1024, 50, "1 TB @ 1Gbps", "17.99", "monthly", "unknown", None, None),
                ("2 GB RAM", 3, 2048, 75, "2 TB @ 1Gbps", "20.59", "monthly", "unknown", None, None),
                ("4 GB RAM", 4, 4096, 130, "3 TB @ 1Gbps", "24.59", "monthly", "unknown", None, None),
                ("6 GB RAM", 5, 6144, 170, "4 TB @ 1Gbps", "27.59", "monthly", "unknown", None, None),
                ("8 GB RAM", 6, 8192, 220, "5 TB @ 1Gbps", "36.59", "monthly", "unknown", None, None),
                ("12 GB RAM", 7, 12288, 300, "6 TB @ 1Gbps", "55.99", "monthly", "unknown", None, None),
            ],
        )
        self.assertTrue(all(plan["native_currency"] == "USD" for plan in plans))
        self.assertEqual({plan["source_url"] for plan in plans}, {"https://www.racknerd.com/kvm-vps"})
        self.assertTrue(all("_" not in (plan["product_name"] or "") for plan in plans))
        self.assertEqual(sum(plan["availability"] == "in_stock" for plan in plans), 0)
        markdown = json.loads((FIXTURES / "racknerd.json").read_text(encoding="utf-8"))["data"]["markdown"]
        self.assertIn("ORDER NOW", markdown)
        self.assertIn("_512_ MB RAM", markdown)

    def test_spartanhost_stock_and_groups(self) -> None:
        payload = self._extract()
        plans = [plan for plan in payload["plans"] if plan["provider_slug"] == "spartanhost"]
        amd = "DDOS PROTECTED AMD RYZEN PREMIUM KVM VPS"
        hdd = "RAID 10 HDD"
        storage = "RAID 10 SATA DALLAS KVM STORAGE SERVERS"
        e5 = "DDOS PROTECTED DALLAS AND SEATTLE E5 KVM VIRTUAL SERVERS"
        self.assertEqual(len(plans), 43)
        self.assertEqual(sum(plan["extraction_method"] == "firecrawl_markdown_card" for plan in plans), 24)
        self.assertEqual(sum(plan["extraction_method"] == "firecrawl_markdown_table" for plan in plans), 19)
        self.assertEqual(
            {plan["plan_group"]: sum(item["plan_group"] == plan["plan_group"] for item in plans) for plan in plans},
            {amd: 17, hdd: 7, storage: 5, e5: 14},
        )
        self.assertTrue(all(plan["product_name"] is None for plan in plans))
        self.assertTrue(all(plan["native_currency"] == "USD" for plan in plans))
        self.assertTrue(all(plan["billing_cycle"] == "monthly" for plan in plans))
        self.assertEqual({plan["source_url"] for plan in plans}, {"https://spartanhost.org/vps"})
        self.assertEqual(sum(plan["availability"] == "in_stock" for plan in plans), 0)
        self.assertEqual(sum(plan["availability"] == "out_of_stock" for plan in plans), 4)
        oos = [plan for plan in plans if plan["availability"] == "out_of_stock"]
        self.assertEqual(
            [(plan["plan_group"], plan["native_amount"], plan["location"], plan["disk_gb"], plan["ram_mb"]) for plan in oos],
            [
                (amd, "6", "Seattle", 25, 1024),
                (amd, "12", "Seattle", 50, 2048),
                (amd, "18", "Seattle", 75, 3072),
                (e5, "5", "Seattle", 15, 1024),
            ],
        )
        cards = [plan for plan in plans if plan["extraction_method"] == "firecrawl_markdown_card"]
        self.assertEqual(
            [(plan["native_amount"], plan["location"], plan["availability"]) for plan in cards if plan["native_amount"] == "6" and plan["plan_group"] == amd],
            [("6", "Seattle", "out_of_stock"), ("6", "Dallas", "unknown"), ("6", "Ashburn", "unknown")],
        )
        hdd_cards = [plan for plan in cards if plan["plan_group"] == hdd]
        self.assertEqual(
            [(plan["native_amount"], plan["cpu"], plan["ram_mb"], plan["disk_gb"], plan["bandwidth"], plan["location"]) for plan in hdd_cards],
            [
                ("6", 2, 1024, 50, "2000GB Transfer @ 1Gb/s", "Seattle"),
                ("12", 3, 2048, 100, "3000GB Transfer @ 1Gb/s", "Seattle"),
                ("18", 3, 3072, 150, "4000GB Transfer @ 1Gb/s", "Seattle"),
                ("24", 4, 4096, 200, "5000GB Transfer @ 1Gb/s", "Seattle"),
            ],
        )
        self.assertTrue(all(plan["availability"] == "unknown" for plan in hdd_cards))
        tables = [plan for plan in plans if plan["extraction_method"] == "firecrawl_markdown_table"]
        nvme_hv = [plan for plan in tables if plan["plan_group"] == amd]
        hdd_hv = [plan for plan in tables if plan["plan_group"] == hdd]
        storage_rows = [plan for plan in tables if plan["plan_group"] == storage]
        e5_hv = [plan for plan in tables if plan["plan_group"] == e5]
        self.assertEqual([plan["native_amount"] for plan in nvme_hv], ["36.00", "48.00", "60.00", "96.00", "192.00"])
        self.assertEqual([plan["ram_mb"] for plan in nvme_hv], [6144, 8192, 10240, 16384, 32768])
        self.assertEqual([plan["disk_gb"] for plan in nvme_hv], [150, 200, 250, 400, 800])
        self.assertEqual([plan["cpu"] for plan in nvme_hv], [4, 5, 5, 6, 8])
        self.assertTrue(all(plan["location"] == "Seattle / Dallas / Ashburn" for plan in nvme_hv))
        self.assertEqual([plan["native_amount"] for plan in hdd_hv], ["36.00", "48.00", "60.00"])
        self.assertEqual([plan["ram_mb"] for plan in hdd_hv], [6144, 8192, 10240])
        self.assertEqual([plan["disk_gb"] for plan in hdd_hv], [300, 400, 500])
        self.assertTrue(all(plan["cpu"] == 4 and plan["location"] == "Seattle" for plan in hdd_hv))
        self.assertEqual([plan["native_amount"] for plan in storage_rows], ["6.00", "7.50", "9.00", "10.50", "12.00"])
        self.assertEqual([plan["disk_gb"] for plan in storage_rows], [1000, 1250, 1500, 1750, 2000])
        self.assertTrue(all(plan["cpu"] == 1 and plan["ram_mb"] == 1024 and plan["location"] == "Dallas" for plan in storage_rows))
        self.assertEqual([plan["native_amount"] for plan in e5_hv], ["30.00", "40.00", "50.00", "80.00", "100.00", "115.00"])
        self.assertEqual([plan["ram_mb"] for plan in e5_hv], [6144, 8192, 10240, 16384, 20480, 23552])
        self.assertEqual([plan["disk_gb"] for plan in e5_hv], [90, 120, 150, 240, 300, 345])
        self.assertEqual([plan["cpu"] for plan in e5_hv], [4, 5, 5, 6, 7, 8])
        self.assertTrue(all(plan["location"] == "Seattle / Dallas" for plan in e5_hv))
        self.assertTrue(all(plan["availability"] == "unknown" for plan in tables))
        blob = json.dumps(plans)
        for noise in ("910-5858", "sales@spartanhost.net", "VirtFusion", "control panel", "vCore", "Processor", "IPv4"):
            self.assertNotIn(noise, blob)

    def test_yecaoyun_cny_groups_and_nulls(self) -> None:
        payload = self._extract()
        plans = [plan for plan in payload["plans"] if plan["provider_slug"] == "yecaoyun"]
        self.assertEqual(len(plans), 27)
        self.assertTrue(all(plan["native_currency"] == "CNY" for plan in plans))
        self.assertTrue(all(plan["billing_cycle"] == "monthly" for plan in plans))
        self.assertTrue(all(plan["availability"] == "unknown" for plan in plans))
        self.assertTrue(all(plan["product_name"] is None for plan in plans))
        self.assertTrue(all(plan["location"] == "香港" for plan in plans))
        self.assertEqual({plan["source_url"] for plan in plans}, {"https://www.yecaoyun.com/Virtual/hk_amd_vps.html"})
        self.assertEqual({plan["provider_name"] for plan in plans}, {"野草云"})
        self.assertEqual(sum(plan["availability"] == "in_stock" for plan in plans), 0)
        cpus = [1, 1, 2, 2, 4, 6, 8, 16, 16]
        rams = [1024, 2048, 4096, 8192, 8192, 10240, 16384, 32768, 65536]
        disks = [15, 15, 30, 40, 70, 100, 130, 160, 190]
        youzhi_bw = [
            "100Mbps/600GB",
            "100Mbps/600GB",
            "100Mbps/800GB",
            "100Mbps/1000GB",
            "100Mbps/1500GB",
            "100Mbps/2000GB",
            "100Mbps/3000GB",
            "100Mbps/4000GB",
            "100Mbps/5000GB",
        ]
        guoji_bw = [
            "300Mbps/1TB",
            "300Mbps/1TB",
            "300Mbps/2TB",
            "300Mbps/3TB",
            "300Mbps/4TB",
            "300Mbps/6TB",
            "300Mbps/8TB",
            "300Mbps/10TB",
            "300Mbps/12TB",
        ]
        expected = {
            "优质BGP": (["22", "26", "36", "59", "69", "109", "159", "329", "479"], youzhi_bw),
            "精品BGP": (["29", "35", "48", "79", "92", "145", "211", "438", "638"], youzhi_bw),
            "国际BGP": (["22", "26", "36", "59", "69", "109", "159", "329", "479"], guoji_bw),
        }
        for group, (amounts, bandwidths) in expected.items():
            rows = [plan for plan in plans if plan["plan_group"] == group]
            self.assertEqual(len(rows), 9, group)
            self.assertEqual([plan["native_amount"] for plan in rows], amounts)
            self.assertEqual([plan["cpu"] for plan in rows], cpus)
            self.assertEqual([plan["ram_mb"] for plan in rows], rams)
            self.assertEqual([plan["disk_gb"] for plan in rows], disks)
            self.assertEqual([plan["bandwidth"] for plan in rows], bandwidths)
        amounts = {plan["native_amount"] for plan in plans}
        for stray in ("1", "20", "50", "100"):
            self.assertNotIn(stray, amounts)
        self.assertTrue(all(plan["native_currency"] != "USD" for plan in plans))
        markdown = json.loads((FIXTURES / "yecaoyun.json").read_text(encoding="utf-8"))["data"]["markdown"]
        self.assertIn("立即购买", markdown)
        self.assertIn("套餐可选升级项", markdown)
        self.assertIn("常见问题解答", markdown)
        self.assertIn("优质BGP宽带/月流量", markdown)

    def test_limit_stops_after_one_target(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_json = Path(tmp) / "out.json"
            code = MOD.main(
                ["--from-fixtures", str(FIXTURES), "--limit", "1", "--out-json", str(out_json)]
            )
            self.assertEqual(code, 0)
            payload = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(payload["metadata"]["targets_requested"], 15)
        self.assertEqual(payload["metadata"]["targets_processed"], 1)
        self.assertEqual(payload["metadata"]["credits_used_reported"], 1)
        self.assertEqual([item["provider_slug"] for item in payload["targets"]], ["racknerd"])
        self.assertTrue(all(plan["provider_slug"] == "racknerd" for plan in payload["plans"]))
        self.assertTrue(any("--limit" in item for item in payload["metadata"]["caveats"]))

    def test_provider_filter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_json = Path(tmp) / "out.json"
            code = MOD.main(
                [
                    "--from-fixtures",
                    str(FIXTURES),
                    "--provider",
                    "SpartanHost",
                    "--out-json",
                    str(out_json),
                ]
            )
            self.assertEqual(code, 0)
            payload = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(payload["metadata"]["targets_requested"], 1)
        self.assertEqual(payload["metadata"]["targets_processed"], 1)
        self.assertEqual([item["provider_slug"] for item in payload["targets"]], ["spartanhost"])
        self.assertTrue(payload["plans"])
        self.assertTrue(all(plan["provider_slug"] == "spartanhost" for plan in payload["plans"]))

    def test_repeatable_provider_filter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_json = Path(tmp) / "out.json"
            code = MOD.main(
                [
                    "--from-fixtures",
                    str(FIXTURES),
                    "--provider",
                    "yecaoyun",
                    "--provider",
                    "racknerd",
                    "--out-json",
                    str(out_json),
                ]
            )
            self.assertEqual(code, 0)
            payload = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual([item["provider_slug"] for item in payload["targets"]], ["racknerd", "yecaoyun"])

    def test_unknown_provider_and_bad_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_json = Path(tmp) / "out.json"
            stderr = io.StringIO()
            with mock.patch("sys.stderr", stderr):
                code = MOD.main(
                    [
                        "--from-fixtures",
                        str(FIXTURES),
                        "--provider",
                        "bandwagonhost",
                        "--out-json",
                        str(out_json),
                    ]
                )
            self.assertEqual(code, 1)
            self.assertIn("unknown provider", stderr.getvalue().casefold())
            self.assertFalse(out_json.exists())
        with self.assertRaises(SystemExit):
            with mock.patch("sys.stderr", io.StringIO()):
                MOD.main(["--from-fixtures", str(FIXTURES), "--limit", "0"])

    def test_fixtures_do_not_call_the_network(self) -> None:
        def explode(*_args: object, **_kwargs: object) -> None:
            raise AssertionError("fixture mode opened the network")

        with tempfile.TemporaryDirectory() as tmp:
            out_json = Path(tmp) / "out.json"
            with mock.patch.object(MOD.urllib.request, "urlopen", explode):
                code = MOD.main(["--from-fixtures", str(FIXTURES), "--out-json", str(out_json)])
            self.assertEqual(code, 0)
            payload = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(payload["metadata"]["mode"], "fixtures")

    def test_checked_in_sample_matches_fixture_replay(self) -> None:
        self.assertTrue(SAMPLE.is_file(), "run the fixture extractor to write the sample output")
        sample = json.loads(SAMPLE.read_text(encoding="utf-8"))
        self.assertEqual(sample["metadata"]["mode"], "fixtures")
        with tempfile.TemporaryDirectory() as tmp:
            out_json = Path(tmp) / "fresh.json"
            code = MOD.main(["--from-fixtures", str(FIXTURES), "--out-json", str(out_json)])
            self.assertEqual(code, 0)
            fresh = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(blank_times(sample), blank_times(fresh))

    def _extract(self) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            out_json = Path(tmp) / "out.json"
            code = MOD.main(["--from-fixtures", str(FIXTURES), "--out-json", str(out_json)])
            self.assertEqual(code, 0)
            return json.loads(out_json.read_text(encoding="utf-8"))


class TargetFileTests(unittest.TestCase):
    def test_default_targets_are_the_fifteen_sample_pages(self) -> None:
        payload = json.loads(TARGETS.read_text(encoding="utf-8"))
        targets = payload["targets"]
        self.assertEqual(len(targets), 15)
        self.assertEqual(MOD.DEFAULT_LIMIT, 15)
        self.assertEqual(
            [(item["provider_slug"], item["url"]) for item in targets],
            [
                ("racknerd", "https://www.racknerd.com/kvm-vps"),
                ("spartanhost", "https://spartanhost.org/vps"),
                ("yecaoyun", "https://www.yecaoyun.com/Virtual/hk_amd_vps.html"),
                ("evoxt", "https://evoxt.com/pricing/"),
                ("greencloudvps", "https://greencloudvps.com/billing/store/budget-kvm-sale"),
                ("orangevps", "https://portal.orangevps.com/store/vps-budget"),
                ("dedione", "https://dedione.com/store/special-vps-plans"),
                ("bagevm", "https://www.bagevm.com/index.php/store/hong-kong-lite-servers"),
                ("cloudcone", "https://cloudcone.com/vps/"),
                ("zgovps", "https://clients.zgovps.com/index.php?/cart/special-offer/"),
                ("dogyun", "https://www.dogyun.com/product/vps"),
                ("liuliuyun", "https://www.666clouds.com/shop"),
                ("digitalvirt", "https://digitalvirt.com/store/hk-vps-premium"),
                ("ygvps", "https://ygvps.net/cart?fid=1&gid=14"),
                ("yinnet", "https://www.yin-net.com/index.php?rp=/store/krisp"),
            ],
        )
        blob = TARGETS.read_text(encoding="utf-8").casefold()
        self.assertNotIn("bandwagonhost.com", blob)
        names = {path.name for path in FIXTURES.glob("*.json")}
        self.assertEqual(names, {f"{item['provider_slug']}.json" for item in targets})

    def test_env_example_and_gitignore(self) -> None:
        example = (REPO / ".env.example").read_text(encoding="utf-8")
        self.assertIn("FIRECRAWL_API_KEY=", example)
        self.assertIn("FIRECRAWL_API_URL=https://api.firecrawl.dev/v2/scrape", example)
        self.assertIn("Firecrawl Local", example)
        self.assertNotRegex(example, r"FIRECRAWL_API_KEY=\S+")
        ignore = (REPO / ".gitignore").read_text(encoding="utf-8")
        for entry in (".env", "__pycache__/", "*.pyc", ".pytest_cache/"):
            self.assertIn(entry, ignore)


class MarkdownParserTests(unittest.TestCase):
    def extract(self, markdown: str, slug: str = "example") -> list[dict]:
        target = MOD.Target(slug, "Example", "https://example.com/vps")
        return [plan.json_obj() for plan in MOD.extract_plans(markdown, target, observed_at="2026-01-01T00:00:00Z")]

    def test_linked_price_is_not_treated_as_in_stock(self) -> None:
        plans = self.extract(
            """
## Yearly plans

| Plan | Memory | Storage | Price |
| --- | --- | --- | --- |
| Mini | 512 MB | 10 GB SSD | [$26.99/year](https://example.com/order-now) |
"""
        )
        self.assertEqual(len(plans), 1)
        plan = plans[0]
        self.assertEqual(plan["availability"], "unknown")
        self.assertEqual(plan["native_amount"], "26.99")
        self.assertEqual(plan["native_currency"], "USD")
        self.assertEqual(plan["billing_cycle"], "yearly")
        self.assertEqual(plan["ram_mb"], 512)
        self.assertEqual(plan["disk_gb"], 10)
        self.assertEqual(plan["plan_group"], "Yearly plans")

    def test_heading_out_of_stock_and_empty_order_cell(self) -> None:
        plans = self.extract(
            """
## Miami — OUT OF STOCK

| Plan | RAM | Disk | Price | Order |
| --- | --- | --- | --- | --- |
| M1 | 1 GB | 20 GB SSD | $5/mo | |
"""
        )
        self.assertEqual(len(plans), 1)
        plan = plans[0]
        self.assertEqual(plan["availability"], "out_of_stock")
        self.assertEqual(plan["location"], "Miami")
        self.assertEqual(plan["native_amount"], "5")
        self.assertEqual(plan["billing_cycle"], "monthly")
        self.assertEqual(plan["ram_mb"], 1024)
        self.assertEqual(plan["disk_gb"], 20)

    def test_chinese_order_and_sold_out_phrases(self) -> None:
        plans = self.extract(
            """
## 三网优化BGP

| 套餐 | 内存 | 硬盘 | 价格 | 购买 |
| --- | --- | --- | --- | --- |
| 入门 | 1GB | 20GB SSD | 29元/月 | [立即购买](https://example.com/buy) |
| 标准 | 2GB | 40GB SSD | ¥59/月 | 无货 |
| 高配 | 4GB | 80GB NVMe | $10/mo | Sold Out |
"""
        )
        self.assertEqual([plan["availability"] for plan in plans], ["unknown", "out_of_stock", "out_of_stock"])
        self.assertEqual(plans[0]["native_currency"], "CNY")
        self.assertEqual(plans[0]["native_amount"], "29")
        self.assertEqual(plans[0]["billing_cycle"], "monthly")
        self.assertEqual(plans[0]["ram_mb"], 1024)
        self.assertEqual(plans[1]["native_amount"], "59")
        self.assertEqual(plans[1]["native_currency"], "CNY")
        self.assertEqual(plans[2]["native_currency"], "USD")
        self.assertEqual(plans[2]["availability"], "out_of_stock")
        self.assertTrue(all(plan["plan_group"] == "三网优化BGP" for plan in plans))
        self.assertTrue(all(plan["location"] is None for plan in plans))

    def test_bullet_and_plain_line_fallback(self) -> None:
        plans = self.extract(
            """
## Bullet plans

- 2 GB RAM, 1 vCPU, 40 GB SSD, 3 TB transfer — $9.50/mo [Order Now](https://example.com/order)
- 1 GB内存, 1核, 20GB SSD — ¥29/月 无货

Plain 1 GB RAM, 1 vCPU, 20 GB SSD — $12.00/month
"""
        )
        self.assertEqual(len(plans), 3)
        self.assertEqual(plans[0]["extraction_method"], "firecrawl_markdown_list")
        self.assertEqual(plans[0]["availability"], "unknown")
        self.assertEqual(plans[0]["native_amount"], "9.50")
        self.assertEqual(plans[0]["native_currency"], "USD")
        self.assertEqual(plans[0]["billing_cycle"], "monthly")
        self.assertEqual(plans[0]["ram_mb"], 2048)
        self.assertEqual(plans[0]["cpu"], 1)
        self.assertEqual(plans[0]["disk_gb"], 40)
        self.assertEqual(plans[0]["bandwidth"], "3 TB transfer")
        self.assertEqual(plans[1]["availability"], "out_of_stock")
        self.assertEqual(plans[1]["native_currency"], "CNY")
        self.assertEqual(plans[1]["native_amount"], "29")
        self.assertEqual(plans[1]["ram_mb"], 1024)
        self.assertEqual(plans[1]["disk_gb"], 20)
        self.assertEqual(plans[1]["cpu"], 1)
        self.assertEqual(plans[2]["extraction_method"], "firecrawl_markdown_line")
        self.assertEqual(plans[2]["native_amount"], "12.00")
        self.assertEqual(plans[2]["billing_cycle"], "monthly")
        self.assertEqual(plans[2]["availability"], "unknown")
        self.assertTrue(all(plan["plan_group"] == "Bullet plans" for plan in plans))

    def test_spaced_price_cycles_and_multiline_card_section(self) -> None:
        plans = self.extract(
            """
## Dallas

### 1 GB KVM VPS

- 1 vCPU
- 1 GB RAM
- 25 GB SSD
- 2 TB transfer
- $17.99 / month
- OUT OF STOCK

### 2 GB KVM VPS

- 2 vCPU
- 2 GB RAM
- 40 GB SSD
- ¥ 59 / 月
"""
        )
        self.assertEqual(len(plans), 2)
        self.assertEqual(plans[0]["extraction_method"], "firecrawl_markdown_card")
        self.assertEqual(plans[0]["plan_group"], "Dallas")
        self.assertEqual(plans[0]["product_name"], "1 GB KVM VPS")
        self.assertEqual(plans[0]["cpu"], 1)
        self.assertEqual(plans[0]["ram_mb"], 1024)
        self.assertEqual(plans[0]["disk_gb"], 25)
        self.assertEqual(plans[0]["bandwidth"], "2 TB transfer")
        self.assertEqual(plans[0]["native_amount"], "17.99")
        self.assertEqual(plans[0]["native_currency"], "USD")
        self.assertEqual(plans[0]["billing_cycle"], "monthly")
        self.assertEqual(plans[0]["availability"], "out_of_stock")
        self.assertEqual(plans[1]["plan_group"], "Dallas")
        self.assertEqual(plans[1]["product_name"], "2 GB KVM VPS")
        self.assertEqual(plans[1]["native_amount"], "59")
        self.assertEqual(plans[1]["native_currency"], "CNY")
        self.assertEqual(plans[1]["billing_cycle"], "monthly")
        self.assertEqual(plans[1]["availability"], "unknown")

    def test_explicit_stock_phrases_and_ignored_order_buttons(self) -> None:
        plans = self.extract(
            """
## Stock phrases

| Plan | RAM | Disk | Price | Status |
| --- | --- | --- | --- | --- |
| Held | 1 GB | 20 GB SSD | $5/mo | In Stock |
| Ready | 1 GB | 20 GB SSD | ¥29/月 | 有货 |
| Button | 1 GB | 20 GB SSD | $6/mo | ORDER NOW |
| Buy | 1 GB | 20 GB SSD | $7/mo | Buy Now |
| Cart | 1 GB | 20 GB SSD | $8/mo | Add to Cart |
| Zh | 1 GB | 20 GB SSD | $9/mo | 立即购买 |
"""
        )
        self.assertEqual(
            [plan["availability"] for plan in plans],
            ["in_stock", "in_stock", "unknown", "unknown", "unknown", "unknown"],
        )

    def test_nav_faq_and_addon_lines_are_ignored(self) -> None:
        plans = self.extract(
            """
## Plans

| Plan | RAM | Price |
| --- | --- | --- |
| Mini | 1 GB | $5/mo |

VPS from $2.24/mo

##### 套餐可选升级项

- IPv4地址：20元/月 额外每个

## 常见问题解答

可以。您只需要联络我们重新分配网络IP地址即可，但这需要支付一次性服务费50元。
可以。开通 25 端口需按每个 IP 25 美元缴纳保证金。处罚20USD。
"""
        )
        self.assertEqual(len(plans), 1)
        self.assertEqual(plans[0]["product_name"], "Mini")
        self.assertEqual(plans[0]["native_amount"], "5")
        self.assertEqual(plans[0]["availability"], "unknown")

    def test_emphasis_and_single_cny_price(self) -> None:
        self.assertEqual(MOD.strip_md("_512_ MB RAM"), "512 MB RAM")
        self.assertEqual(MOD.strip_md("_22_"), "22")
        self.assertEqual(MOD.strip_md("*text*"), "text")
        self.assertEqual(MOD.strip_md("snake_case"), "snake_case")
        self.assertEqual(MOD.strip_md("https://example.com/foo_bar"), "https://example.com/foo_bar")
        self.assertEqual(MOD.strip_md("[label](https://example.com/foo_bar)"), "label")
        prices = MOD.parse_prices("¥ _22_ 元/月")
        self.assertEqual(
            [(price.amount, price.currency, price.billing_cycle) for price in prices],
            [("22", "CNY", "monthly")],
        )
        self.assertEqual(len(MOD.parse_prices("¥22元/月")), 1)
        self.assertEqual(len(MOD.parse_prices("$36.00 / month")), 1)
        plans = self.extract(
            """
## Plans

| Plan | CPU | SSD Storage | Bandwidth | Price |
| --- | --- | --- | --- | --- |
| _512_ MB RAM | 1 vCore | **30 GB** RAID-10 SSD | 500 GB @ 1Gbps | $26.99 /year |
"""
        )
        self.assertEqual(len(plans), 1)
        self.assertEqual(plans[0]["product_name"], "512 MB RAM")
        self.assertEqual(plans[0]["cpu"], 1)
        self.assertEqual(plans[0]["ram_mb"], 512)
        self.assertEqual(plans[0]["disk_gb"], 30)
        self.assertEqual(plans[0]["native_amount"], "26.99")
        self.assertEqual(plans[0]["billing_cycle"], "yearly")

    def test_numeric_stock_zero_and_positive_with_order_buttons(self) -> None:
        plans = self.extract(
            """
## Numeric inventory

| Plan | RAM | Disk | Price | Status |
| --- | --- | --- | --- | --- |
| ZeroAvail | 1 GB | 20 GB SSD | $5/mo | [Order Now](https://example.com/1) 0 Available |
| ZeroInStock | 1 GB | 20 GB SSD | $6/mo | ORDER NOW 0 in stock |
| ZeroZh | 1 GB | 20 GB SSD | ¥29/月 | [立即购买](https://example.com/2) 剩余 0 |
| ZeroKucun | 1 GB | 20 GB SSD | ¥35/月 | 库存 0 |
| PosAvail | 2 GB | 40 GB SSD | $10/mo | [Order Now](https://example.com/3) 185 Available |
| PosInStock | 2 GB | 40 GB SSD | $12/mo | 5 in stock |
| PosZh | 2 GB | 40 GB SSD | ¥58/月 | [立即购买](https://example.com/4) 库存100 |
| ButtonOnlyEn | 1 GB | 20 GB SSD | $7/mo | [ORDER NOW](https://example.com/5) |
| ButtonOnlyZh | 1 GB | 20 GB SSD | ¥39/月 | [立即购买](https://example.com/6) |
"""
        )
        self.assertEqual(
            [(plan["product_name"], plan["availability"]) for plan in plans],
            [
                ("ZeroAvail", "out_of_stock"),
                ("ZeroInStock", "out_of_stock"),
                ("ZeroZh", "out_of_stock"),
                ("ZeroKucun", "out_of_stock"),
                ("PosAvail", "in_stock"),
                ("PosInStock", "in_stock"),
                ("PosZh", "in_stock"),
                ("ButtonOnlyEn", "unknown"),
                ("ButtonOnlyZh", "unknown"),
            ],
        )

    def test_dedione_order_now_followed_by_numeric_stock_does_not_bleed(self) -> None:
        markdown = """
# Special VPS Plans

### 20260606-LAX.VPS.CMIN2.1C1G10G-Special-19.99

$19.99 USD

Annually

- **1 CPU** vCore
- **1GB** RAM
- **10GB** SSD Storage
- **Unlimited** Monthly Transfer
- Location: **Los Angeles, US**

$19.99 USD

Annually

[Order Now](https://dedione.com/store/special-vps-plans/20260606-lax-vps-cmin2-1c1g10g-special-1999)

0 Available

### 20261204-LAX.VPS.CMIN2.1C2G10G-Special-39.99

$39.99 USD

Annually

- **1 CPU** vCore
- **2GB** RAM
- **10GB** SSD Storage
- **Unlimited** Monthly Transfer
- Location: **Los Angeles, US**

$39.99 USD

Annually

[Order Now](https://dedione.com/store/special-vps-plans/20261204-laxvpscmin21c2g10g-special-3999)

185 Available

### 20250927-KC-Special-20.99

$20.99 USD

Annually

- **1 CPU** vCore
- **2GB** RAM
- **40GB** NVMe Storage
- **4TB Monthly** Transfer
- Location: **Missouri, US**

$20.99 USD

Annually

[Order Now](https://dedione.com/store/special-vps-plans/20250927-kc-special-2099)
"""
        plans = self.extract(markdown, slug="dedione")
        self.assertEqual(len(plans), 3)
        self.assertEqual(
            [
                (
                    plan["product_name"],
                    plan["native_amount"],
                    plan["billing_cycle"],
                    plan["availability"],
                    plan["cpu"],
                    plan["ram_mb"],
                    plan["disk_gb"],
                )
                for plan in plans
            ],
            [
                ("20260606-LAX.VPS.CMIN2.1C1G10G-Special-19.99", "19.99", "yearly", "out_of_stock", 1, 1024, 10),
                ("20261204-LAX.VPS.CMIN2.1C2G10G-Special-39.99", "39.99", "yearly", "in_stock", 1, 2048, 10),
                ("20250927-KC-Special-20.99", "20.99", "yearly", "unknown", 1, 2048, 40),
            ],
        )
        self.assertTrue(all(plan["extraction_method"] == "firecrawl_markdown_card" for plan in plans))

    def test_digitalvirt_trailing_pid_and_shouqing_attaches_to_each_plan(self) -> None:
        markdown = """
## 洛杉矶 9929 Gid: 5

美国西海岸 CU-9929 回程 ，禁止长期占用带宽。

最受欢迎

L1-1C1G

- 核心 **1核**
- 内存 **1GB**
- 存储 **20G NVMe**
- 带宽 **100Mbps**
- 流量 **1000G/月**

¥ 39.00月付

PID: 9

售罄

L2-1C2G

- 核心 **1核**
- 内存 **2GB**
- 存储 **30G NVMe**
- 带宽 **200Mbps**
- 流量 **2000G/月**

¥ 69.00月付

PID: 10

售罄

L3-2C2G

- 核心 **2核**
- 内存 **2GB**
- 存储 **40G NVMe**
- 带宽 **300Mbps**
- 流量 **3000G/月**

¥ 99.00月付

PID: 11
"""
        plans = self.extract(markdown, slug="digitalvirt")
        self.assertEqual(
            [
                (
                    plan["product_name"],
                    plan["cpu"],
                    plan["ram_mb"],
                    plan["disk_gb"],
                    plan["native_amount"],
                    plan["native_currency"],
                    plan["billing_cycle"],
                    plan["availability"],
                    plan["location"],
                )
                for plan in plans
            ],
            [
                ("L1-1C1G", 1, 1024, 20, "39.00", "CNY", "monthly", "out_of_stock", "洛杉矶"),
                ("L2-1C2G", 1, 2048, 30, "69.00", "CNY", "monthly", "out_of_stock", "洛杉矶"),
                ("L3-2C2G", 2, 2048, 40, "99.00", "CNY", "monthly", "unknown", "洛杉矶"),
            ],
        )

    def test_card_layouts_bagevm_cloudcone_ygvps_and_yinnet(self) -> None:
        bagevm_plans = self.extract(
            """
##### Hong Kong Lite - TINY

$2.99 USD

Monthly

1 vCPU

1GB RAM

20GB SSD

4TB Transfer @1000Mbps (In & Out)

Hong Kong

[Order Now](https://www.bagevm.com/store/hong-kong-lite-servers/hong-kong-lite-tiny)
""",
            slug="bagevm",
        )
        self.assertEqual(len(bagevm_plans), 1)
        self.assertEqual(bagevm_plans[0]["product_name"], "Hong Kong Lite - TINY")
        self.assertEqual(bagevm_plans[0]["native_amount"], "2.99")
        self.assertEqual(bagevm_plans[0]["billing_cycle"], "monthly")
        self.assertEqual(bagevm_plans[0]["availability"], "unknown")
        self.assertEqual(bagevm_plans[0]["cpu"], 1)
        self.assertEqual(bagevm_plans[0]["ram_mb"], 1024)
        self.assertEqual(bagevm_plans[0]["disk_gb"], 20)

        cloudcone_plans = self.extract(
            """
# Affordable, Yet Powerful

### SSD VPS 2

**$3.83 /MO**Billed **$46** per year, USDFast Seller

- 4 vCPU Cores
- 2 GB Dedicated RAM
- 60 GB Pure SSD Disk
- 7 TB/Mo Bandwidth at 1 Gb/s

[Deploy VPS](https://app.cloudcone.com/vps/517/create?token=ssd-vps-2)
""",
            slug="cloudcone",
        )
        self.assertEqual(len(cloudcone_plans), 2)
        self.assertEqual(
            [(plan["native_amount"], plan["billing_cycle"], plan["availability"]) for plan in cloudcone_plans],
            [("3.83", "monthly", "unknown"), ("46", "yearly", "unknown")],
        )

        ygvps_plans = self.extract(
            """
##### 德阳电信云主机 4核 4GB A型

库存100

核心：4-32核
内存：4-64GB
带宽：15Mbps
硬盘：60G SSD

¥58.00起/ MONTHLY

[立即购买](https://ygvps.net/cart?action=configureproduct&pid=418)
""",
            slug="ygvps",
        )
        self.assertEqual(len(ygvps_plans), 1)
        self.assertEqual(ygvps_plans[0]["availability"], "in_stock")
        self.assertEqual(ygvps_plans[0]["native_amount"], "58.00")
        self.assertEqual(ygvps_plans[0]["billing_cycle"], "monthly")
        self.assertEqual(ygvps_plans[0]["disk_gb"], 60)
        self.assertNotEqual(ygvps_plans[0]["cpu"], 100)

        yinnet_plans = self.extract(
            """
# 韓國VPS

## 韓國雙ISP\\| VPS ①

起$10.00 USD
月繳

CPU：1核

內存：1GB

硬盤：10GB

帶寬：100Mbps
""",
            slug="yinnet",
        )
        self.assertEqual(len(yinnet_plans), 1)
        self.assertEqual(yinnet_plans[0]["availability"], "unknown")
        self.assertEqual(yinnet_plans[0]["billing_cycle"], "monthly")
        self.assertEqual(yinnet_plans[0]["cpu"], 1)
        self.assertEqual(yinnet_plans[0]["ram_mb"], 1024)
        self.assertEqual(yinnet_plans[0]["disk_gb"], 10)

    def test_vcore_does_not_absorb_disk_and_ignored_columns_stay_out_of_the_name(self) -> None:
        plans = self.extract(
            """
## AMD

| Memory | NVMe Disk | Transfer | Processor | IPv4 / IPv6 | Monthly | Location |
| --- | --- | --- | --- | --- | --- | --- |
| 6144MB RAM | 150GB NVMe Disk Space | 7000GB Transfer @ 10Gb/s | 4 vCore (3.4GHz) Processor | 1 IPv4 | $36.00 / month | SEA DAL ASH |
"""
        )
        self.assertEqual(len(plans), 1)
        plan = plans[0]
        self.assertIsNone(plan["product_name"])
        self.assertEqual(plan["cpu"], 4)
        self.assertEqual(plan["ram_mb"], 6144)
        self.assertEqual(plan["disk_gb"], 150)
        self.assertEqual(plan["bandwidth"], "7000GB Transfer @ 10Gb/s")
        self.assertEqual(plan["native_amount"], "36.00")
        self.assertEqual(plan["billing_cycle"], "monthly")
        self.assertEqual(plan["availability"], "unknown")
        self.assertEqual(plan["location"], "Seattle / Dallas / Ashburn")
        self.assertEqual(plan["plan_group"], "AMD")


class LiveClientTests(unittest.TestCase):
    def test_post_shape_and_live_metadata(self) -> None:
        seen: list[tuple[object, float]] = []

        def opener(request: object, timeout: float = 0) -> Response:
            seen.append((request, timeout))
            return Response(200, scrape_body("| Plan | Memory | Price |\n| --- | --- | --- |\n| 1 GB KVM | 1 GB | $17.99/mo |\n", credits=4))

        with tempfile.TemporaryDirectory() as tmp:
            out_json = Path(tmp) / "live.json"
            stderr = io.StringIO()
            with (
                mock.patch.object(MOD.urllib.request, "urlopen", opener),
                mock.patch.dict(
                    os.environ,
                    {
                        "FIRECRAWL_API_KEY": "test-key",
                        "FIRECRAWL_API_URL": "https://api.firecrawl.dev/v2/scrape",
                    },
                ),
                mock.patch("sys.stderr", stderr),
            ):
                code = MOD.main(
                    [
                        "--limit",
                        "1",
                        "--provider",
                        "racknerd",
                        "--timeout",
                        "3.5",
                        "--out-json",
                        str(out_json),
                    ]
                )
            self.assertEqual(code, 0, stderr.getvalue())
            self.assertNotIn("test-key", stderr.getvalue())
            payload = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(len(seen), 1)
        request, timeout = seen[0]
        self.assertEqual(timeout, 3.5)
        self.assertEqual(request.get_method(), "POST")  # type: ignore[attr-defined]
        self.assertEqual(request.get_full_url(), "https://api.firecrawl.dev/v2/scrape")  # type: ignore[attr-defined]
        headers = {key.lower(): value for key, value in request.header_items()}  # type: ignore[attr-defined]
        self.assertEqual(headers["authorization"], "Bearer test-key")
        self.assertEqual(headers["content-type"], "application/json")
        self.assertEqual(
            json.loads(request.data.decode()),  # type: ignore[attr-defined]
            {
                "url": "https://www.racknerd.com/kvm-vps",
                "formats": ["markdown"],
                "onlyMainContent": True,
            },
        )
        self.assertEqual(payload["metadata"]["mode"], "live")
        self.assertEqual(payload["metadata"]["credits_used_reported"], 4)
        self.assertEqual(payload["metadata"]["targets_processed"], 1)
        self.assertEqual(payload["plans"][0]["availability"], "unknown")
        self.assertEqual(payload["plans"][0]["native_amount"], "17.99")
        self.assertEqual(payload["plans"][0]["billing_cycle"], "monthly")

    def test_missing_api_key(self) -> None:
        def explode(*_args: object, **_kwargs: object) -> None:
            raise AssertionError("missing key still opened the network")

        with tempfile.TemporaryDirectory() as tmp:
            out_json = Path(tmp) / "out.json"
            stderr = io.StringIO()
            with (
                mock.patch.object(MOD.urllib.request, "urlopen", explode),
                mock.patch.dict(os.environ, {"FIRECRAWL_API_KEY": "   "}, clear=False),
                mock.patch("sys.stderr", stderr),
            ):
                code = MOD.main(["--limit", "1", "--out-json", str(out_json)])
            self.assertEqual(code, 1)
            self.assertIn("FIRECRAWL_API_KEY", stderr.getvalue())
            self.assertNotIn("Bearer", stderr.getvalue())
            self.assertFalse(out_json.exists())

    def test_http_error_is_reported_without_the_key(self) -> None:
        def opener(request: object, timeout: float = 0) -> Response:
            del request, timeout
            raise http_error(
                "https://api.firecrawl.dev/v2/scrape",
                403,
                json.dumps({"error": "bad key super-secret-key"}).encode(),
            )

        with self.assertRaises(MOD.ExtractError) as caught:
            MOD.scrape_markdown(
                "https://www.racknerd.com/kvm-vps",
                api_key="super-secret-key",
                api_url="https://api.firecrawl.dev/v2/scrape",
                timeout=1,
                retries=2,
                urlopen=opener,
                sleep=lambda _seconds: None,
            )
        message = str(caught.exception)
        self.assertIn("HTTP 403", message)
        self.assertIn("[redacted]", message)
        self.assertNotIn("super-secret-key", message)

    def test_retry_then_success_and_terminal_network_error(self) -> None:
        calls = {"n": 0}

        def opener(request: object, timeout: float = 0) -> Response:
            del request, timeout
            calls["n"] += 1
            if calls["n"] == 1:
                raise urllib.error.URLError("temporary")
            return Response(200, scrape_body("| Plan | Price |\n| --- | --- |\n| Mini | $5/mo |\n", credits=2))

        sleeps: list[float] = []
        result = MOD.scrape_markdown(
            "https://example.com/vps",
            api_key="test-key",
            api_url="https://api.firecrawl.dev/v2/scrape",
            timeout=2,
            retries=1,
            urlopen=opener,
            sleep=sleeps.append,
        )
        self.assertEqual(calls["n"], 2)
        self.assertEqual(sleeps, [0.4])
        self.assertIn("$5/mo", result.markdown)
        self.assertEqual(result.credits_used, 2)

        def always_down(request: object, timeout: float = 0) -> Response:
            del request, timeout
            raise urllib.error.URLError("down")

        with self.assertRaises(MOD.ExtractError) as caught:
            MOD.scrape_markdown(
                "https://example.com/vps",
                api_key="super-secret-key",
                api_url="https://api.firecrawl.dev/v2/scrape",
                timeout=1,
                retries=0,
                urlopen=always_down,
                sleep=lambda _seconds: (_ for _ in ()).throw(AssertionError("slept")),
            )
        self.assertIn("network error", str(caught.exception))
        self.assertNotIn("super-secret-key", str(caught.exception))

    def test_http_500_retries_and_404_does_not(self) -> None:
        calls = {"n": 0}

        def five_then_ok(request: object, timeout: float = 0) -> Response:
            del request, timeout
            calls["n"] += 1
            if calls["n"] == 1:
                return Response(500, b'{"error":"upstream"}')
            return Response(200, scrape_body("| Plan | Price |\n| --- | --- |\n| Mini | $5/mo |\n"))

        result = MOD.scrape_markdown(
            "https://example.com/vps",
            api_key="test-key",
            api_url="https://api.firecrawl.dev/v2/scrape",
            timeout=1,
            retries=1,
            urlopen=five_then_ok,
            sleep=lambda _seconds: None,
        )
        self.assertEqual(calls["n"], 2)
        self.assertEqual(result.credits_used, 1)

        denied = {"n": 0}

        def not_found(request: object, timeout: float = 0) -> Response:
            del request, timeout
            denied["n"] += 1
            raise http_error("https://api.firecrawl.dev/v2/scrape", 404, b'{"error":"missing"}')

        with self.assertRaises(MOD.ExtractError) as caught:
            MOD.scrape_markdown(
                "https://example.com/vps",
                api_key="test-key",
                api_url="https://api.firecrawl.dev/v2/scrape",
                timeout=1,
                retries=3,
                urlopen=not_found,
                sleep=lambda _seconds: (_ for _ in ()).throw(AssertionError("slept on 404")),
            )
        self.assertEqual(denied["n"], 1)
        self.assertIn("HTTP 404", str(caught.exception))
        self.assertIn("missing", str(caught.exception))


class DocTests(unittest.TestCase):
    def test_readme_section_is_outside_the_auto_summary(self) -> None:
        text = (REPO / "README.md").read_text(encoding="utf-8")
        start = text.index("<!-- AUTO-SUMMARY:START -->")
        end = text.index("<!-- AUTO-SUMMARY:END -->")
        section = text.index("## Firecrawl vendor plan extract")
        license_at = text.index("## License")
        self.assertLess(section, license_at)
        self.assertLess(license_at, start)
        self.assertLess(start, end)
        self.assertNotIn("## Firecrawl", text[start:end])
        self.assertIn("https://huggingface.co/datasets/schrodinger01/open-vps-availability-data", text)
        self.assertIn("https://bandwagonhost.com/order/catalog.json", text)
        self.assertIn("--from-fixtures", text)
        self.assertIn("python3 -m unittest discover -s tests -v", text)
        self.assertIn("scripts/` and tests under `tests/` are MIT", text)
        self.assertIn("Dataset files remain CC BY 4.0.", text)
        self.assertIn("examples/FIRECRAWL_BENCHMARK.md", text)
        for token in (
            "Firecrawl v2",
            "firecrawl_extract_plans.py",
            "open-vps-availability-data",
            "ebbr-vps-mcp",
            "ebbr.dev",
        ):
            self.assertIn(token, text[section:license_at])
        self.assertTrue((REPO / "examples" / "FIRECRAWL_BENCHMARK.md").is_file())

    def test_dataset_card_names_the_public_repo(self) -> None:
        text = (REPO / "DATASET_CARD.md").read_text(encoding="utf-8")
        self.assertIn(
            "https://huggingface.co/datasets/schrodinger01/open-vps-availability-data",
            text,
        )
        self.assertNotIn("does not exist until you create it", text)
        self.assertNotIn("<your-hf-user>", text)
        self.assertIn("## Links", text)
        links = text.split("## Links", 1)[1]
        self.assertIn("https://huggingface.co/datasets/schrodinger01/open-vps-availability-data", links)
        self.assertIn("https://ebbr.dev", links)


if __name__ == "__main__":
    unittest.main()
