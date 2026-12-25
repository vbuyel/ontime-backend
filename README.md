# OnTime backend

## Scheduling engine

The C++ engine computes available slots, validates booking times, calculates calendar workload and matches busy
periods from Google Calendar to staff and locations. FastAPI loads the data, converts times to UTC and calls the
engine through pybind11. The database transaction still enforces booking exclusivity.

The `app.domain.dates` extension converts aware datetimes to integer microseconds for scheduling and returns
slots in the original shift's timezone. Report periods and daily quotas use local calendar boundaries in Minsk.
A booking day ends at the next local midnight, including on days with an offset change.

The public schedule returns the first available staff member at each start time. The cabinet schedule returns one
slot per staff member. A slot can start or end at the boundary of a busy interval.

Availability is computed once per staff member and location for each search. Moving a booking skips only
the original record. The day cache is limited to staff working at one location, and booking validation always
uses a fresh schedule.

The catalog searches all candidate organizations in a single batch. Each staff member contributes the first
opening that fits their shortest active service. The catalog keeps the earliest opening per organization.

The personal calendar planner compares a full or incremental Google update with previously exported events.
It returns the operations to apply. Python retains access to credentials, network calls and database transactions.

## Analytics

The C++ reports module aggregates daily revenue, booking statuses, top services and staff, and results by
location and manager. SQL limits the input to the requested organization, dates and permitted locations.
The native code uses integer kopecks, with ties rounded to even for the average check.

## Build and test

Use Python 3.12 and a compiler with C++17 support. Run these commands from the backend checkout, or run the same
installation steps in the backend container after copying the source. Use an isolated PostgreSQL database for tests.

```sh
python -m pip install -r requirements.txt
python -m pip install -e .
for test in native/tests/*.cpp; do
  c++ -std=c++17 -Wall -Wextra -Werror -pedantic -I native "$test" -o /tmp/ontime-native-test && /tmp/ontime-native-test || break
done
python -m pytest -q
```
