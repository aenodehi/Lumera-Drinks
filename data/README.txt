Export notes (written by Imre Kader, 30 Nov 2026)

Files in this folder come from three systems:
- bms-cooling-loop-15min.csv and bms-site-hourly.csv: the building management system (BMS).
- filling-hourly-by-format.csv and batch-log.csv: the production system.
- equipment-ratings.xlsx: my equipment file.

Times are the plant clock. The clock goes forward on 29 Mar 2026 and back on 25 Oct 2026.

bms-cooling-loop-15min.csv
- chillers_kw: BMS channel M4, the two chillers only (compressors and condenser fans, no pumps). Average power over
  the 15 minutes that start at the timestamp. Our energy logger has a separate meter, EM-01, for the whole chiller
  plant (both chillers and the glycol and condenser pumps P-01 to P-04). EM-01 is not in these files.
- glycol_supply_c, glycol_return_c: glycol temperature at the chiller outlet and inlet. One reading at the timestamp.

bms-site-hourly.csv
- site_elec_kwh: main electricity meter, kWh in the hour that starts at the timestamp.
- outdoor_temp_c, outdoor_rh_pct, solar_w_m2: roof weather station, hourly average.
- cold_store_c: cold store air, hourly average.

filling-hourly-by-format.csv
- Litres packed in the hour that starts at the timestamp, by pack format.

batch-log.csv
- One row per batch: plate cooler times. Litres are litres of finished drink. When the cooler stopped for the
  night or the weekend in the middle of a batch, the stop is in cooler_stopped_from and cooler_restarted.

The chillers had a fault in the week of 9 Nov 2026 (see the maintenance log, not in these files).

27 Aug 2026 is not in these files. Its inputs are in unseen-day/: the weather, Nell's plan, the prices to plan
with, and my planning note.
