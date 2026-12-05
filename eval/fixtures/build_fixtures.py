"""Generate the synthetic 10-K fixture corpus used by CI and by the eval smoke tests.

    python eval/fixtures/build_fixtures.py            # (re)write filings/*.htm and manifest.json
    python eval/fixtures/build_fixtures.py --check    # exit 1 if the files on disk are out of date

The companies are FICTIONAL. Real EDGAR filings need network access and change over time, so the
CI regression gate runs on this small, frozen corpus instead. It exercises the same code paths as
real filings (hidden XBRL header, table of contents table, "$" and "%" in separate table cells,
page-number and running-header noise, items split across "pages", a fiscal year that ends in
February) but it says nothing about quality on real documents. Measure that with your own
questions (see eval/questions/README.md).
"""

from __future__ import annotations

import argparse
import html
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple, Union

HERE = Path(__file__).resolve().parent
FILINGS_DIR = HERE / "filings"
MANIFEST = HERE / "manifest.json"

Block = Union[Tuple[str, str], Tuple[str, str, List[List[str]]]]  # ("p", text) | ("table", caption, rows)


def p(text: str) -> Block:
    return ("p", text)


def table(caption: str, rows: List[List[str]]) -> Block:
    return ("table", caption, rows)


def money(*cells: str) -> List[str]:
    """Row cells the way EDGAR renders them: '$' and the number in separate cells."""
    row: List[str] = [cells[0]]
    for value in cells[1:]:
        row.extend(["$", value, ""])
    return row


# --------------------------------------------------------------------------------------
# The filings. Every fact a question relies on is stated once, in plain words.
# --------------------------------------------------------------------------------------

NWRB_2025: Dict[str, Any] = {
    "ticker": "NWRB", "cik": 9000001, "name": "Northwind Robotics, Inc.", "fiscal_year": 2025,
    "period_end": "2025-12-31", "filing_date": "2026-02-18", "accession_no": "0009000001-26-000011",
    "file": "nwrb-10k-fy2025.htm", "short": "Northwind Robotics",
    "sections": [
        ("Item 1. Business", [
            p("Northwind Robotics designs autonomous mobile robots that pick and move goods inside warehouses. "
              "Our flagship product, the Stormpicker 4, carries up to 80 kilograms and navigates without floor markings or fixed tracks."),
            p("We sell robots outright and under Robots-as-a-Service subscriptions, which bundle the hardware, fleet software and maintenance "
              "for a monthly fee. Subscriptions have become the larger part of our business and give us predictable recurring revenue."),
            p("We manufacture in Reno, Nevada and in Penang, Malaysia. As of December 31, 2025 we employed 3,412 people. "
              "Our largest customer, Meridian Logistics, accounted for 23% of net revenue in fiscal 2025."),
        ]),
        ("Item 1A. Risk Factors", [
            p("We depend on a single supplier, Aurelian Optics, for the lidar sensors that let our robots see their surroundings. "
              "If Aurelian Optics cannot deliver, we have no qualified alternative and production would stop for at least two quarters."),
            p("Tariffs on components and finished robots imported from Malaysia could raise our costs. "
              "A change in United States trade policy could make our Penang plant uneconomic to operate."),
            p("Our robots use large lithium-ion battery packs. A battery fire at a customer warehouse could lead to a product recall, litigation and damage to our reputation."),
            p("The loss of Meridian Logistics, or a significant reduction in its orders, would materially reduce our revenue because it is our largest customer."),
            p("Kestrel Automation filed a patent infringement lawsuit against us in the District of Delaware. An adverse ruling could require us to pay damages or redesign the Stormpicker 4 navigation system."),
        ]),
        ("Item 7. Management's Discussion and Analysis of Financial Condition and Results of Operations", [
            p("Revenue increased 18% to $842.6 million in fiscal 2025 from $714.1 million in fiscal 2024, driven by growth in subscriptions and strong demand for the Stormpicker 4."),
            p("Gross margin improved to 41.3% in fiscal 2025 from 39.8% in fiscal 2024 because of lower sensor costs and a higher mix of subscription revenue. "
              "Annual recurring revenue from Robots-as-a-Service subscriptions reached $312.4 million at year end."),
            p("Research and development expense was $118.9 million in fiscal 2025, compared with $97.6 million in fiscal 2024, as we hired engineers to build our next-generation navigation software."),
            table("Revenue by category", [
                ["", "2025", "", "2024", ""],
                money("Robot sales", "415.1", "402.7"),
                money("Subscriptions", "312.4", "238.0"),
                money("Services", "115.1", "73.4"),
                money("Total revenue", "842.6", "714.1"),
            ]),
            p("At December 31, 2025 we held $276.3 million of cash and cash equivalents. "
              "We also have a $150 million revolving credit facility, which was undrawn at year end. We believe our liquidity is sufficient for at least the next twelve months."),
        ]),
        ("Item 8. Financial Statements and Supplementary Data", [
            table("Consolidated statements of operations (in millions)", [
                ["", "2025", "", "2024", ""],
                money("Net revenue", "842.6", "714.1"),
                money("Cost of revenue", "494.5", "429.8"),
                money("Gross profit", "348.1", "284.3"),
                money("Operating income", "96.7", "58.2"),
                money("Net income", "81.4", "47.9"),
            ]),
            p("Purchase obligations. As of December 31, 2025 we had non-cancelable purchase obligations of $94.2 million, mostly for sensors and battery cells."),
        ]),
    ],
}

