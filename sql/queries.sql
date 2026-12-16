-- SQLite. Reference date 2026-12-01.

-- Query 1. Exposure data quality scorecard
WITH k AS (
  SELECT id, ROW_NUMBER() OVER (PARTITION BY policy_id, street_address, floor_area_sqft ORDER BY received_date, id) AS rn
  FROM location
)
SELECT b.broker_name, b.feed_type, COUNT(*) AS records,
  ROUND(100.0*SUM(l.construction_id=6)/COUNT(*),1) AS unknown_construction_pct,
  ROUND(100.0*SUM(l.year_built IS NULL)/COUNT(*),1) AS missing_year_pct,
  ROUND(100.0*SUM(l.geocode_level='ZIP_CENTROID')/COUNT(*),1) AS zip_geocode_pct,
  ROUND(100.0*SUM(k.rn>1)/COUNT(*),1) AS duplicate_pct,
  ROUND(100.0*SUM(julianday(l.received_date)-julianday(l.effective_date)>30)/COUNT(*),1) AS late_pct,
  ROUND(SUM(l.building_value)/SUM(l.floor_area_sqft),0) AS building_usd_per_sqft
FROM location l
JOIN policy po ON po.id = l.policy_id
JOIN account a ON a.id = po.account_id
JOIN broker b ON b.id = a.broker_id
JOIN k ON k.id = l.id
GROUP BY b.id
ORDER BY unknown_construction_pct DESC;

-- Query 2. Idempotent de-duplication: TIV inflated by resent records
WITH ranked AS (
  SELECT *, ROW_NUMBER() OVER (PARTITION BY policy_id, street_address, floor_area_sqft ORDER BY received_date, id) AS rn
  FROM location
)
SELECT COUNT(*) AS duplicate_records,
  ROUND(SUM(building_value+contents_value+bi_value)/1e6,1) AS duplicated_tiv_musd,
  ROUND(100.0*SUM(building_value+contents_value+bi_value)/(SELECT SUM(building_value+contents_value+bi_value) FROM location),2) AS pct_of_reported_tiv
FROM ranked
WHERE rn > 1;

-- Query 3. What unknown construction really is
SELECT c.code AS verified_construction, COUNT(*) AS inspected_unknowns,
  ROUND(100.0*COUNT(*)/SUM(COUNT(*)) OVER (),1) AS share_pct
FROM location l
JOIN location_inspection i ON i.location_id = l.id
JOIN construction_class c ON c.id = i.verified_construction_id
WHERE l.construction_id = 6
GROUP BY c.id
ORDER BY inspected_unknowns DESC;

-- Query 4. Insurance-to-value (ITV)
SELECT b.broker_name, COUNT(*) AS inspected,
  ROUND(SUM(l.building_value)/SUM(i.verified_building_value),2) AS reported_to_verified
FROM location l
JOIN policy po ON po.id = l.policy_id
JOIN account a ON a.id = po.account_id
JOIN broker b ON b.id = a.broker_id
JOIN location_inspection i ON i.location_id = l.id
GROUP BY b.id
ORDER BY reported_to_verified;

-- Query 5. AAL before and after cleansing
SELECT p.peril_code,
  ROUND(SUM(CASE WHEN x.analysis_id=1 THEN x.aal_gross END)/1e6,2) AS aal_as_received_musd,
  ROUND(SUM(CASE WHEN x.analysis_id=2 THEN x.aal_gross END)/1e6,2) AS aal_cleansed_musd,
  ROUND(100.0*(SUM(CASE WHEN x.analysis_id=2 THEN x.aal_gross END)/SUM(CASE WHEN x.analysis_id=1 THEN x.aal_gross END)-1),1) AS change_pct
FROM location_aal x
JOIN peril p ON p.id = x.peril_id
GROUP BY p.id;

-- Query 6. Attribution of the AAL change
WITH v AS (
  SELECT location_id,
    SUM(CASE WHEN analysis_id=1 THEN aal_gross ELSE 0 END) AS raw,
    SUM(CASE WHEN analysis_id=2 THEN aal_gross ELSE 0 END) AS clean
  FROM location_aal GROUP BY location_id
),
k AS (
  SELECT id, ROW_NUMBER() OVER (PARTITION BY policy_id, street_address, floor_area_sqft ORDER BY received_date, id) AS rn
  FROM location
)
SELECT CASE
    WHEN k.rn > 1 THEN '1 duplicate removed'
    WHEN l.construction_id = 6 THEN '2 unknown construction resolved'
    WHEN a.broker_id IN (7,8) THEN '3 under-reported value corrected'
    ELSE '4 other (inspection / value floor)'
  END AS cause,
  COUNT(*) AS locations,
  ROUND(SUM(v.clean - v.raw)/1e6,2) AS aal_change_musd
