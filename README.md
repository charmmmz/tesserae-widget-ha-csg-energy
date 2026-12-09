# Home Assistant, China Southern Grid

`ha_csg_energy` is a Tesserae widget for daily electricity use and the previous month's issued bill for homes in mainland China. Usage periods use China Standard Time and bills are shown in CNY. The widget uses the Home Assistant Core connection in Tesserae. The [China Southern Grid integration](https://github.com/charmmmz/china_southern_power_grid_stat) runs in Home Assistant and publishes the sensor readings.

## Install or update the widget

1. Back up the installed widget files. Place `plugin.json`, `server.py`, `client.js`, and the `templates` directory in the Tesserae widget folder named `ha_csg_energy`. Keep that folder name when updating.
2. Restart Tesserae so it registers the data source settings page.
3. Check the Home Assistant Core connection in Tesserae. Open the dashboard preview to verify the readings.

Tesserae 0.513.0 or newer is required for Home Assistant Core delegation. Integration testing uses Tesserae 0.519.0. Auto-discovery uses the sensor attributes published by the China Southern Grid integration v1.3.0 and later.

## Configure a data source

Existing dashboards can keep their selected China Southern Grid account. To use different sensors, save a data source in Tesserae.

1. In **Widgets**, open the admin page for **Home Assistant, China Southern Grid**.
2. Enter a source name and choose the sensors for the current month and the previous month. Choose a previous-month bill sensor if you have one.
3. If the sensors use different attribute names, open **Sensor fields**. Enter the two attributes that hold the daily records and the date and usage fields in each record.
4. Save the source. On each dashboard, select it under **Electricity data source**. Set **Trend window** and **Colour thresholds** on that dashboard.

Daily records use dates in `YYYY-MM-DD` and values in kWh. The default attributes are `this_month_by_day` and `last_month_by_day`. The default record fields are `date` and `kwh`. For each monthly total, use a sensor whose state reports total kWh. The optional bill sensor uses the `billing_month` attribute by default, in `YYYY-MM` format.

Use **Manual daily usage thresholds** to keep the same cutoffs as the visible window changes. With 15 and 25 kWh as the cutoffs, values up to 15 are green, values between the cutoffs are yellow, and values of 25 or more are red.

## Data and saved dashboards

The daily average uses reported days and compares them with the previous full calendar month. The widget shows a percentage when all days in the previous month are available and their average is above zero. Missing dates leave gaps in the trend. For auto-discovered accounts, the previous issued bill comes from the month-identified bill sensor or the matching entry in the annual bill series.

Saved `cost_trend` and `ladder` fragments render as `trend` and `billing`. The widget also supports `full` and `summary`. Use `low_kwh_threshold` and `high_kwh_threshold` for manual usage thresholds. The manifest's demonstration data are synthetic.

## Network and settings access

The widget obtains sensor states from Home Assistant Core, which sends `GET /api/states` to the configured Home Assistant server. Home Assistant Core handles authentication.

The admin page saves source labels, entity IDs, and field mappings under `ha_csg_energy_sources` through the Tesserae settings store. The widget uses an extended palette for the chart colours and card backgrounds.

## Run the tests

Run `python3 -m unittest discover -s tests` and `node --test tests/test_client.mjs`.

## License

See [LICENSE](LICENSE).
