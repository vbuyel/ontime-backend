# OnTime backend

## Scheduling engine

The C++ engine computes available slots and validates the time for creating or moving a booking. FastAPI loads shifts
and busy periods, converts their times to UTC and calls the engine through pybind11. The database transaction still
enforces booking exclusivity.

The `app.domain.dates` extension converts aware datetimes to integer microseconds for scheduling and returns
slots in the original shift's timezone. Report periods and daily quotas use local calendar boundaries in Minsk.
A booking day ends at the next local midnight, including on days with an offset change.

The public schedule returns the first available staff member at each start time. The cabinet schedule returns one
slot per staff member. A slot can start or end at the boundary of a busy interval.

## Build and test

Use Python 3.12 and a compiler with C++17 support. Run these commands from the backend checkout, or run the same
installation steps in the backend container after copying the source. Use an isolated PostgreSQL database for tests.

```sh
python -m pip install -r requirements.txt
python -m pip install -e .
c++ -std=c++17 -Wall -Wextra -Werror -pedantic -I native native/tests/scheduling_test.cpp -o /tmp/ontime-scheduling-test
/tmp/ontime-scheduling-test
python -m pytest -q
```
