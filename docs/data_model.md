# Data model

```mermaid
erDiagram
    broker ||--o{ account : broker_id
    program ||--o{ account : program_id
    zone ||--o{ cat_event : zone_id
    peril ||--o{ cat_event : peril_id
    account ||--o{ policy : account_id
    program ||--o{ event_loss : program_id
    cat_event ||--o{ event_loss : event_id
    model_analysis ||--o{ event_loss : analysis_id
    cat_event ||--o{ year_loss : event_id
    model_analysis ||--o{ year_loss : analysis_id
    construction_class ||--o{ location : construction_id
    occupancy_class ||--o{ location : occupancy_id
    zone ||--o{ location : zone_id
    policy ||--o{ location : policy_id
    construction_class ||--o{ location_inspection : verified_construction_id
    location ||--o{ location_inspection : location_id
    peril ||--o{ location_aal : peril_id
    location ||--o{ location_aal : location_id
    model_analysis ||--o{ location_aal : analysis_id
```

| Table | Rows | Columns |
|---|---:|---|
| `peril` | 3 | id, peril_code, peril_name |
| `zone` | 24 | id, zone_code, state, center_lat, center_lon, hazard_tier |
| `construction_class` | 6 | id, code, description |
| `occupancy_class` | 6 | id, code, description |
| `program` | 4 | id, program_code, program_name |
| `broker` | 10 | id, broker_name, feed_type |
| `model_analysis` | 2 | id, analysis_name, exposure_version, model_version, run_date |
| `reinsurance_layer` | 2 | id, layer_name, attachment, layer_limit, rate_on_line |
| `account` | 1,500 | id, account_name, program_id, broker_id |
| `cat_event` | 760 | id, peril_id, zone_id, event_name, severity, radius_km, annual_rate |
| `policy` | 1,500 | id, account_id, inception_date, expiry_date, deductible_pct, limit_pct, annual_premium |
| `event_loss` | 5,749 | analysis_id, event_id, program_id, mean_loss_gross |
| `year_loss` | 19,794 | id, analysis_id, sim_year, event_id, loss_gross |
| `location` | 5,379 | id, policy_id, zone_id, occupancy_id, construction_id, street_address, latitude, longitude, geocode_level, year_built, stories, floor_area_sqft, building_value, contents_value, bi_value, effective_date, received_date |
| `location_inspection` | 902 | id, location_id, verified_construction_id, verified_building_value, inspection_date |
| `location_aal` | 13,506 | analysis_id, location_id, peril_id, modeled_tiv, aal_ground_up, aal_gross |
