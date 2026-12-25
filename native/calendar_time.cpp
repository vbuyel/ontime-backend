#include <cstdint>
#include <stdexcept>
#include <string>
#include <utility>

#include <pybind11/pybind11.h>
#include <datetime.h>

namespace py = pybind11;

namespace {

using Tick = std::int64_t;
constexpr Tick second = 1'000'000;
constexpr Tick day = 86'400 * second;

// Python ordinals start on Monday, January 1 of year 1. Inputs have already
// passed datetime's calendar validation.
constexpr int ordinal(int year, int month, int date) {
    constexpr int before_month[] = {0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334};
    const int y = year - 1;
    const bool leap = year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);
    return 365 * y + y / 4 - y / 100 + y / 400 + before_month[month - 1] + date + (month > 2 && leap);
}

constexpr int epoch = ordinal(1970, 1, 1);
constexpr int last_day = ordinal(9999, 12, 31);

int ordinal(py::handle value) {
    auto* date = value.ptr();
    if (!PyDate_Check(date)) {
        throw py::type_error("Expected a date");
    }
    return ordinal(PyDateTime_GET_YEAR(date), PyDateTime_GET_MONTH(date), PyDateTime_GET_DAY(date));
}

py::object date_at(int index) {
    if (index < 1 || index > last_day) {
        throw std::overflow_error("Date outside the supported calendar");
    }
    auto type = py::reinterpret_borrow<py::object>(reinterpret_cast<PyObject*>(PyDateTimeAPI->DateType));
    return type.attr("fromordinal")(index);
}

PyObject* timezone_of(py::handle value) {
    if (!PyDateTime_Check(value.ptr())) {
        throw py::type_error("Expected a datetime");
    }
    auto* zone = PyDateTime_DATE_GET_TZINFO(value.ptr());
    if (zone == Py_None) {
        throw py::type_error("Expected a timezone-aware datetime");
    }
    return zone;
}

// Reports compare wall times in one zone. Booking intervals, in contrast,
// are absolute microseconds, including both occurrences of a repeated hour.
Tick wall_time(py::handle value) {
    auto* dt = value.ptr();
    const auto seconds = (PyDateTime_DATE_GET_HOUR(dt) * 60 + PyDateTime_DATE_GET_MINUTE(dt)) * 60
        + PyDateTime_DATE_GET_SECOND(dt);
    return (ordinal(value) - epoch) * day + seconds * second + PyDateTime_DATE_GET_MICROSECOND(dt);
}

Tick ticks(py::handle value) {
    auto* zone = timezone_of(value);
    const auto local = wall_time(value);
    if (zone == PyDateTime_TimeZone_UTC) {
        return local;
    }
    // Ask the original datetime so that ZoneInfo can use its fold flag.
    auto offset = value.attr("utcoffset")();
    if (!PyDelta_Check(offset.ptr())) {
        throw py::type_error("Datetime has no UTC offset");
    }
    const auto days = PyDateTime_DELTA_GET_DAYS(offset.ptr());
    if (days < -1 || days > 0) {
        throw py::value_error("Invalid UTC offset");
    }
    return local - days * day - PyDateTime_DELTA_GET_SECONDS(offset.ptr()) * second
        - PyDateTime_DELTA_GET_MICROSECONDS(offset.ptr());
}

py::tuple bounds(const py::sequence& span) {
    if (span.size() != 2) {
        throw py::value_error("Expected two interval endpoints");
    }
    return py::make_tuple(ticks(span[0]), ticks(span[1]));
}

py::list intervals(const py::iterable& spans) {
    py::list result;
    for (auto span : spans) {
        result.append(bounds(py::cast<py::sequence>(span)));
    }
    return result;
}

py::object at(py::handle date, Tick within_day, py::handle zone) {
    auto* d = date.ptr();
    const auto seconds = static_cast<int>(within_day / second);
    auto* result = PyDateTimeAPI->DateTime_FromDateAndTime(
        PyDateTime_GET_YEAR(d), PyDateTime_GET_MONTH(d), PyDateTime_GET_DAY(d),
        seconds / 3600, seconds / 60 % 60, seconds % 60, static_cast<int>(within_day % second),
        zone.ptr(), PyDateTimeAPI->DateTimeType);
    if (!result) {
        throw py::error_already_set();
    }
    return py::reinterpret_steal<py::object>(result);
}

// Splitting by truncation puts -1 microsecond on the wrong side of midnight.
std::pair<int, Tick> split_time(Tick value) {
    auto days = value / day;
    auto remainder = value % day;
    if (remainder < 0) {
        --days;
        remainder += day;
    }
    return {static_cast<int>(days + epoch), remainder};
}

class SlotClock {
public:
    py::object local(Tick value, py::handle zone) {
        const auto [index, time] = split_time(value);
        if (!date_ || index != index_) {
            date_ = date_at(index);
            index_ = index;
        }
        auto utc = at(date_, time, PyDateTime_TimeZone_UTC);
        if (zone.ptr() == PyDateTime_TimeZone_UTC) {
            return utc;
        }
        return utc.attr("astimezone")(zone);
    }

private:
    int index_ = 0;
    py::object date_;
};