FROM v
JOIN k ON k.id = v.location_id
JOIN location l ON l.id = v.location_id
JOIN policy po ON po.id = l.policy_id
JOIN account a ON a.id = po.account_id
GROUP BY cause
ORDER BY cause;

-- Query 7. EP curves (OEP / AEP)
WITH RECURSIVE yr(sim_year) AS (SELECT 1 UNION ALL SELECT sim_year+1 FROM yr WHERE sim_year < 10000),
annual AS (
  SELECT m.id AS analysis_id, yr.sim_year,
    COALESCE(SUM(y.loss_gross),0) AS agg, COALESCE(MAX(y.loss_gross),0) AS occ
  FROM model_analysis m CROSS JOIN yr
  LEFT JOIN year_loss y ON y.analysis_id = m.id AND y.sim_year = yr.sim_year
  GROUP BY m.id, yr.sim_year
),
ranked AS (
  SELECT analysis_id, agg, occ,
    ROW_NUMBER() OVER (PARTITION BY analysis_id ORDER BY agg DESC) AS ra,
    ROW_NUMBER() OVER (PARTITION BY analysis_id ORDER BY occ DESC) AS ro
  FROM annual
),
rp(return_period) AS (VALUES (10),(25),(50),(100),(250),(500),(1000))
SELECT rp.return_period,
  ROUND(MAX(CASE WHEN analysis_id=1 AND ro=10000/return_period THEN occ END)/1e6,1) AS oep_as_received,
  ROUND(MAX(CASE WHEN analysis_id=2 AND ro=10000/return_period THEN occ END)/1e6,1) AS oep_cleansed,
  ROUND(MAX(CASE WHEN analysis_id=1 AND ra=10000/return_period THEN agg END)/1e6,1) AS aep_as_received,
  ROUND(MAX(CASE WHEN analysis_id=2 AND ra=10000/return_period THEN agg END)/1e6,1) AS aep_cleansed
FROM rp CROSS JOIN ranked
GROUP BY rp.return_period;

-- Query 8. Which peril drives the tail
WITH tail AS (
  SELECT sim_year FROM year_loss WHERE analysis_id=2
  GROUP BY sim_year ORDER BY SUM(loss_gross) DESC LIMIT 40
),
t AS (
  SELECT e.peril_id,
    SUM(y.loss_gross) AS all_years,
    SUM(CASE WHEN y.sim_year IN (SELECT sim_year FROM tail) THEN y.loss_gross ELSE 0 END) AS tail_years
  FROM year_loss y JOIN cat_event e ON e.id = y.event_id
  WHERE y.analysis_id = 2
  GROUP BY e.peril_id
)
SELECT p.peril_code,
  ROUND(100.0*all_years/SUM(all_years) OVER (),1) AS aal_share_pct,
  ROUND(100.0*tail_years/SUM(tail_years) OVER (),1) AS tail_share_pct
FROM t JOIN peril p ON p.id = t.peril_id;

-- Query 9. Events contributing most to AAL
SELECT e.event_name, p.peril_code,
  ROUND(1.0/e.annual_rate,0) AS event_return_period_yrs,
  ROUND(SUM(x.mean_loss_gross)/1e6,1) AS mean_loss_musd,
  ROUND(e.annual_rate*SUM(x.mean_loss_gross)/1e6,3) AS aal_contribution_musd
FROM event_loss x
JOIN cat_event e ON e.id = x.event_id
JOIN peril p ON p.id = e.peril_id
WHERE x.analysis_id = 2
GROUP BY e.id
ORDER BY aal_contribution_musd DESC
LIMIT 10;

-- Query 10. Is the current cat XoL tower sufficient
SELECT m.exposure_version, r.layer_name,
  ROUND(r.attachment/1e6,0) AS attach_musd,
  ROUND((r.attachment+r.layer_limit)/1e6,0) AS exhaust_musd,
  ROUND(100.0*SUM(y.loss_gross > r.attachment)/10000,2) AS attach_events_per_100yr,
  ROUND(100.0*SUM(y.loss_gross > r.attachment+r.layer_limit)/10000,2) AS exhaust_events_per_100yr,
  ROUND(SUM(MIN(MAX(y.loss_gross-r.attachment,0),r.layer_limit))/10000/r.layer_limit,4) AS loss_on_line,
  r.rate_on_line
FROM reinsurance_layer r
CROSS JOIN model_analysis m
JOIN year_loss y ON y.analysis_id = m.id
GROUP BY m.id, r.id;