NWRB_2024: Dict[str, Any] = {
    "ticker": "NWRB", "cik": 9000001, "name": "Northwind Robotics, Inc.", "fiscal_year": 2024,
    "period_end": "2024-12-31", "filing_date": "2025-02-19", "accession_no": "0009000001-25-000009",
    "file": "nwrb-10k-fy2024.htm", "short": "Northwind Robotics",
    "sections": [
        ("Item 1. Business", [
            p("Northwind Robotics designs autonomous mobile robots for order picking in warehouses. Our main product, the Stormpicker 3, carries up to 60 kilograms and follows magnetic floor markings."),
            p("Most customers buy robots outright. We began offering Robots-as-a-Service subscriptions late in the year and had signed only a handful of customers by December 31, 2024."),
            p("We manufacture in Reno, Nevada. As of December 31, 2024 we employed 2,987 people. Our largest customer, Meridian Logistics, accounted for 27% of net revenue in fiscal 2024."),
        ]),
        ("Item 1A. Risk Factors", [
            p("We depend on a single supplier, Aurelian Optics, for the lidar sensors in our robots. A shortage of sensors would delay shipments to customers."),
            p("We have a concentration of revenue in a few large customers, led by Meridian Logistics, and the loss of any of them would hurt our results."),
            p("Competition from larger automation companies could force us to cut prices."),
        ]),
        ("Item 7. Management's Discussion and Analysis of Financial Condition and Results of Operations", [
            p("Revenue increased 21% to $714.1 million in fiscal 2024 from $590.3 million in fiscal 2023, led by sales of the Stormpicker 3."),
            p("Gross margin was 39.8% in fiscal 2024, up from 37.9% in fiscal 2023, as component prices eased."),
            p("Research and development expense was $97.6 million in fiscal 2024. We ended the year with $201.5 million of cash and a $100 million revolving credit facility that was undrawn."),
        ]),
        ("Item 8. Financial Statements and Supplementary Data", [
            table("Consolidated statements of operations (in millions)", [
                ["", "2024", "", "2023", ""],
                money("Net revenue", "714.1", "590.3"),
                money("Gross profit", "284.3", "223.7"),
                money("Operating income", "58.2", "31.4"),
                money("Net income", "47.9", "24.6"),
            ]),
        ]),
    ],
}