py::list slots(const py::list& windows, const py::iterable& matches, const py::object& slot_type) {
    SlotClock clock;
    py::list result;
    for (auto match : matches) {
        const auto pair = py::cast<py::tuple>(match);
        if (pair.size() != 2) {
            throw py::value_error("Expected a window index and a timestamp");
        }
        const auto index = pair[0].cast<std::size_t>();
        if (index >= windows.size()) {
            throw py::index_error("Slot outside its work windows");
        }
        auto window = windows[index].cast<py::tuple>();
        auto shift = window[1].cast<py::sequence>();
        auto start = shift[0].cast<py::object>();
        auto timestamp = clock.local(pair[1].cast<Tick>(), timezone_of(start));
        result.append(slot_type(window[0], timestamp));
    }
    return result;
}

struct Period {
    int first;
    int after;
    int previous;
};

Period period_for(const std::string& kind, py::handle today) {
    const int current = ordinal(today);
    if (kind == "day") {
        return {current, current + 1, current - 1};
    }
    if (kind == "week") {
        const int monday = current - (current - 1) % 7;
        return {monday, monday + 7, monday - 7};
    }
    if (kind != "month") {
        throw py::value_error("Unknown reporting period");
    }
    const int year = PyDateTime_GET_YEAR(today.ptr());
    const int month = PyDateTime_GET_MONTH(today.ptr());
    const int previous = month == 1 ? ordinal(year - 1, 12, 1) : ordinal(year, month - 1, 1);
    const int after = month == 12 ? ordinal(year + 1, 1, 1) : ordinal(year, month + 1, 1);
    return {ordinal(year, month, 1), after, previous};
}

py::tuple period_days(const std::string& kind, py::handle today) {
    const auto period = period_for(kind, today);
    return py::make_tuple(date_at(period.first), date_at(period.after));
}

py::tuple day_window(py::handle today, py::handle zone, int days) {
    const int first = ordinal(today);
    if (days <= 0) {
        throw py::value_error("Window must cover at least one day");
    }
    if (days > last_day - first) {
        throw std::overflow_error("Day window extends beyond year 9999");
    }
    // Both endpoints are local midnights. A local day can last 23 or 25 hours.
    return py::make_tuple(at(today, 0, zone), at(date_at(first + days), 0, zone));
}

Tick time_of_day(py::handle value) {
    auto* time = value.ptr();
    if (!PyTime_Check(time) || PyDateTime_TIME_GET_TZINFO(time) != Py_None) {
        throw py::type_error("Expected a local time of day");
    }
    const auto seconds = (PyDateTime_TIME_GET_HOUR(time) * 60 + PyDateTime_TIME_GET_MINUTE(time)) * 60
        + PyDateTime_TIME_GET_SECOND(time);
    return seconds * second + PyDateTime_TIME_GET_MICROSECOND(time);
}

// Expand a daily local schedule once per requested range. Construct each
// date separately so a UTC offset change never shifts opening time.
py::list daily_hours(const py::object& start, const py::object& end, py::handle zone,
                     py::handle opens, py::handle closes) {
    timezone_of(start);
    timezone_of(end);
    const auto opening = time_of_day(opens);
    const auto closing = time_of_day(closes);
    if (opening >= closing) {
        throw py::value_error("Working hours must end after opening on the same day");
    }

    py::list result;
    if (start >= end) {
        return result;
    }
    const int first = ordinal(start.attr("astimezone")(zone));
    const int last = ordinal(end.attr("astimezone")(zone));
    for (int index = first; index <= last; ++index) {
        const auto date = date_at(index);
        auto left = at(date, opening, zone);
        auto right = at(date, closing, zone);
        if (left >= end || right <= start) {
            continue;
        }
        // Keep the caller's exact timestamp and timezone at a clipped boundary.
        if (left < start) {
            left = start;
        }
        if (right > end) {
            right = end;
        }
        result.append(py::make_tuple(left, right));
    }
    return result;
}

py::tuple report_period(const std::string& kind, py::handle now) {
    auto* zone = timezone_of(now);
    const auto period = period_for(kind, now);
    return py::make_tuple(at(date_at(period.first), 0, zone), at(date_at(period.after), 0, zone),
                          at(date_at(period.previous), 0, zone));
}

py::tuple custom_period(py::handle start, py::handle end) {
    auto* zone = timezone_of(start);
    if (zone != timezone_of(end)) {
        throw py::value_error("Report boundaries must use the same local timezone");
    }
    const auto first = wall_time(start);
    const auto length = wall_time(end) - first;
    if (length <= 0 || length > 366 * day) {
        throw py::value_error("Invalid reporting duration");
    }
    const auto [index, time] = split_time(first - length);
    return py::make_tuple(start, end, at(date_at(index), time, zone));
}

}  // namespace

PYBIND11_MODULE(dates, module) {
    PyDateTime_IMPORT;
    if (!PyDateTimeAPI) {
        throw py::error_already_set();
    }
    module.def("ticks", &ticks, py::arg("at"));
    module.def("bounds", &bounds, py::arg("span"));
    module.def("intervals", &intervals, py::arg("spans"));
    module.def("slots", &slots, py::arg("windows"), py::arg("matches"), py::arg("slot_type"));
    module.def("day_window", &day_window, py::arg("today"), py::arg("zone"), py::kw_only(), py::arg("days") = 1);
    module.def("daily_hours", &daily_hours, py::arg("start"), py::arg("end"), py::arg("zone"),
               py::arg("opens"), py::arg("closes"));
    module.def("period_days", &period_days, py::arg("period"), py::arg("today"));
    module.def("report_period", &report_period, py::arg("period"), py::arg("now"));
    module.def("custom_period", &custom_period, py::arg("start"), py::arg("end"));
}