-- Query 11. Program risk cost by hazard tier
WITH tiv AS (
  SELECT a.program_id, z.hazard_tier, x.location_id, MAX(x.modeled_tiv) AS v, SUM(x.aal_gross) AS aal
  FROM location_aal x
  JOIN location l ON l.id = x.location_id
  JOIN zone z ON z.id = l.zone_id
  JOIN policy po ON po.id = l.policy_id
  JOIN account a ON a.id = po.account_id
  WHERE x.analysis_id = 2
  GROUP BY x.location_id
),
base AS (
  SELECT a.program_id, z.hazard_tier, l.id,
    COALESCE(t.v, l.building_value+l.contents_value+l.bi_value) AS v, COALESCE(t.aal,0) AS aal
  FROM location l
  JOIN zone z ON z.id = l.zone_id
  JOIN policy po ON po.id = l.policy_id
  JOIN account a ON a.id = po.account_id
  LEFT JOIN tiv t ON t.location_id = l.id
  WHERE l.id IN (SELECT MIN(id) FROM location GROUP BY policy_id, street_address, floor_area_sqft)
)
SELECT p.program_code,
  ROUND(1000*SUM(CASE WHEN hazard_tier='HIGH' THEN aal END)/SUM(CASE WHEN hazard_tier='HIGH' THEN v END),3) AS high_tier_loss_cost,
  ROUND(1000*SUM(CASE WHEN hazard_tier='LOW' THEN aal END)/SUM(CASE WHEN hazard_tier='LOW' THEN v END),3) AS low_tier_loss_cost,
  ROUND(1000*SUM(aal)/SUM(v),3) AS overall_loss_cost,
  ROUND(100.0*SUM(CASE WHEN hazard_tier='HIGH' THEN v END)/SUM(v),1) AS high_tier_tiv_pct
FROM base JOIN program p ON p.id = base.program_id
GROUP BY p.id;

-- Query 12. Zone accumulation
WITH z AS (
  SELECT z.zone_code, SUM(x.aal_gross) AS aal
  FROM location_aal x JOIN location l ON l.id = x.location_id JOIN zone z ON z.id = l.zone_id
  WHERE x.analysis_id = 2
  GROUP BY z.id
),
t AS (
  SELECT z.zone_code, SUM(l.building_value+l.contents_value+l.bi_value) AS tiv
  FROM location l JOIN zone z ON z.id = l.zone_id GROUP BY z.id
)
SELECT z.zone_code, ROUND(t.tiv/1e9,2) AS tiv_busd,
  ROUND(100.0*t.tiv/SUM(t.tiv) OVER (),1) AS tiv_share_pct,
  ROUND(100.0*z.aal/SUM(z.aal) OVER (),1) AS aal_share_pct
FROM z JOIN t USING (zone_code)
ORDER BY aal_share_pct DESC
LIMIT 8;

-- Query 13. Rate adequacy and referral list
WITH m AS (
  SELECT l.policy_id, SUM(x.aal_gross) AS aal
  FROM location_aal x JOIN location l ON l.id = x.location_id
  WHERE x.analysis_id = 2
  GROUP BY l.policy_id
)
SELECT pr.program_code, COUNT(*) AS policies,
  SUM(m.aal > po.annual_premium) AS aal_exceeds_premium,
  SUM(m.aal > 0.5*po.annual_premium) AS cat_load_over_50pct,
  ROUND(100.0*SUM(m.aal)/SUM(po.annual_premium),1) AS cat_loss_ratio_pct
FROM policy po
JOIN account a ON a.id = po.account_id
JOIN program pr ON pr.id = a.program_id
LEFT JOIN m ON m.policy_id = po.id
GROUP BY pr.id;

-- Query 14. Event response: hurricane landfall exposure
-- Hypothetical hurricane center: 26.6N, 81.9W (Fort Myers), radius 120 km
WITH hit AS (
  SELECT l.*,
    ((l.latitude-26.6)*111.0)*((l.latitude-26.6)*111.0)
    + ((l.longitude+81.9)*99.3)*((l.longitude+81.9)*99.3) AS dist_km2
  FROM location l
  WHERE l.id IN (SELECT MIN(id) FROM location GROUP BY policy_id, street_address, floor_area_sqft)
)
SELECT CASE WHEN dist_km2 <= 40*40 THEN 'A 0-40 km' WHEN dist_km2 <= 80*80 THEN 'B 40-80 km' ELSE 'C 80-120 km' END AS ring,
  COUNT(*) AS locations, COUNT(DISTINCT policy_id) AS policies,
  ROUND(SUM(building_value+contents_value+bi_value)/1e6,1) AS tiv_musd
FROM hit
WHERE dist_km2 <= 120*120
GROUP BY ring
ORDER BY ring;
