# ParkSlot – Car Parking Slot Management (Python · SQL · Streamlit)

Streamlit version of the Flask car-parking project. Same business rules (tickets, slot assignment, tariffs with
grace period and daily cap, reservations, receipts, audit log) plus **map integration** and **optional ID (Aadhaar) verification**.

## Run
```bash
pip install -r requirements.txt
streamlit run app.py
```
First start creates the database and demo data automatically (SQLite file `parking.db`).

Demo logins: `admin@parking.local / Admin@123`, `staff@parking.local / Staff@123`, `customer@parking.local / Customer@123` (change before real use).

### MySQL instead of SQLite
```bash
export DB_BACKEND=mysql DB_HOST=127.0.0.1 DB_USER=root DB_PASSWORD=secret DB_NAME=car_parking
streamlit run app.py        # or: python init_db.py --reset
```
(The MySQL path uses the same SQL as `schema.sql`; it was not run in the build environment, only SQLite was.)

## Layout
| File | Purpose |
|---|---|
| `schema.sql` | Tables, constraints, views (incl. `identity_verifications`, `v_area_availability`) |
| `db.py`, `init_db.py`, `config.py` | DB access (SQLite/MySQL), schema + demo data, settings |
| `services.py` | All business rules and SQL – pages never write SQL |
| `identity.py` | Aadhaar/ID format + Verhoeff checksum validation |
| `maps_ui.py` | Folium/OpenStreetMap map (markers, popups, click to pick) |
| `app.py`, `page_*.py`, `ui.py` | Streamlit UI by role (customer / staff / admin) |
| `tests/` | `python -m pytest -q` (service rules + UI via Streamlit AppTest) |

## Map
- **Find parking (map)**: every car park as a green/amber/red marker, popup with free slots, rate and directions link.
  Click the map to set your location and the list sorts nearest first (distance in km).
- **Admin → Parking areas**: click the map to choose a point, then add an area or move an existing one.
- Reserve page shows the chosen car park on a small map. OpenStreetMap tiles need no API key.
- Demo coordinates are approximate positions around Kozhikode; edit them for real car parks.

## Optional ID verification
- Entirely optional (Profile → Identity, or at sign-up). Nothing requires it unless `REQUIRE_ID_FOR_RESERVATION=1`.
- Types: Aadhaar, driving licence, voter ID, PAN, passport. Aadhaar is checked for 12 digits + Verhoeff checksum.
- **Only the ID type and last 4 characters are stored** – never the full number (also not in logs).
- A checksum cannot prove an ID is real or belongs to the person. Status becomes *Verified* only when staff/admin
  compare the physical card at the counter (ID review page). Real UIDAI/eKYC checks need a licensed provider;
  hook is `identity.verify_with_provider()`.

## Notes
- Signing in lasts for the browser session (refresh = sign in again). 5 failed logins per email lock it for 15 minutes.
- Seats/slots rules from the original are enforced in `services.py` and by DB constraints.
