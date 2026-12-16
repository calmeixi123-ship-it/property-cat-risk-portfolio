# Building the dashboard in Power BI Desktop

Data: `cat_dashboard_data.xlsx` (6 tables, synthetic). The report itself is not included.

Get data > Excel workbook > select the six tables > Load.

| Title | Visual | Axis / rows | Values | Legend | Table |
|---|---|---|---|---|---|
| Occurrence EP curve (US$M) | Clustered bar | return_period | oep_musd | version | EPCurve |
| AAL by peril (US$M) | Clustered column | peril | aal_musd | version | AALByPeril |
| AAL share vs tail share | Clustered column | peril | share_pct | measure | AALvsTail |
| Cat XoL tower | Table | layer_name, exposure_version | attach, exhaust, loss_on_line, rate_on_line | | XoLTower |
| Zone accumulation | Clustered bar | zone_code | tiv_share_pct, aal_share_pct | | Zones |
| Data quality by source | Table | broker_name | percentage columns | | DataQuality |

Check: 1-in-250 OEP 397.3 / 421.1; earthquake AAL share 11.8, tail share 68.2.