CTSE_2025: Dict[str, Any] = {
    "ticker": "CTSE", "cik": 9000002, "name": "Cartwright Semiconductor Equipment Corp", "fiscal_year": 2025,
    "period_end": "2025-09-28", "filing_date": "2025-11-14", "accession_no": "0009000002-25-000021",
    "file": "ctse-10k-fy2025.htm", "short": "Cartwright Semiconductor Equipment",
    "sections": [
        ("Item 1. Business", [
            p("Cartwright Semiconductor Equipment builds the machines that inspect silicon wafers for microscopic defects during chip manufacturing. "
              "Our Argus 900 system finds defects smaller than five nanometers and is used by leading foundries and memory makers."),
            p("We manufacture in Hillsboro, Oregon and Dresden, Germany. At September 28, 2025 we had 6,850 employees. "
              "Our backlog, which is orders we have not yet shipped, was $1.9 billion at the end of fiscal 2025."),
            p("Our three largest customers together represented 61% of net sales in fiscal 2025."),
        ]),
        ("Item 1A. Risk Factors", [
            p("Demand for our systems is cyclical. Chipmakers delay equipment purchases when memory prices fall, and our orders can drop sharply within a few quarters."),
            p("Sales to customers in China made up 29% of net sales. United States export controls restrict the systems we may ship there, and tighter rules could remove a large part of that revenue."),
            p("A small number of customers account for most of our sales, so a delayed order from any one of them can move our quarterly results."),
            p("Our Argus 900 uses specialized lasers from two suppliers. A disruption at either supplier could delay system deliveries."),
        ]),
        ("Item 7. Management's Discussion and Analysis of Financial Condition and Results of Operations", [
            p("Net sales were $3.18 billion in fiscal 2025, an increase of 9% from $2.92 billion in fiscal 2024, led by demand for advanced memory production."),
            p("Research and development spending was 14% of net sales. We repurchased $400 million of our common stock during fiscal 2025."),
            table("Net sales by region", [
                ["", "2025", "", "2024", ""],
                money("China", "922", "817"),
                money("Taiwan", "748", "701"),
                money("South Korea", "604", "590"),
                money("United States", "512", "496"),
                money("Rest of world", "394", "316"),
            ]),
            p("Our debt consists of $750 million of senior notes due 2031 that bear interest at 4.75%. We have no other borrowings outstanding."),
        ]),
        ("Item 8. Financial Statements and Supplementary Data", [
            table("Selected balance sheet data (in millions)", [
                ["", "2025", "", "2024", ""],
                money("Cash and equivalents", "1,430", "1,175"),
                money("Inventories", "846", "902"),
                money("Total assets", "7,260", "6,880"),
                money("Long-term debt", "744", "743"),
            ]),
        ]),
    ],
}

