#include <array>
#include <cstddef>
#include <optional>
#include <string>
#include <utility>

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>
#include <datetime.h>

namespace py = pybind11;
using namespace pybind11::literals;

namespace {

using Months = std::array<std::string, 12>;
using Weekdays = std::array<std::string, 7>;

std::string two_digits(int number) {
    return {static_cast<char>('0' + number / 10), static_cast<char>('0' + number % 10)};
}

std::string hhmm(py::handle local) {
    return two_digits(PyDateTime_DATE_GET_HOUR(local.ptr())) + ":" +
           two_digits(PyDateTime_DATE_GET_MINUTE(local.ptr()));
}

struct Day {
    int year;
    int month;
    int day;

    explicit Day(py::handle local)
        : year(PyDateTime_GET_YEAR(local.ptr())),
          month(PyDateTime_GET_MONTH(local.ptr())),
          day(PyDateTime_GET_DAY(local.ptr())) {}

    bool operator==(const Day& other) const {
        return year == other.year && month == other.month && day == other.day;
    }

    std::string iso() const {
        return two_digits(year / 100) + two_digits(year % 100) + "-" +
               two_digits(month) + "-" + two_digits(day);
    }
};

// Prices read from NUMERIC(10, 2) are fixed-point decimals. Keep the digits
// exact, including trailing zeros until the display step.
class PriceFormat {
public:
    PriceFormat(std::string decimal, std::string group, py::object fallback)
        : decimal_(std::move(decimal)), group_(std::move(group)), fallback_(std::move(fallback)) {}

    std::string operator()(py::handle price) const {
        const auto text = py::str(price).cast<std::string>();
        const std::size_t first = !text.empty() && text.front() == '-' ? 1 : 0;
        const auto point = text.find('.');
        const auto stop = point == std::string::npos ? text.size() : point;
        const auto fraction = stop == text.size() ? stop : stop + 1;

        // Unusual inputs, including more than two places, need Babel's rounding rules.
        if (stop <= first || stop - first > 8 || text.size() - fraction > 2 ||
            text.find_first_not_of("0123456789", first) < stop ||
            text.find_first_not_of("0123456789", fraction) != std::string::npos) {
            return fallback_(price).cast<std::string>();
        }

        std::string result = text.substr(0, first);
        for (auto i = first; i < stop; ++i) {
            if (i != first && (stop - i) % 3 == 0) {
                result += group_;
            }
            result += text[i];
        }
        auto end = text.size();
        while (end > fraction && text[end - 1] == '0') {
            --end;
        }
        if (end > fraction) {
            result += decimal_;
            result.append(text, fraction, end - fraction);
        }
        return result;
    }

private:
    std::string decimal_;
    std::string group_;
    py::object fallback_;
};

class AppointmentText {
public:
    AppointmentText(py::object local_zone, Months months, Weekdays weekdays,
                    std::string decimal, std::string group, py::object fallback)
        : zone_(std::move(local_zone)), months_(std::move(months)), weekdays_(std::move(weekdays)),
          prices_(std::move(decimal), std::move(group), std::move(fallback)) {}

    std::string describe(py::handle service) const {
        return py::str(service.attr("id")).cast<std::string>() + ": " +
               service.attr("title").cast<std::string>() + " — " +
               py::str(service.attr("duration_min")).cast<std::string>() + " мин, " +
               prices_(service.attr("price")) + " BYN";
    }

    std::string catalog(const py::iterable& services) const {
        std::string result;
        for (auto service : services) {
            if (!result.empty()) {
                result += '\n';
            }
            result += describe(service);
        }
        return result;
    }

    std::string spoken(py::handle at, bool include_iso) const {
        const auto local = local_time(at, true);
        return spoken_day(Day(local), local, include_iso) + hhmm(local);
    }

    py::list slots(const py::iterable& choices) const {
        py::list result;
        // A day usually contains many adjacent choices. Reuse its spoken
        // prefix within this response, even across a change of staff.
        std::optional<Day> previous;
        std::string prefix;
        for (auto slot : choices) {
            const py::object start = slot.attr("starts_at");
            const auto local = local_time(start);
            // Slots normally carry an offset. For naive values preserve the
            // original distinction between astimezone() and Babel's UTC input.
            const auto spoken_at = PyDateTime_DATE_GET_TZINFO(start.ptr()) == Py_None
                                     ? local_time(start, true) : local;
            const Day date(spoken_at);
            if (!previous || !(date == *previous)) {
                previous = date;
                prefix = spoken_day(date, spoken_at, false);
            }
            result.append(py::dict(
                "staff_id"_a = slot.attr("staff_id"),
                "starts_at"_a = local.attr("isoformat")(),
                "when"_a = prefix + hhmm(spoken_at)
            ));
        }
        return result;
    }

