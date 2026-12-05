"""Shared test data: a small, deliberately messy EDGAR-style 10-K."""

HEADER = "Acme Widgets, Inc. | 2025 Form 10-K | {n}"


def sample_10k_html() -> str:
    footer = lambda n: f"<div><span>{HEADER.format(n=n)}</span></div>"  # noqa: E731
    return f"""<html><head><title>acme-10k</title><style>.x{{color:red}}</style></head><body>
<div style="display:none"><ix:header><ix:hidden>HIDDEN-SECRET 99999</ix:hidden></ix:header></div>
<div><span style="font-weight:700">UNITED STATES SECURITIES AND EXCHANGE COMMISSION</span></div>
<div><span>FORM 10-K</span></div>
<div><span>For the fiscal year ended September 27, 2025</span></div>
<div><span>Acme Widgets, Inc.</span></div>
<div>The aggregate market value of voting stock held by non-affiliates was $3,000 million.</div>
<div><span>Table of Contents</span></div>
<table>
<tr><td>Item 1.</td><td>Business</td><td>3</td></tr>
<tr><td>Item 1A.</td><td>Risk Factors</td><td>5</td></tr>
<tr><td>Item 7.</td><td>Management's Discussion and Analysis</td><td>9</td></tr>
<tr><td>Item 8.</td><td>Financial Statements</td><td>12</td></tr>
</table>
<p>PART I</p>
<p><span style="font-weight:700">Item 1.&#160;&#160;&#160;Business</span></p>
<div>Acme designs and sells widgets worldwide.<br/>The Company&#8217;s products include the Standard Widget and the Pro Widget.
<span> Acme sells through direct and indirect channels, including resellers in the U.S. and abroad.</span></div>
{footer(3)}
<p><span>Item 1A.</span><span>&#160;Risk Factors</span></p>
<div>Acme depends on a limited number of suppliers. A shortage of components could delay shipments and hurt sales.</div>
<div>Tariffs and trade restrictions may increase costs. Acme sources key parts from Taiwan and Vietnam.</div>
{footer(5)}
<div>Currency swings could reduce reported revenue by up to 4% in a quarter.</div>
{footer(6)}
<p>Item 7. Management&#8217;s Discussion and Analysis</p>
<div>Net sales increased in 2025 because of strong demand for the Pro Widget.</div>
<div>Net sales by category</div>
<table>
<tr><td></td><td>2025</td><td></td><td>2024</td></tr>
<tr><td>Widgets</td><td>$</td><td>391,035</td><td></td><td>$</td><td>383,285</td></tr>
<tr><td>Gadgets</td><td></td><td>(1,200</td><td>)</td><td></td><td>12.5</td><td>%</td></tr>
</table>
{footer(10)}
<div>Operating margin was 31% for fiscal 2025.</div>
{footer(11)}
<p>Item 8. Financial Statements</p>
<div>See the consolidated financial statements that follow.</div>
</body></html>"""