FBKM_2025: Dict[str, Any] = {
    "ticker": "FBKM", "cik": 9000003, "name": "Fairbank Mutual Bancorp", "fiscal_year": 2025,
    "period_end": "2025-12-31", "filing_date": "2026-02-26", "accession_no": "0009000003-26-000007",
    "file": "fbkm-10k-fy2025.htm", "short": "Fairbank Mutual",
    "sections": [
        ("Item 1. Business", [
            p("Fairbank Mutual Bancorp is a bank holding company. Our bank subsidiary serves consumers and businesses through 74 branches in Ohio and Pennsylvania."),
            p("At December 31, 2025 we had total assets of $18.6 billion and total deposits of $15.1 billion. We employed 3,905 people."),
        ]),
        ("Item 1A. Risk Factors", [
            p("Changes in interest rates affect our earnings. When deposit costs rise faster than loan yields, our net interest margin shrinks."),
            p("Our commercial real estate portfolio includes $1.1 billion of loans secured by office buildings. Falling office occupancy and lower property values could cause loan losses above our reserves."),
            p("A cyber attack or a failure of our online banking systems could expose customer data, interrupt service and lead to fines and lost customers."),
            p("We are subject to extensive regulation by the Federal Reserve and the Office of the Comptroller of the Currency. Higher capital requirements could limit the dividends we pay."),
        ]),
        ("Item 7. Management's Discussion and Analysis of Financial Condition and Results of Operations", [
            p("Net interest margin was 3.42% in 2025 compared with 3.31% in 2024. The efficiency ratio improved to 58.7% as we closed eleven branches."),
            p("The allowance for credit losses was $212.4 million at December 31, 2025, or 1.52% of total loans. Net charge-offs were 0.21% of average loans."),
            table("Capital ratios", [
                ["", "2025", "2024", "Minimum required"],
                ["Common equity tier 1 ratio", "11.2%", "10.8%", "7.0%"],
                ["Tier 1 leverage ratio", "8.9%", "8.6%", "4.0%"],
                ["Total risk-based capital ratio", "13.4%", "13.0%", "10.5%"],
            ]),
            p("We paid dividends of $1.32 per common share in 2025."),
        ]),
        ("Item 8. Financial Statements and Supplementary Data", [
            table("Condensed income statement (in millions)", [
                ["", "2025", "", "2024", ""],
                money("Net interest income", "598", "571"),
                money("Noninterest income", "204", "198"),
                money("Provision for credit losses", "71", "66"),
                money("Net income", "287", "263"),
            ]),
        ]),
    ],
}

TSPN_2024: Dict[str, Any] = {
    "ticker": "TSPN", "cik": 9000004, "name": "Tidewater Specialty Pharmacies, Inc.", "fiscal_year": 2024,
    "period_end": "2025-02-01", "filing_date": "2025-03-27", "accession_no": "0009000004-25-000005",
    "file": "tspn-10k-fy2024.htm", "short": "Tidewater Specialty Pharmacies",
    "sections": [
        ("Item 1. Business", [
            p("Tidewater Specialty Pharmacies operates 1,240 pharmacies in 19 states along the Atlantic coast. "
              "We focus on medicines for cancer and rare diseases that need special handling and patient support."),
            p("Our fiscal year ended on February 1, 2025. We employed 14,300 people, including pharmacists, nurses and patient advocates."),
            p("Atlantic Health Alliance, a pharmacy benefit manager, was our largest payor and accounted for 31% of revenue in fiscal 2024."),
        ]),
        ("Item 1A. Risk Factors", [
            p("Payors keep lowering the amounts they reimburse us for prescriptions. Further cuts could reduce our margins on specialty drugs."),
            p("We buy 92% of our drugs from one wholesaler, Harborline Distribution. A dispute or supply interruption at Harborline Distribution would leave our pharmacies without enough medicine."),
            p("Federal drug price negotiation under the Inflation Reduction Act could lower the prices of drugs we dispense and shrink our revenue."),
            p("We agreed to pay $215 million over nine years to settle opioid litigation brought by states and municipalities."),
        ]),
        ("Item 7. Management's Discussion and Analysis of Financial Condition and Results of Operations", [
            p("Revenue was $9.74 billion in fiscal 2024, an increase of 7.5% from fiscal 2023, driven by growth in oncology prescriptions."),
            p("Same-store prescription volume rose 4.1%. Inventories were $1.2 billion at February 1, 2025."),
            table("Revenue by therapeutic area", [
                ["", "Fiscal 2024", "Fiscal 2023"],
                ["Oncology", "$4.62 billion", "$4.18 billion"],
                ["Rare diseases", "$2.31 billion", "$2.12 billion"],
                ["Immunology", "$1.89 billion", "$1.83 billion"],
                ["Other", "$0.92 billion", "$0.94 billion"],
            ]),
        ]),
        ("Item 8. Financial Statements and Supplementary Data", [
            table("Condensed income statement (in millions)", [
                ["", "Fiscal 2024", "", "Fiscal 2023", ""],
                money("Revenue", "9,740", "9,060"),
                money("Gross profit", "1,168", "1,142"),
                money("Net income", "312", "298"),
            ]),
        ]),
    ],
}

