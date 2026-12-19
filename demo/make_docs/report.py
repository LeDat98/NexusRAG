"""Builds docs/helios_annual_report_2024.pdf (fictional company). Run charts.py first."""
import os
HERE = os.path.dirname(os.path.abspath(__file__))
from weasyprint import HTML
css = """
@page { size: A4; margin: 22mm 20mm; @bottom-right { content: "Helios Robotics · Annual Report 2024 · " counter(page); font-size: 8pt; color: #777; } }
body { font-family: 'DejaVu Sans', sans-serif; font-size: 10pt; line-height: 1.45; color: #1d2a25; }
h1 { font-size: 22pt; color: #1f6f5c; margin-bottom: 2mm; } h2 { font-size: 14pt; color: #1f6f5c; border-bottom: 1px solid #cfdad4; padding-bottom: 1mm; margin-top: 7mm; }
h3 { font-size: 11pt; margin-bottom: 1mm; } table { border-collapse: collapse; width: 100%; margin: 3mm 0; font-size: 9pt; }
th, td { border-bottom: 1px solid #dfe6e2; padding: 3px 6px; text-align: right; } th:first-child, td:first-child { text-align: left; } th { background: #eef3f0; }
.lead { font-size: 11pt; color: #3c4a44; } .pb { page-break-before: always; } img { width: 100%; }
"""
html = f"""<html><head><style>{css}</style></head><body>
<h1>Helios Robotics ASA — Annual Report 2024</h1>
<p class="lead">Autonomous robots for warehouses and industrial inspection. Headquarters: Oslo, Norway. Factories: Oslo and Gdansk.</p>

<h2>1. Letter from the CEO</h2>
<p>2024 was the year Helios became a scaled business. Revenue rose 37.6% to USD 311.5 million and we shipped 6,060 units,
up from 4,400 in 2023. Gross margin improved to 39.9% from 38.4% as the Gdansk factory reached full output and the Atlas-7
bill of materials came down. Every region grew, and Asia-Pacific — where we opened a sales hub in Singapore in February — grew fastest.</p>
<p>We also learned where we are fragile. Lidar sensors from a single supplier constrained shipments in the third quarter, and
our five largest customers still account for 41% of revenue. Section 6 sets out these risks and what we are doing about them.
— <i>Ingrid Solberg, Chief Executive Officer</i></p>

<h2>2. 2024 at a glance</h2>
<table><tr><th>Metric</th><th>2023</th><th>2024</th><th>Change</th></tr>
<tr><td>Revenue (USD m)</td><td>226.3</td><td>311.5</td><td>+37.6%</td></tr>
<tr><td>Units shipped</td><td>4,400</td><td>6,060</td><td>+37.7%</td></tr>
<tr><td>Gross margin</td><td>38.4%</td><td>39.9%</td><td>+1.5 pp</td></tr>
<tr><td>Operating margin</td><td>6.2%</td><td>9.8%</td><td>+3.6 pp</td></tr>
<tr><td>Recurring software &amp; service revenue (USD m)</td><td>18.1</td><td>29.6</td><td>+63.5%</td></tr>
<tr><td>Employees (year end)</td><td>1,140</td><td>1,520</td><td>+33.3%</td></tr>
<tr><td>Order backlog (USD m, year end)</td><td>142</td><td>205</td><td>+44.4%</td></tr></table>
<img src="fig1.png"/>

<h2 class="pb">3. Segment review</h2>
<h3>By region</h3>
<table><tr><th>Region</th><th>Revenue 2023</th><th>Revenue 2024</th><th>Growth</th><th>Gross margin 2024</th></tr>
<tr><td>North America</td><td>123.4</td><td>163.6</td><td>+32.6%</td><td>42.0%</td></tr>
<tr><td>Europe</td><td>58.9</td><td>75.3</td><td>+27.8%</td><td>38.4%</td></tr>
<tr><td>Asia-Pacific</td><td>44.0</td><td>72.6</td><td>+65.0%</td><td>36.6%</td></tr>
<tr><td><b>Total</b></td><td>226.3</td><td>311.5</td><td>+37.6%</td><td>39.9%</td></tr></table>
<p>North America remains our largest market at 53% of revenue, led by third-party logistics customers such as NordFreight and
Calder Logistics. Europe grew more slowly as two large grocery projects moved into 2025. Asia-Pacific grew 65% on new
e-commerce fulfilment sites in Singapore, Australia and Japan; its margin is lower because we price aggressively to win reference sites.</p>
<img src="fig2.png"/>
<h3>By product line</h3>
<p><b>Warehouse AMR</b> (Atlas-7 picking robot and Atlas-T tote mover) revenue grew 36.3% to USD 267.5 million.
<b>Inspection Drone</b> (Kite-3) revenue grew 46.2% to USD 44.0 million and carries the highest gross margin, 46.4%.
Inspection Drones are sold only in North America today; a European launch is planned for 2025.</p>

<h2 class="pb">4. Market and competition</h2>
<p>Industry estimates put the global warehouse-automation robotics market at about USD 9.8 billion in 2024, growing 14–16% a year
to 2030. Labour shortages, e-commerce returns and the shift to micro-fulfilment drive demand. Our main competitors are larger
diversified automation groups and venture-funded AMR start-ups. We compete on picking speed (Atlas-7 picks 620 items per hour),
fleet software and a 9-month average payback for customers.</p>

<h2>5. Strategy and 2025 outlook</h2>
<ul>
<li><b>Revenue target:</b> USD 400 million in 2025 (+28%), with Asia-Pacific above 30% of new orders.</li>
<li><b>Atlas-8 launch</b> in the second half of 2025: 30% faster picking and a second-source lidar design.</li>
<li><b>Recurring revenue:</b> grow fleet software and service to USD 45 million.</li>
<li><b>Capacity:</b> USD 38 million capital expenditure to add a third assembly line in Gdansk.</li>
<li><b>Margin:</b> gross margin of 40–41% and operating margin above 11%.</li></ul>

<h2>6. Principal risks</h2>
<table><tr><th>Risk</th><th>Description</th><th>Mitigation</th></tr>
<tr><td>Lidar supply</td><td style="text-align:left">About 70% of lidar sensors come from one supplier, Vexel Optics. A Q3 2024 shortage delayed about 180 units.</td><td style="text-align:left">Qualify a second supplier for Atlas-8; 10 weeks of safety stock.</td></tr>
<tr><td>Customer concentration</td><td style="text-align:left">Top five customers are 41% of revenue; NordFreight alone is 14%.</td><td style="text-align:left">Grow mid-market and APAC accounts.</td></tr>
<tr><td>Trade and tariffs</td><td style="text-align:left">US tariffs on imported robotics components could raise North American costs by 3–5%.</td><td style="text-align:left">Evaluate final assembly in Mexico.</td></tr>
<tr><td>Currency</td><td style="text-align:left">Costs are mostly in NOK, PLN and EUR; most revenue is in USD.</td><td style="text-align:left">Hedge 60% of 12-month exposure.</td></tr>
<tr><td>Talent</td><td style="text-align:left">Competition for robotics and AI engineers in Oslo and Gdansk.</td><td style="text-align:left">Equity plan; Krakow software centre.</td></tr></table>
</body></html>"""
HTML(string=html, base_url=HERE).write_pdf(os.path.join(HERE, "..", "docs", "helios_annual_report_2024.pdf"))
print("ok")