    std::string moment(py::handle at) const {
        const auto local = local_time(at);
        return short_day(local) + " в " + hhmm(local);
    }

    py::dict shown(py::handle record) const {
        const auto start = local_time(record.attr("starts_at"));
        py::dict visit("date"_a = short_day(start), "time"_a = hhmm(start));
        const auto deadline = record.attr("confirm_by");
        if (!deadline.is_none()) {
            visit["confirm_by"] = moment(deadline);
        }
        return py::dict(
            "record"_a = visit,
            "service"_a = py::dict("title"_a = record.attr("service_title")),
            "master"_a = py::dict("name"_a = record.attr("staff_name"))
        );
    }

    py::dict record_data(py::handle record) const {
        auto client = contact(record);
        client["email"] = record.attr("client").attr("email");
        py::dict data("record_id"_a = record.attr("id"),
                      "starts_at"_a = utc_iso(record.attr("starts_at")),
                      "client"_a = client);
        data.attr("update")(shown(record));
        return data;
    }

    py::dict freed_data(py::handle record) const {
        // A freed slot has no active record link or client contact.
        py::dict slot("service_id"_a = record.attr("service_id"),
                      "staff_id"_a = record.attr("staff_id"),
                      "starts_at"_a = utc_iso(record.attr("starts_at")));
        py::dict data("slot"_a = slot);
        data.attr("update")(shown(record));
        return data;
    }

    py::dict conflict_data(py::handle event, py::handle record) const {
        const auto start = local_time(event.attr("starts_at"));
        const auto end = local_time(event.attr("ends_at"));
        py::dict details("title"_a = event.attr("title"), "date"_a = short_day(start),
                         "time"_a = hhmm(start) + "–" + hhmm(end));
        py::dict data("event"_a = details, "client"_a = contact(record));
        data.attr("update")(shown(record));
        return data;
    }

private:
    py::object local_time(py::handle at, bool naive_utc = false) const {
        if (!PyDateTime_Check(at.ptr())) {
            throw py::type_error("Expected an appointment datetime");
        }
        py::object moment = py::reinterpret_borrow<py::object>(at);
        // Babel interprets a naive assistant clock as UTC.
        if (naive_utc && PyDateTime_DATE_GET_TZINFO(at.ptr()) == Py_None) {
            moment = moment.attr("replace")("tzinfo"_a = py::handle(PyDateTime_TimeZone_UTC));
        }
        auto result = moment.attr("astimezone")(zone_);
        if (!PyDateTime_Check(result.ptr())) {
            throw py::type_error("Invalid local datetime");
        }
        return result;
    }

    static py::object utc_iso(py::handle at) {
        return at.attr("astimezone")(py::handle(PyDateTime_TimeZone_UTC)).attr("isoformat")();
    }

    static py::dict contact(py::handle record) {
        auto client = record.attr("client");
        return py::dict("name"_a = client.attr("name"), "phone"_a = client.attr("phone"));
    }

    std::string short_day(const Day& date) const {
        return std::to_string(date.day) + " " + months_.at(date.month - 1);
    }

    std::string short_day(py::handle local) const {
        return short_day(Day(local));
    }

    std::string spoken_day(const Day& date, py::handle local, bool include_iso) const {
        const auto weekday = local.attr("weekday")().cast<std::size_t>();
        auto result = weekdays_.at(weekday) + ", " + short_day(date) + " " +
                      std::to_string(date.year) + " года";
        if (include_iso) {
            result += " (" + date.iso() + ")";
        }
        return result + ", ";
    }

    py::object zone_;
    Months months_;
    Weekdays weekdays_;
    PriceFormat prices_;
};

}  // namespace

PYBIND11_MODULE(_appointment_text, module) {
    PyDateTime_IMPORT;
    if (!PyDateTimeAPI) {
        throw py::error_already_set();
    }
    py::class_<AppointmentText>(module, "AppointmentText")
        .def(py::init<py::object, Months, Weekdays, std::string, std::string, py::object>())
        .def("describe", &AppointmentText::describe)
        .def("catalog", &AppointmentText::catalog)
        .def("spoken", &AppointmentText::spoken, py::arg("at"), py::kw_only(), py::arg("include_iso") = false)
        .def("slots", &AppointmentText::slots)
        .def("moment", &AppointmentText::moment)
        .def("shown", &AppointmentText::shown)
        .def("record_data", &AppointmentText::record_data)
        .def("freed_data", &AppointmentText::freed_data)
        .def("conflict_data", &AppointmentText::conflict_data);
}