FILINGS: List[Dict[str, Any]] = [NWRB_2025, NWRB_2024, CTSE_2025, FBKM_2025, TSPN_2024]


# --------------------------------------------------------------------------------------
# Rendering: EDGAR-style markup with the mess a real parser has to survive.
# --------------------------------------------------------------------------------------


def _esc(text: str) -> str:
    return html.escape(text, quote=False)


def _render_table(rows: Sequence[Sequence[str]]) -> str:
    body = "".join("<tr>" + "".join(f"<td>{_esc(c)}</td>" for c in row) + "</tr>" for row in rows)
    return f"<table>{body}</table>"


def render_filing(f: Dict[str, Any]) -> str:
    running = f"{f['name']} | {f['fiscal_year']} Form 10-K | {{n}}"
    out: List[str] = [
        "<html><head><title>10-K</title><style>.x{color:red}</style></head><body>",
        '<div style="display:none"><ix:header><ix:hidden>HIDDEN-XBRL-FACT 424242</ix:hidden></ix:header></div>',
        '<div><span style="font-weight:700">UNITED STATES SECURITIES AND EXCHANGE COMMISSION</span></div>',
        "<div><span>FORM 10-K</span></div>",
        f"<div><span>For the fiscal year ended {_esc(f['period_end'])}</span></div>",
        f"<div><span>{_esc(f['name'])}</span></div>",
        "<div><span>Table of Contents</span></div>",
        "<table>"
        + "".join(f"<tr><td>{_esc(h.split('. ', 1)[0])}.</td><td>{_esc(h.split('. ', 1)[1][:40])}</td><td>{i * 3}</td></tr>" for i, (h, _) in enumerate(f["sections"], start=1))
        + "</table>",
        "<p>PART I</p>",
    ]
    page = 2
    for heading, blocks in f["sections"]:
        item, title = heading.split(". ", 1)
        out.append(f'<p><span style="font-weight:700">{_esc(item)}.&#160;&#160;{_esc(title)}</span></p>')
        for block in blocks:
            if block[0] == "p":
                out.append(f"<div>{_esc(block[1])}</div>")
            else:
                _, caption, rows = block  # type: ignore[misc]
                out.append(f"<div>{_esc(caption)}</div>")
                out.append(_render_table(rows))
        out.append(f"<div><span>{_esc(running.format(n=page))}</span></div>")
        page += 1
    out.append("</body></html>")
    return "\n".join(out) + "\n"


def manifest_entry(f: Dict[str, Any]) -> Dict[str, Any]:
    keys = ("ticker", "cik", "name", "fiscal_year", "period_end", "filing_date", "accession_no", "file")
    return {k: f[k] for k in keys} | {"form_type": "10-K"}


def build() -> Dict[str, str]:
    """Return {relative path: content} for everything this script owns."""
    files: Dict[str, str] = {f"filings/{f['file']}": render_filing(f) for f in FILINGS}
    files["manifest.json"] = json.dumps({"filings": [manifest_entry(f) for f in FILINGS]}, indent=2) + "\n"
    return files


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="verify the files on disk are up to date; write nothing")
    args = parser.parse_args(argv)
    files = build()
    if args.check:
        stale = [rel for rel, content in files.items() if not (HERE / rel).is_file() or (HERE / rel).read_text() != content]
        if stale:
            print("fixtures out of date, run: python eval/fixtures/build_fixtures.py\n  " + "\n  ".join(stale), file=sys.stderr)
            return 1
        print(f"{len(files)} fixture files up to date")
        return 0
    FILINGS_DIR.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        (HERE / rel).write_text(content)
    print(f"wrote {len(files)} files under {HERE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
